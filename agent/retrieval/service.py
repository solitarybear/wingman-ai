"""KnowledgeRetriever: the hybrid retrieval pipeline used by the agent, API and benchmarks.

    query ─┬─ BM25 (top 50) ──┐
           └─ dense (top 50) ─┴─ RRF (k=60) ─ top 20 ─ cross-encoder ─ top k

Modes: ``bm25``, ``dense``, ``hybrid`` (RRF), ``hybrid_rerank`` (RRF + cross-encoder).
If a component is unavailable (model download blocked, Postgres down) the pipeline
degrades to the best mode it can still run and reports the mode it actually used.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

from agent.retrieval.corpus import Chunk, Corpus, default_corpus
from agent.retrieval.embeddings import Embedder, build_embedder, embed_corpus_cached
from agent.retrieval.retrievers import (
    RRF_K,
    BM25Retriever,
    CrossEncoderReranker,
    DenseRetriever,
    minmax_fusion,
    reciprocal_rank_fusion,
)
from agent.retrieval.vector_store import InMemoryVectorStore, PgVectorStore, VectorStore

logger = logging.getLogger("wingman.retrieval.service")

MODES = ("bm25", "dense", "hybrid", "hybrid_rerank")
MODE_LABELS = {
    "bm25": "BM25",
    "dense": "Dense (bge-small, ONNX)",
    "hybrid": "Hybrid (RRF)",
    "hybrid_rerank": "Hybrid + cross-encoder rerank",
}


class KnowledgeRetriever:
    def __init__(
        self,
        corpus: Corpus,
        embedder: Optional[Embedder] = None,
        store: Optional[VectorStore] = None,
        reranker: Optional[CrossEncoderReranker] = None,
        candidate_depth: int = 50,
        rerank_depth: int = 20,
        rrf_k: int = RRF_K,
        notes: Optional[List[str]] = None,
        fusion: str = "rrf",
    ):
        self.corpus = corpus
        self._chunks: Dict[str, Chunk] = {c.chunk_id: c for c in corpus.chunks}
        self.bm25 = BM25Retriever(corpus.chunks)
        self.embedder = embedder
        self.store = store
        self.dense = DenseRetriever(embedder, store) if embedder is not None and store is not None else None
        self.reranker = reranker
        self.candidate_depth = candidate_depth
        self.rerank_depth = rerank_depth
        self.rrf_k = rrf_k
        self.fusion = fusion  # "rrf" (default) | "minmax" (ablation)
        self.notes = notes or []

    # ------------------------------------------------------------------ build
    @classmethod
    def build(
        cls,
        corpus: Optional[Corpus] = None,
        embedding_backend: str = "fastembed",
        embedding_model: str = "BAAI/bge-small-en-v1.5",
        rerank_model: Optional[str] = "Xenova/ms-marco-MiniLM-L-6-v2",
        vector_store: str = "auto",
        database_url: str = "",
        cache_dir: Optional[str] = None,
        query_instruction: Optional[bool] = True,
        embedder: Optional[Embedder] = None,
    ) -> "KnowledgeRetriever":
        corpus = corpus or default_corpus()
        notes: List[str] = []

        if embedder is None:
            try:
                kwargs: Dict[str, Any] = {}
                if embedding_backend == "fastembed" and query_instruction is False:
                    kwargs["query_instruction"] = ""
                embedder = build_embedder(embedding_backend, embedding_model, **kwargs)
            except Exception as exc:
                notes.append(f"Embedding model unavailable ({exc.__class__.__name__}: {exc}); dense retrieval disabled.")
                logger.warning(notes[-1])

        store: Optional[VectorStore] = None
        if embedder is not None:
            store = cls._build_store(corpus, embedder, vector_store, database_url, cache_dir, notes)

        reranker = None
        if rerank_model:
            try:
                reranker = CrossEncoderReranker(rerank_model)
            except Exception as exc:
                notes.append(f"Reranker unavailable ({exc.__class__.__name__}: {exc}); hybrid_rerank falls back to hybrid.")
                logger.warning(notes[-1])

        return cls(corpus, embedder, store, reranker, notes=notes)

    @staticmethod
    def _build_store(corpus, embedder, kind, database_url, cache_dir, notes) -> VectorStore:
        use_pg = kind == "pgvector" or (kind == "auto" and database_url.startswith("postgres"))
        if use_pg:
            try:
                store = PgVectorStore(database_url, dim=embedder.dim)
                t0 = time.perf_counter()
                res = store.sync(corpus.chunks, embedder.embed_documents, embedder.name)
                logger.info(
                    "pgvector sync: %s re-embedded, %s removed, %s total (%.1fs)",
                    res["embedded"], res["removed"], res["total"], time.perf_counter() - t0,
                )
                return store
            except Exception as exc:
                notes.append(f"pgvector unavailable ({exc.__class__.__name__}: {exc}); using in-memory vectors.")
                logger.warning(notes[-1])
        mem = InMemoryVectorStore()
        vecs = embed_corpus_cached(embedder, [c.text for c in corpus.chunks], corpus.fingerprint, cache_dir)
        mem.upsert(corpus.chunks, vecs, embedder.name)
        return mem

    # ----------------------------------------------------------------- query
    @property
    def available_modes(self) -> List[str]:
        modes = ["bm25"]
        if self.dense:
            modes += ["dense", "hybrid"]
            if self.reranker:
                modes.append("hybrid_rerank")
        return modes

    def resolve_mode(self, mode: str) -> str:
        if mode not in MODES:
            raise ValueError(f"Unknown retrieval mode '{mode}'. Expected one of {MODES}")
        if mode == "hybrid_rerank" and not self.reranker:
            mode = "hybrid"
        if mode in ("dense", "hybrid") and not self.dense:
            mode = "bm25"
        return mode

    def search(self, query: str, mode: str = "hybrid_rerank", top_k: int = 5) -> Dict[str, Any]:
        """Run retrieval and return hits with per-stage scores and ranks for explainability."""
        t0 = time.perf_counter()
        used = self.resolve_mode(mode)
        depth = max(self.candidate_depth, top_k)

        bm25 = self.bm25.search(query, depth) if used != "dense" else []
        dense = self.dense.search(query, depth) if used != "bm25" and self.dense else []
        bm25_rank = {cid: (i, s) for i, (cid, s) in enumerate(bm25, start=1)}
        dense_rank = {cid: (i, s) for i, (cid, s) in enumerate(dense, start=1)}

        rerank_scores: Dict[str, float] = {}
        if used == "bm25":
            ordered = [(cid, s) for cid, s in bm25]
        elif used == "dense":
            ordered = [(cid, s) for cid, s in dense]
        else:
            if self.fusion == "minmax":
                fused = minmax_fusion({"bm25": bm25, "dense": dense})
            else:
                fused = reciprocal_rank_fusion({"bm25": bm25, "dense": dense}, k=self.rrf_k)
            ordered = [(cid, s) for cid, s, _ in fused]
            if used == "hybrid_rerank":
                cands = [cid for cid, _ in ordered[: max(self.rerank_depth, top_k)]]
                scores = self.reranker.score(query, [self._chunks[c].text for c in cands])
                rerank_scores = dict(zip(cands, scores))
                ordered = sorted(rerank_scores.items(), key=lambda t: -t[1])

        hits = []
        for rank, (cid, score) in enumerate(ordered[:top_k], start=1):
            chunk = self._chunks[cid]
            hit = chunk.to_dict()
            hit.update(
                rank=rank,
                score=round(float(score), 6),
                bm25_rank=bm25_rank.get(cid, (None,))[0],
                bm25_score=round(bm25_rank[cid][1], 4) if cid in bm25_rank else None,
                dense_rank=dense_rank.get(cid, (None,))[0],
                dense_score=round(dense_rank[cid][1], 4) if cid in dense_rank else None,
                rerank_score=round(rerank_scores[cid], 4) if cid in rerank_scores else None,
                # Back-compat with the original runbook RAG payload consumed by the UI.
                relevance_score=round(float(score), 4),
                category=chunk.fault_type,
                service=chunk.services[0] if chunk.services else "generic",
            )
            hits.append(hit)

        return {
            "query": query,
            "mode_requested": mode,
            "mode_used": used,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "hits": hits,
        }

    def search_multi(self, queries: List[str], mode: str = "hybrid_rerank", top_k: int = 5, rerank_query: Optional[str] = None) -> Dict[str, Any]:
        """Multi-query retrieval: run each evidence sub-query, fuse the rankings with RRF.

        For ``hybrid_rerank`` the per-query *hybrid* rankings are fused and the fused
        candidates are reranked once against ``rerank_query`` (the full evidence text).
        """
        queries = [q for q in queries if q and q.strip()]
        if len(queries) <= 1:
            return self.search(queries[0] if queries else (rerank_query or ""), mode, top_k)
        t0 = time.perf_counter()
        used = self.resolve_mode(mode)
        base_mode = "hybrid" if used == "hybrid_rerank" else used
        depth = max(self.rerank_depth, top_k)
        per_query = {
            f"q{i}": [(h["chunk_id"], h["score"]) for h in self.search(q, base_mode, self.candidate_depth)["hits"]]
            for i, q in enumerate(queries)
        }
        fused = reciprocal_rank_fusion(per_query, k=self.rrf_k)
        ordered = [(cid, s) for cid, s, _ in fused]
        rerank_scores: Dict[str, float] = {}
        if used == "hybrid_rerank":
            cands = [cid for cid, _ in ordered[:depth]]
            q_text = rerank_query or " | ".join(queries)
            rerank_scores = dict(zip(cands, self.reranker.score(q_text, [self._chunks[c].text for c in cands])))
            ordered = sorted(rerank_scores.items(), key=lambda t: -t[1])
        hits = []
        for rank, (cid, score) in enumerate(ordered[:top_k], start=1):
            chunk = self._chunks[cid]
            hit = chunk.to_dict()
            hit.update(
                rank=rank, score=round(float(score), 6), relevance_score=round(float(score), 4),
                rerank_score=round(rerank_scores[cid], 4) if cid in rerank_scores else None,
                category=chunk.fault_type, service=chunk.services[0] if chunk.services else "generic",
            )
            hits.append(hit)
        return {
            "query": rerank_query or " | ".join(queries),
            "sub_queries": queries,
            "mode_requested": mode,
            "mode_used": used,
            "strategy": "multi_query_rrf",
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "hits": hits,
        }

    def rank(self, query: str, mode: str, k: int = 10) -> List[str]:
        return [h["chunk_id"] for h in self.search(query, mode=mode, top_k=k)["hits"]]

    def status(self) -> Dict[str, Any]:
        return {
            "corpus": self.corpus.stats(),
            "embedding_model": self.embedder.name if self.embedder else None,
            "embedding_dim": self.embedder.dim if self.embedder else None,
            "vector_store": self.store.backend if self.store else None,
            "indexed_vectors": self.store.count() if self.store else 0,
            "reranker": self.reranker.name if self.reranker else None,
            "available_modes": self.available_modes,
            "rrf_k": self.rrf_k,
            "candidate_depth": self.candidate_depth,
            "rerank_depth": self.rerank_depth,
            "notes": self.notes,
        }


def infer_fault_from_hits(hits: Iterable[Dict[str, Any]], allowed: Optional[Iterable[str]] = None, k: int = 5) -> Dict[str, Any]:
    """Rank-weighted vote of the fault types of the top-k retrieved chunks.

    Used as the retrieval-grounded diagnosis: each hit at rank r adds 1/r to its
    document's fault type. ``allowed`` restricts the vote to a label set.
    """
    allowed_set = set(allowed) if allowed else None
    votes: Dict[str, float] = {}
    for hit in list(hits)[:k]:
        ft = hit["fault_type"]
        if allowed_set is not None and ft not in allowed_set:
            continue
        votes[ft] = votes.get(ft, 0.0) + 1.0 / hit["rank"]
    if not votes:
        return {"fault_type": None, "confidence": 0.0, "votes": {}}
    total = sum(votes.values())
    best = max(votes.items(), key=lambda kv: kv[1])
    return {
        "fault_type": best[0],
        "confidence": round(best[1] / total, 4),
        "votes": {k_: round(v / total, 4) for k_, v in sorted(votes.items(), key=lambda kv: -kv[1])},
    }


# ---------------------------------------------------------------- singleton
_lock = threading.Lock()
_instance: Optional[KnowledgeRetriever] = None
_state: Dict[str, Any] = {"status": "not_loaded", "error": None, "load_seconds": None}


def _settings():
    from backend.app.core.config import settings

    return settings


def get_knowledge_retriever() -> KnowledgeRetriever:
    """Process-wide retriever, built on first use (thread-safe)."""
    global _instance
    if _instance is not None:
        return _instance
    with _lock:
        if _instance is None:
            s = _settings()
            _state.update(status="loading", error=None)
            t0 = time.perf_counter()
            try:
                _instance = KnowledgeRetriever.build(
                    embedding_backend=s.RETRIEVAL_EMBEDDING_BACKEND,
                    embedding_model=s.RETRIEVAL_EMBEDDING_MODEL,
                    rerank_model=s.RETRIEVAL_RERANK_MODEL or None,
                    vector_store=s.RETRIEVAL_VECTOR_STORE,
                    database_url=s.DATABASE_URL,
                    cache_dir=s.RETRIEVAL_CACHE_DIR,
                    query_instruction=s.RETRIEVAL_QUERY_INSTRUCTION,
                )
                _state.update(
                    status="degraded" if _instance.notes else "ready",
                    load_seconds=round(time.perf_counter() - t0, 2),
                )
            except Exception as exc:  # last resort: BM25 only, never break the agent
                logger.exception("Knowledge retriever build failed; serving BM25 only")
                _instance = KnowledgeRetriever(default_corpus(), notes=[f"Build failed: {exc}"])
                _state.update(status="degraded", error=str(exc), load_seconds=round(time.perf_counter() - t0, 2))
    return _instance


def retriever_state() -> Dict[str, Any]:
    return dict(_state)


def warm_up_in_background() -> threading.Thread:
    t = threading.Thread(target=get_knowledge_retriever, name="kb-retriever-warmup", daemon=True)
    t.start()
    return t


def reset_knowledge_retriever() -> None:
    """Testing hook: drop the singleton so the next call rebuilds it."""
    global _instance
    with _lock:
        if _instance is not None and isinstance(_instance.store, PgVectorStore):
            _instance.store.close()
        _instance = None
        _state.update(status="not_loaded", error=None, load_seconds=None)


def default_mode() -> str:
    try:
        return _settings().RETRIEVAL_DEFAULT_MODE
    except Exception:
        return os.environ.get("RETRIEVAL_DEFAULT_MODE", "hybrid")
