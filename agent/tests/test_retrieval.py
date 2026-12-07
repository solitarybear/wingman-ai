"""Unit and integration tests for the hybrid retrieval stack.

These run offline with the deterministic hashing embedder (see conftest.py). Retrieval
*quality* with the real ONNX models is measured by benchmarks/benchmark_retrieval.py.
"""

import json
import os

import numpy as np
import pytest

from agent.retrieval.corpus import REPO_ROOT, load_corpus, slugify
from agent.retrieval.embeddings import HashingEmbedder
from agent.retrieval.metrics import dedupe_to_docs, hit_at_k, ndcg_at_k, recall_at_k, reciprocal_rank
from agent.retrieval.query_builder import build_evidence_query, describe_metrics, log_template
from agent.retrieval.retrievers import reciprocal_rank_fusion, tokenize
from agent.retrieval.service import KnowledgeRetriever, infer_fault_from_hits
from agent.retrieval.vector_store import InMemoryVectorStore, sqlalchemy_url_to_libpq

EVAL_PATH = os.path.join(REPO_ROOT, "knowledge_base", "eval", "retrieval_eval.jsonl")


@pytest.fixture(scope="module")
def corpus():
    return load_corpus()


@pytest.fixture(scope="module")
def retriever(corpus):
    return KnowledgeRetriever.build(corpus, embedder=HashingEmbedder(), rerank_model=None, vector_store="memory")


# ---------------------------------------------------------------- corpus
def test_corpus_size_and_types(corpus):
    stats = corpus.stats()
    assert 40 <= stats["documents"] <= 60
    assert set(stats["documents_by_type"]) == {"runbook", "postmortem", "error_code"}
    assert stats["chunks"] >= 200


def test_chunk_ids_unique_and_stable(corpus):
    ids = [c.chunk_id for c in corpus.chunks]
    assert len(ids) == len(set(ids))
    c = corpus.chunk("RB-DB-001#symptoms")
    assert c is not None and c.fault_type == "db_pool_exhaustion"
    assert c.chunk_id == f"{c.doc_id}#{slugify(c.section)}"
    # Fingerprint changes only with content.
    assert load_corpus().fingerprint == corpus.fingerprint


def test_every_simulated_fault_has_runbook_and_postmortem(corpus):
    from agent.evaluation.incident_simulation import SIMULATED_FAULTS

    for fault in SIMULATED_FAULTS:
        types = {d.doc_type for d in corpus.documents if d.fault_type == fault}
        assert {"runbook", "postmortem"} <= types, fault


# ------------------------------------------------------------ eval set
def test_eval_set_is_labelled_and_valid(corpus):
    rows = [json.loads(l) for l in open(EVAL_PATH, encoding="utf-8") if l.strip()]
    assert len(rows) >= 50
    ids = {c.chunk_id for c in corpus.chunks}
    assert len({r["qid"] for r in rows}) == len(rows)
    for r in rows:
        assert r["relevant"], r["qid"]
        assert set(r["relevant"]) <= ids, (r["qid"], set(r["relevant"]) - ids)
    assert {r["type"] for r in rows} == {"log_exact", "log_paraphrase", "metric", "symptom"}


# ----------------------------------------------------------- primitives
def test_tokenizer_splits_camel_case_and_drops_stopwords():
    toks = tokenize("ConnectionPoolTimeoutError: the pool is exhausted")
    assert "connectionpooltimeouterror" in toks
    assert {"connection", "pool", "timeout", "error", "exhausted"} <= set(toks)
    assert "the" not in toks and "is" not in toks


def test_rrf_uses_ranks_not_scores():
    bm25 = [("a", 42.0), ("b", 30.0), ("c", 1.0)]
    dense = [("c", 0.91), ("a", 0.90), ("d", 0.10)]
    fused = reciprocal_rank_fusion({"bm25": bm25, "dense": dense}, k=60)
    scores = {d: s for d, s, _ in fused}
    assert scores["a"] == pytest.approx(1 / 61 + 1 / 62)
    assert scores["c"] == pytest.approx(1 / 63 + 1 / 61)
    assert scores["d"] == pytest.approx(1 / 63)
    assert [d for d, _, _ in fused][:2] == ["a", "c"]
    # Rescaling one retriever's scores must not change the fused order.
    scaled = reciprocal_rank_fusion({"bm25": [(d, s * 1000) for d, s in bm25], "dense": dense}, k=60)
    assert [d for d, _, _ in scaled] == [d for d, _, _ in fused]
    assert dict((d, r) for d, _, r in fused)["a"] == {"bm25": 1, "dense": 2}


def test_rank_metrics():
    ranked = ["x", "a", "y", "b", "z"]
    rel = {"a", "b"}
    assert recall_at_k(ranked, rel, 3) == 0.5
    assert hit_at_k(ranked, rel, 1) == 0.0 and hit_at_k(ranked, rel, 2) == 1.0
    assert reciprocal_rank(ranked, rel) == 0.5
    assert 0 < ndcg_at_k(ranked, rel, 5) < 1
    assert ndcg_at_k(["a", "b"], rel, 5) == pytest.approx(1.0)
    assert dedupe_to_docs(["D1#a", "D1#b", "D2#a"]) == ["D1", "D2"]


def test_in_memory_store_exact_cosine():
    store = InMemoryVectorStore()

    class C:
        def __init__(self, cid):
            self.chunk_id = cid

    vecs = np.eye(3, dtype=np.float32)
    store.upsert([C("a"), C("b"), C("c")], vecs, "test")
    res = store.search(np.array([0.1, 0.9, 0.0], dtype=np.float32), 2)
    assert [r[0] for r in res] == ["b", "a"]


def test_dsn_conversion():
    assert sqlalchemy_url_to_libpq("postgresql+asyncpg://u:p@h:5432/db") == "postgresql://u:p@h:5432/db"
    assert sqlalchemy_url_to_libpq("sqlite+aiosqlite:///x.db") == "sqlite+aiosqlite:///x.db"


# ------------------------------------------------------------- pipeline
def test_modes_and_degradation(retriever):
    assert retriever.available_modes == ["bm25", "dense", "hybrid"]
    assert retriever.resolve_mode("hybrid_rerank") == "hybrid"  # no reranker configured
    bm25_only = KnowledgeRetriever(retriever.corpus)
    assert bm25_only.resolve_mode("hybrid_rerank") == "bm25"
    with pytest.raises(ValueError):
        retriever.resolve_mode("magic")


def test_bm25_finds_exact_postgres_error(retriever):
    res = retriever.search("FATAL: sorry, too many clients already", mode="bm25", top_k=3)
    assert "EC-PG-53300#what-it-means" in [h["chunk_id"] for h in res["hits"]]


def test_hybrid_hit_payload_is_explainable(retriever):
    res = retriever.search("java.lang.OutOfMemoryError: GC overhead limit exceeded", mode="hybrid", top_k=5)
    assert res["mode_used"] == "hybrid" and len(res["hits"]) == 5
    h = res["hits"][0]
    for key in ("chunk_id", "citation", "fault_type", "bm25_rank", "dense_rank", "score", "content"):
        assert key in h
    assert h["rank"] == 1
    assert any(x["bm25_rank"] and x["dense_rank"] for x in res["hits"])


def test_search_multi_fuses_sub_queries(retriever):
    res = retriever.search_multi(["OutOfMemoryError heap", "product-service: memory utilization 97%"], mode="hybrid", top_k=4)
    assert res["strategy"] == "multi_query_rrf" and len(res["hits"]) == 4


def test_infer_fault_vote():
    hits = [
        {"rank": 1, "fault_type": "db_pool_exhaustion"},
        {"rank": 2, "fault_type": "lock_contention"},
        {"rank": 3, "fault_type": "db_pool_exhaustion"},
    ]
    d = infer_fault_from_hits(hits, k=3)
    assert d["fault_type"] == "db_pool_exhaustion"
    assert d["confidence"] == pytest.approx((1 + 1 / 3) / (1 + 1 / 2 + 1 / 3), abs=1e-3)
    assert infer_fault_from_hits([], k=3)["fault_type"] is None


# --------------------------------------------------------- query builder
def test_metric_description_thresholds():
    phrases = describe_metrics(
        {"cpu_utilization": 24, "db_connections": 99.2, "latency_p95": 2800, "error_rate": 0.43, "queue_depth": 20},
        {"latency_p95": 70, "queue": 20},
    )
    assert phrases == ["db connections 99/100 in use", "p95 latency 2800ms (baseline 70ms)", "error rate 43%"]
    assert describe_metrics({"cpu_utilization": 20, "latency_p95": 60}, {"latency_p95": 70}) == []


def test_evidence_query_dedupes_templates_and_never_uses_labels():
    logs = [
        {"service_id": "order-service", "level": "ERROR", "message": "Timeout after 2500ms (waiters=42)"},
        {"service_id": "order-service", "level": "ERROR", "message": "Timeout after 2400ms (waiters=40)"},
        {"service_id": "order-service", "level": "WARN", "message": "slow request 412ms"},
        {"service_id": "order-service", "level": "INFO", "message": "started"},
        {"service_id": "user-service", "level": "ERROR", "message": "other service"},
    ]
    assert log_template(logs[0]["message"]) == log_template(logs[1]["message"])
    ev = build_evidence_query("order-service", logs, {"db_connections": 99.0}, {})
    assert ev.log_lines == ["Timeout after 2500ms (waiters=42)", "slow request 412ms"]
    assert "db connections 99/100 in use" in ev.text
    assert "DB_POOL_EXHAUSTION" not in ev.text and "db_pool_exhaustion" not in ev.text
    assert len(ev.sub_queries) == 3


def test_simulated_incident_produces_realistic_evidence():
    from agent.evaluation.incident_simulation import simulate_incident

    inc = simulate_incident("db_pool_exhaustion", seed=3, n_requests=80)
    assert inc.service_id == "order-service"
    assert inc.evidence.log_lines, "fault should leave log lines"
    assert any("db connections" in p for p in inc.evidence.metric_phrases)
    assert "db_pool" not in inc.evidence.text.lower()


# ----------------------------------------------------------- pgvector
@pytest.mark.skipif(not os.environ.get("PGVECTOR_TEST_DSN"), reason="set PGVECTOR_TEST_DSN to a Postgres with pgvector")
def test_pgvector_store_sync_and_search_match_exact(corpus):
    from agent.retrieval.vector_store import PgVectorStore

    emb = HashingEmbedder()
    store = PgVectorStore(os.environ["PGVECTOR_TEST_DSN"], dim=emb.dim)
    try:
        store._conn.execute("TRUNCATE kb_chunks")
        first = store.sync(corpus.chunks, emb.embed_documents, emb.name)
        assert first["embedded"] == len(corpus.chunks) and first["total"] == len(corpus.chunks)
        assert store.sync(corpus.chunks, emb.embed_documents, emb.name)["embedded"] == 0  # idempotent
        mem = InMemoryVectorStore()
        mem.upsert(corpus.chunks, emb.embed_documents([c.text for c in corpus.chunks]), emb.name)
        q = emb.embed_query("database connection pool exhausted")
        assert [c for c, _ in store.search(q, 5)][:3] == [c for c, _ in mem.search(q, 5)][:3]
    finally:
        store.close()
