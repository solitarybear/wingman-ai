"""Hybrid RAG evaluation: BM25 vs dense vs hybrid (RRF) vs hybrid + cross-encoder rerank.

Part 1  Retrieval quality on the labelled set (knowledge_base/eval/retrieval_eval.jsonl):
        Recall@3, Recall@5, Hit@3, MRR@10, nDCG@10 at chunk level, Hit@3 at document
        level, per query type, with 95% bootstrap confidence intervals and paired
        win/loss counts against BM25.
Part 2  End-to-end root-cause accuracy: seeded fault injection in the simulator ->
        agent evidence -> query -> retrieval -> rank-weighted fault vote over the top 5
        chunks. No classifier output is used, so the number isolates retrieval.
Part 3  (--ablations) embedding model, BGE query instruction, RRF k, reranker model,
        rerank depth, and reranking without the dense leg.

Usage:
    PYTHONPATH=. python -m benchmarks.benchmark_retrieval [--ablations] [--trials 10]
        [--store memory|pgvector --dsn postgresql://...] [--llm]
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from agent.retrieval.corpus import REPO_ROOT, load_corpus
from agent.retrieval.metrics import dedupe_to_docs, hit_at_k, mean, ndcg_at_k, recall_at_k, reciprocal_rank
from agent.retrieval.service import MODE_LABELS, MODES, KnowledgeRetriever, infer_fault_from_hits

EVAL_PATH = os.path.join(REPO_ROOT, "knowledge_base", "eval", "retrieval_eval.jsonl")
RESULTS_PATH = os.path.join(REPO_ROOT, "benchmarks", "results", "retrieval_benchmark.json")
REPORT_PATH = os.path.join(REPO_ROOT, "docs", "RETRIEVAL_EVALUATION.md")


def load_eval_set(path: str = EVAL_PATH) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def bootstrap_ci(values: List[float], n: int = 2000, seed: int = 0) -> List[float]:
    rng = np.random.default_rng(seed)
    arr = np.asarray(values, dtype=float)
    means = arr[rng.integers(0, len(arr), size=(n, len(arr)))].mean(axis=1)
    return [round(float(np.percentile(means, 2.5)), 4), round(float(np.percentile(means, 97.5)), 4)]


# ----------------------------------------------------------------- part 1
def per_query_metrics(ranked: List[str], relevant: set) -> Dict[str, float]:
    rel_docs = {r.split("#", 1)[0] for r in relevant}
    return {
        "recall@3": recall_at_k(ranked, relevant, 3),
        "recall@5": recall_at_k(ranked, relevant, 5),
        "hit@3": hit_at_k(ranked, relevant, 3),
        "mrr@10": reciprocal_rank(ranked, relevant, 10),
        "ndcg@10": ndcg_at_k(ranked, relevant, 10),
        "doc_hit@3": hit_at_k(dedupe_to_docs(ranked), rel_docs, 3),
    }


def evaluate_ranker(rank_fn: Callable[[str], List[str]], eval_set: List[Dict[str, Any]], with_ci: bool = True) -> Dict[str, Any]:
    rows, latencies = [], []
    rank_fn(eval_set[0]["query"])  # warm-up (lazy sessions, caches)
    for q in eval_set:
        t0 = time.perf_counter()
        ranked = rank_fn(q["query"])
        latencies.append((time.perf_counter() - t0) * 1000)
        m = per_query_metrics(ranked, set(q["relevant"]))
        rows.append({"qid": q["qid"], "type": q["type"], "top3": ranked[:3], **m})

    metric_names = [k for k in rows[0] if k not in ("qid", "type", "top3")]
    overall = {k: round(mean(r[k] for r in rows), 4) for k in metric_names}
    by_type: Dict[str, Dict[str, float]] = {}
    for t in sorted({r["type"] for r in rows}):
        sub = [r for r in rows if r["type"] == t]
        by_type[t] = {"n": len(sub), **{k: round(mean(r[k] for r in sub), 4) for k in ("recall@3", "hit@3", "mrr@10")}}
    out = {
        "overall": overall,
        "by_query_type": by_type,
        "latency_ms": {
            "p50": round(float(np.percentile(latencies, 50)), 2),
            "p95": round(float(np.percentile(latencies, 95)), 2),
            "mean": round(statistics.mean(latencies), 2),
        },
        "per_query": rows,
    }
    if with_ci:
        out["ci95"] = {k: bootstrap_ci([r[k] for r in rows]) for k in ("recall@3", "mrr@10", "hit@3")}
    return out


def paired_vs(a_rows: List[Dict], b_rows: List[Dict], metric: str) -> Dict[str, int]:
    wins = sum(1 for a, b in zip(a_rows, b_rows) if a[metric] > b[metric] + 1e-9)
    losses = sum(1 for a, b in zip(a_rows, b_rows) if a[metric] < b[metric] - 1e-9)
    return {"wins": wins, "losses": losses, "ties": len(a_rows) - wins - losses}


# ----------------------------------------------------------------- part 2
EVIDENCE_CONDITIONS = {
    "full": "3 dominant ERROR/WARN log lines + abnormal-metric description",
    "single_log": "only the most frequent log line",
    "metrics_only": "only the abnormal-metric description",
}


def _evidence_variant(ev, condition: str):
    from agent.retrieval.query_builder import EvidenceQuery

    if condition == "full":
        return ev
    if condition == "single_log":
        return EvidenceQuery(ev.service_id, ev.log_lines[:1], [])
    if condition == "metrics_only":
        return EvidenceQuery(ev.service_id, [], ev.metric_phrases)
    raise ValueError(condition)


def mcnemar_exact(a: List[int], b: List[int]) -> Dict[str, Any]:
    """Exact two-sided McNemar test on paired binary outcomes (a vs b)."""
    from math import comb

    n01 = sum(1 for x, y in zip(a, b) if x and not y)  # a right, b wrong
    n10 = sum(1 for x, y in zip(a, b) if y and not x)  # b right, a wrong
    n = n01 + n10
    if n == 0:
        return {"a_only": 0, "b_only": 0, "p_value": 1.0}
    k = min(n01, n10)
    p = min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2**n)
    return {"a_only": n01, "b_only": n10, "p_value": round(p, 5)}


def run_end_to_end(retriever: KnowledgeRetriever, trials: int, seed_offset: int, llm: bool = False) -> Dict[str, Any]:
    from agent.evaluation.incident_simulation import SIMULATED_FAULTS, simulate_incident

    incidents = [
        simulate_incident(fault, seed=seed_offset + 97 * i + j)
        for j, fault in enumerate(SIMULATED_FAULTS)
        for i in range(trials)
    ]
    strategies = {"concat": "single concatenated query", "multi": "per-evidence sub-queries fused with RRF"}
    results: Dict[str, Any] = {"n_incidents": len(incidents), "conditions": EVIDENCE_CONDITIONS, "strategies": strategies, "table": {}}
    examples = []
    outcomes: Dict[str, Dict[str, List[int]]] = {}
    for cond in EVIDENCE_CONDITIONS:
        for strat in strategies:
            for mode in MODES:
                correct, grounded, conf_by_fault = 0, [], defaultdict(lambda: [0, 0])
                for inc in incidents:
                    ev = _evidence_variant(inc.evidence, cond)
                    if strat == "multi":
                        res = retriever.search_multi(ev.sub_queries, mode=mode, top_k=5, rerank_query=ev.text)
                    else:
                        res = retriever.search(ev.text, mode=mode, top_k=5)
                    pred = infer_fault_from_hits(res["hits"], k=5)["fault_type"]
                    ok = pred == inc.fault_type
                    correct += ok
                    if strat == "concat":
                        outcomes.setdefault(cond, {}).setdefault(mode, []).append(int(ok))
                    conf_by_fault[inc.fault_type][0] += ok
                    conf_by_fault[inc.fault_type][1] += 1
                    top3 = res["hits"][:3]
                    grounded.append(mean(1.0 if h["fault_type"] == inc.fault_type else 0.0 for h in top3) if top3 else 0.0)
                    if cond == "full" and strat == "concat" and mode == "hybrid_rerank" and len(examples) < 7 and inc.seed % 97 == SIMULATED_FAULTS.index(inc.fault_type) + seed_offset % 97:
                        examples.append({"fault": inc.fault_type, "query": ev.text, "predicted": pred, "top3": [h["chunk_id"] for h in top3]})
                results["table"].setdefault(cond, {}).setdefault(strat, {})[mode] = {
                    "root_cause_accuracy": round(correct / len(incidents), 4),
                    "grounded_precision@3": round(mean(grounded), 4),
                    "accuracy_by_fault": {f: round(c / n, 3) for f, (c, n) in conf_by_fault.items()},
                }
    results["examples"] = examples
    results["significance_vs_bm25"] = {
        cond: {m: mcnemar_exact(by_mode[m], by_mode["bm25"]) for m in MODES if m != "bm25"}
        for cond, by_mode in outcomes.items()
    }
    if llm:
        results["llm"] = run_llm_end_to_end(retriever, incidents)
    return results


def run_llm_end_to_end(retriever: KnowledgeRetriever, incidents) -> Dict[str, Any]:
    """Gemini picks the root cause from evidence + retrieved context (no classifier hint)."""
    from pydantic import BaseModel

    from agent.tools.gemini_service import gemini_service

    if not gemini_service.is_configured:
        return {"skipped": "GEMINI_API_KEY not configured"}

    labels = sorted({d.fault_type for d in retriever.corpus.documents})

    class Diagnosis(BaseModel):
        fault_type: str
        rationale: str

    out = {}
    for mode in ["none", *MODES]:
        correct = 0
        for inc in incidents:
            ctx = ""
            if mode != "none":
                hits = retriever.search(inc.evidence.text, mode=mode, top_k=3)["hits"]
                ctx = "\n\n".join(f"[{h['chunk_id']}] {h['content']}" for h in hits)
            prompt = (
                f"Incident evidence for {inc.service_id}:\n{inc.evidence.text}\n\n"
                + (f"Retrieved knowledge-base passages:\n{ctx}\n\n" if ctx else "")
                + f"Choose the single most likely root-cause category from: {labels}."
            )
            try:
                res = gemini_service.generate_structured_hypotheses(prompt=prompt, schema_class=Diagnosis,
                                                                     system_instruction="Answer with one category from the list.")
                correct += res.fault_type == inc.fault_type
            except Exception as exc:  # quota errors etc.
                return {"error": str(exc), "completed_mode": mode}
        out[mode] = round(correct / len(incidents), 4)
    return out


# ----------------------------------------------------------------- part 3
def run_ablations(eval_set, corpus, base: KnowledgeRetriever, store_kind: str, dsn: str) -> Dict[str, Any]:
    from agent.retrieval.retrievers import CrossEncoderReranker, reciprocal_rank_fusion

    ab: Dict[str, Any] = {}

    def summarize(res):
        return {k: res["overall"][k] for k in ("recall@3", "hit@3", "mrr@10", "ndcg@10")} | {"latency_p50_ms": res["latency_ms"]["p50"]}

    # A. embedding model & query instruction (dense and hybrid)
    emb_rows = {}
    for label, model, instr in [
        ("bge-small-en-v1.5 (+query instruction)", "BAAI/bge-small-en-v1.5", True),
        ("bge-small-en-v1.5 (no instruction)", "BAAI/bge-small-en-v1.5", False),
        ("all-MiniLM-L6-v2", "sentence-transformers/all-MiniLM-L6-v2", None),
        ("snowflake-arctic-embed-s (+query instruction)", "snowflake/snowflake-arctic-embed-s", True),
        ("bge-base-en-v1.5 (+query instruction)", "BAAI/bge-base-en-v1.5", True),
    ]:
        from agent.retrieval.embeddings import BGE_QUERY_INSTRUCTION, FastEmbedEmbedder

        try:
            emb = FastEmbedEmbedder(model, query_instruction=BGE_QUERY_INSTRUCTION if instr else "")
        except Exception as exc:
            emb_rows[label] = {"error": str(exc)}
            continue
        r = KnowledgeRetriever.build(corpus, rerank_model=None, vector_store="memory",
                                     cache_dir=os.path.join(REPO_ROOT, "data", "kb_index"), embedder=emb)
        emb_rows[label] = {
            "dense": summarize(evaluate_ranker(lambda q: r.rank(q, "dense", 10), eval_set, with_ci=False)),
            "hybrid": summarize(evaluate_ranker(lambda q: r.rank(q, "hybrid", 10), eval_set, with_ci=False)),
            "dim": r.embedder.dim,
        }
    ab["embedding_models"] = emb_rows

    # A2. BM25 tokenizer: plain \w+ (the original implementation) vs CamelCase-aware
    import re as _re

    from rank_bm25 import BM25Okapi

    plain_bm25 = BM25Okapi([_re.findall(r"\w+", c.text.lower()) for c in corpus.chunks])
    ids = [c.chunk_id for c in corpus.chunks]

    def plain_rank(q):
        sc = plain_bm25.get_scores(_re.findall(r"\w+", q.lower()))
        return [ids[i] for i in np.argsort(-sc)[:10]]

    ab["bm25_tokenizer"] = {
        "plain \\w+ (original)": summarize(evaluate_ranker(plain_rank, eval_set, with_ci=False)),
        "CamelCase-aware + stopwords": summarize(evaluate_ranker(lambda q: base.rank(q, "bm25", 10), eval_set, with_ci=False)),
    }

    # B. RRF constant k
    rrf_rows = {}
    for k in (1, 10, 30, 60, 120, 300):
        base.rrf_k = k
        rrf_rows[str(k)] = summarize(evaluate_ranker(lambda q: base.rank(q, "hybrid", 10), eval_set, with_ci=False))
    base.rrf_k = 60
    ab["rrf_k"] = rrf_rows

    # B2. Weighted RRF, dense weight chosen by 2-fold cross-validation on MRR@10
    #     (choose on one half of the queries, score on the other, so the weight is never
    #     evaluated on the queries it was tuned on).
    cache = {q["qid"]: (base.bm25.search(q["query"], 50), base.dense.search(q["query"], 50)) for q in eval_set}

    def wrrf_rank(q, w):
        b, d = cache[q["qid"]]
        return [c for c, _, _ in reciprocal_rank_fusion({"bm25": b, "dense": d}, k=60, weights={"bm25": 1.0, "dense": w})][:10]

    grid = (0.0, 0.25, 0.5, 0.75, 1.0, 1.5)
    rng = random.Random(42)
    shuffled = eval_set[:]
    rng.shuffle(shuffled)
    folds = [shuffled[0::2], shuffled[1::2]]
    cv_rows, held_out = [], []
    for i in (0, 1):
        tune, test = folds[i], folds[1 - i]
        best_w = max(grid, key=lambda w: mean(reciprocal_rank(wrrf_rank(q, w), set(q["relevant"])) for q in tune))
        held_out += [per_query_metrics(wrrf_rank(q, best_w), set(q["relevant"])) for q in test]
        cv_rows.append({"fold": i, "chosen_dense_weight": best_w})
    ab["weighted_rrf_cv"] = {
        "grid": list(grid),
        "folds": cv_rows,
        "held_out": {k: round(mean(r[k] for r in held_out), 4) for k in ("recall@3", "hit@3", "mrr@10", "ndcg@10")},
        "per_weight_full_set": {
            str(w): {k: round(mean(per_query_metrics(wrrf_rank(q, w), set(q["relevant"]))[k] for q in eval_set), 4)
                     for k in ("recall@3", "mrr@10")}
            for w in grid
        },
    }

    # C. fusion vs. naive score mixing (why ranks, not raw scores)
    def naive_mix(q):
        b = base.bm25.search(q, 50)
        d = base.dense.search(q, 50)
        scores: Dict[str, float] = {}
        for cid, s in b:
            scores[cid] = scores.get(cid, 0) + s
        for cid, s in d:
            scores[cid] = scores.get(cid, 0) + s
        return [c for c, _ in sorted(scores.items(), key=lambda t: -t[1])][:10]

    def minmax_mix(q):
        out: Dict[str, float] = {}
        for ranking in (base.bm25.search(q, 50), base.dense.search(q, 50)):
            if not ranking:
                continue
            vals = [s for _, s in ranking]
            lo, hi = min(vals), max(vals)
            for cid, s in ranking:
                out[cid] = out.get(cid, 0) + ((s - lo) / (hi - lo) if hi > lo else 1.0)
        return [c for c, _ in sorted(out.items(), key=lambda t: -t[1])][:10]

    ab["fusion_method"] = {
        "RRF (k=60)": summarize(evaluate_ranker(lambda q: base.rank(q, "hybrid", 10), eval_set, with_ci=False)),
        "raw score sum (BM25 + cosine)": summarize(evaluate_ranker(naive_mix, eval_set, with_ci=False)),
        "min-max normalised score sum": summarize(evaluate_ranker(minmax_mix, eval_set, with_ci=False)),
    }

    # D. reranker model and depth; rerank on BM25-only candidates
    rr_rows = {}
    original = base.reranker
    for model in ("Xenova/ms-marco-MiniLM-L-6-v2", "Xenova/ms-marco-MiniLM-L-12-v2", "jinaai/jina-reranker-v1-tiny-en", "BAAI/bge-reranker-base"):
        try:
            base.reranker = CrossEncoderReranker(model)
        except Exception as exc:
            rr_rows[model] = {"error": str(exc)}
            continue
        rr_rows[model] = summarize(evaluate_ranker(lambda q: base.rank(q, "hybrid_rerank", 10), eval_set, with_ci=False))
    base.reranker = original
    ab["reranker_models"] = rr_rows

    depth_rows = {}
    for depth in (10, 20, 50):  # depth below top-k (10) would be clamped to k
        base.rerank_depth = depth
        depth_rows[str(depth)] = summarize(evaluate_ranker(lambda q: base.rank(q, "hybrid_rerank", 10), eval_set, with_ci=False))
    base.rerank_depth = 20
    ab["rerank_depth"] = depth_rows

    ab["fusion_end_to_end"] = fusion_end_to_end(base)

    def bm25_rerank(q):
        cands = [c for c, _ in base.bm25.search(q, 20)]
        scores = base.reranker.score(q, [base.corpus.chunk(c).text for c in cands])
        return [c for c, _ in sorted(zip(cands, scores), key=lambda t: -t[1])][:10]

    def dense_rerank(q):
        cands = [c for c, _ in base.dense.search(q, 20)]
        scores = base.reranker.score(q, [base.corpus.chunk(c).text for c in cands])
        return [c for c, _ in sorted(zip(cands, scores), key=lambda t: -t[1])][:10]

    ab["rerank_candidate_source"] = {
        "BM25 top-20 -> rerank": summarize(evaluate_ranker(bm25_rerank, eval_set, with_ci=False)),
        "dense top-20 -> rerank": summarize(evaluate_ranker(dense_rerank, eval_set, with_ci=False)),
        "hybrid (RRF) top-20 -> rerank": summarize(evaluate_ranker(lambda q: base.rank(q, "hybrid_rerank", 10), eval_set, with_ci=False)),
    }
    return ab


def fusion_end_to_end(base: KnowledgeRetriever) -> Dict[str, Any]:
    """RRF vs min-max score fusion on simulator incidents (dev seeds decide, test seeds report)."""
    from agent.evaluation.incident_simulation import SIMULATED_FAULTS, simulate_incident

    out: Dict[str, Any] = {}
    original = base.fusion
    for split, offset, trials in (("dev", 500, 6), ("test", 10_000, 10)):
        incidents = [simulate_incident(f, seed=offset + 97 * i + j) for j, f in enumerate(SIMULATED_FAULTS) for i in range(trials)]
        for fusion in ("rrf", "minmax"):
            base.fusion = fusion
            row = {}
            for cond in EVIDENCE_CONDITIONS:
                ok = sum(
                    infer_fault_from_hits(base.search(_evidence_variant(inc.evidence, cond).text, "hybrid", 5)["hits"], k=5)["fault_type"] == inc.fault_type
                    for inc in incidents
                )
                row[cond] = round(ok / len(incidents), 4)
            out.setdefault(split, {})[fusion] = row
    base.fusion = original
    return out


# ----------------------------------------------------------------- report
def fmt(x: float) -> str:
    return f"{x:.3f}"


def write_report(res: Dict[str, Any]) -> str:
    L: List[str] = []
    meta = res["meta"]
    L += [
        "# Retrieval Evaluation — Hybrid RAG",
        "",
        f"_Generated by `benchmarks/benchmark_retrieval.py` on {meta['generated_at']} "
        f"({meta['platform']}, vector store: **{meta['vector_store']}**). Do not edit by hand; re-run the benchmark._",
        "",
        f"Corpus: **{meta['corpus']['documents']} documents → {meta['corpus']['chunks']} chunks** "
        f"({', '.join(f'{v} {k}s' for k, v in meta['corpus']['documents_by_type'].items())}). "
        f"Eval set: **{meta['eval_queries']} labelled queries**, {meta['eval_labels']} relevant chunk labels. "
        f"Embedding model `{meta['embedding_model']}` (ONNX via fastembed), reranker `{meta['reranker']}`.",
        "",
        "## Headline",
        "",
        "| Retriever | Recall@3 | MRR@10 | Hit@3 | nDCG@10 | E2E acc. (full evidence) | E2E acc. (1 log line) | E2E acc. (metrics only) | p50 latency |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    e2e = res.get("end_to_end", {}).get("table", {})
    for mode in MODES:
        r = res["retrieval"][mode]
        o = r["overall"]
        full = e2e.get("full", {}).get("concat", {}).get(mode, {}).get("root_cause_accuracy")
        single = e2e.get("single_log", {}).get("concat", {}).get(mode, {}).get("root_cause_accuracy")
        monly = e2e.get("metrics_only", {}).get("concat", {}).get(mode, {}).get("root_cause_accuracy")
        cells = ["—" if v is None else f"{v:.1%}" for v in (full, single, monly)]
        L.append(
            f"| {MODE_LABELS[mode]} | {fmt(o['recall@3'])} | {fmt(o['mrr@10'])} | {fmt(o['hit@3'])} | {fmt(o['ndcg@10'])} | "
            + " | ".join(cells) + f" | {r['latency_ms']['p50']} ms |"
        )
    L += ["", "95% bootstrap confidence intervals (2,000 resamples over queries):", ""]
    L += ["| Retriever | Recall@3 CI | MRR@10 CI |", "| :--- | :---: | :---: |"]
    for mode in MODES:
        ci = res["retrieval"][mode]["ci95"]
        L.append(f"| {MODE_LABELS[mode]} | [{ci['recall@3'][0]:.3f}, {ci['recall@3'][1]:.3f}] | [{ci['mrr@10'][0]:.3f}, {ci['mrr@10'][1]:.3f}] |")

    L += ["", "## By query type (Recall@3 / MRR@10)", "",
          "| Query type | n | " + " | ".join(MODE_LABELS[m] for m in MODES) + " |",
          "| :--- | ---: | " + " | ".join(":---:" for _ in MODES) + " |"]
    types = res["retrieval"]["bm25"]["by_query_type"].keys()
    for t in types:
        cells = []
        for m in MODES:
            bt = res["retrieval"][m]["by_query_type"][t]
            cells.append(f"{bt['recall@3']:.2f} / {bt['mrr@10']:.2f}")
        L.append(f"| `{t}` | {res['retrieval']['bm25']['by_query_type'][t]['n']} | " + " | ".join(cells) + " |")

    L += ["", "## Paired comparison against BM25 (per query, MRR@10)", "", "| Retriever | wins | losses | ties |", "| :--- | ---: | ---: | ---: |"]
    for m, wl in res["paired_vs_bm25"].items():
        L.append(f"| {MODE_LABELS[m]} | {wl['wins']} | {wl['losses']} | {wl['ties']} |")

    if e2e:
        n = res["end_to_end"]["n_incidents"]
        L += ["", "## End-to-end root-cause accuracy", "",
              f"{n} seeded simulator incidents ({n // 7} per fault type × 7 fault types). Evidence → query → top-5 retrieval → "
              "rank-weighted vote over the retrieved chunks' fault labels (17 possible labels, including 10 fault families the "
              "simulator never produces). The ML classifier is **not** consulted, so this isolates what retrieval contributes.", ""]
        L += ["| Evidence | Query strategy | " + " | ".join(MODE_LABELS[m] for m in MODES) + " |",
              "| :--- | :--- | " + " | ".join(":---:" for _ in MODES) + " |"]
        for cond, by_strat in e2e.items():
            for strat, by_mode in by_strat.items():
                L.append(f"| {cond} | {strat} | " + " | ".join(f"{by_mode[m]['root_cause_accuracy']:.1%}" for m in MODES) + " |")
        sig = res["end_to_end"].get("significance_vs_bm25")
        if sig:
            L += ["", "Exact McNemar test against BM25 on the same incidents (concatenated query). "
                  "`+` = incidents only this retriever got right, `−` = incidents only BM25 got right:", "",
                  "| Evidence | " + " | ".join(MODE_LABELS[m] for m in MODES if m != "bm25") + " |",
                  "| :--- | " + " | ".join(":---:" for m in MODES if m != "bm25") + " |"]
            for cond, by_m in sig.items():
                L.append(f"| {cond} | " + " | ".join(
                    f"+{v['a_only']} / −{v['b_only']}, p={v['p_value']:.3g}" for m, v in by_m.items()) + " |")
        L += ["", "Grounded precision@3 (share of the top-3 chunks whose document describes the injected fault), full evidence, concatenated query:", ""]
        L.append("| " + " | ".join(MODE_LABELS[m] for m in MODES) + " |")
        L.append("| " + " | ".join(":---:" for _ in MODES) + " |")
        L.append("| " + " | ".join(f"{e2e['full']['concat'][m]['grounded_precision@3']:.1%}" for m in MODES) + " |")
        if "llm" in res["end_to_end"]:
            L += ["", f"LLM diagnosis (Gemini): `{json.dumps(res['end_to_end']['llm'])}`"]

    ab = res.get("ablations")
    if ab:
        L += ["", "## Ablations", "", "### Embedding model and BGE query instruction", "",
              "| Model | dim | Dense Recall@3 | Dense MRR@10 | Hybrid Recall@3 | Hybrid MRR@10 | Dense p50 |",
              "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for label, row in ab["embedding_models"].items():
            if "error" in row:
                L.append(f"| {label} | error: {row['error'][:60]} | | | | | |")
                continue
            L.append(f"| {label} | {row['dim']} | {fmt(row['dense']['recall@3'])} | {fmt(row['dense']['mrr@10'])} | "
                     f"{fmt(row['hybrid']['recall@3'])} | {fmt(row['hybrid']['mrr@10'])} | {row['dense']['latency_p50_ms']} ms |")
        cv = ab["weighted_rrf_cv"]
        L += ["", "### Weighted RRF (dense weight, 2-fold cross-validated)", "",
              f"Weights chosen per fold: {', '.join(str(f['chosen_dense_weight']) for f in cv['folds'])}. "
              f"Held-out: Recall@3 {cv['held_out']['recall@3']:.3f}, MRR@10 {cv['held_out']['mrr@10']:.3f}, "
              f"Hit@3 {cv['held_out']['hit@3']:.3f}.", "",
              "| Dense weight (BM25 = 1.0) | Recall@3 | MRR@10 |", "| ---: | ---: | ---: |"]
        for w, row in cv["per_weight_full_set"].items():
            L.append(f"| {w} | {fmt(row['recall@3'])} | {fmt(row['mrr@10'])} |")
        fe = ab.get("fusion_end_to_end")
        if fe:
            L += ["", "### Fusion method, end to end (hybrid, no rerank)", "",
                  "| Split | Fusion | " + " | ".join(EVIDENCE_CONDITIONS) + " |", "| :--- | :--- | " + " | ".join("---:" for _ in EVIDENCE_CONDITIONS) + " |"]
            for split, by_f in fe.items():
                for fusion, row in by_f.items():
                    L.append(f"| {split} | {fusion} | " + " | ".join(f"{row[c]:.1%}" for c in EVIDENCE_CONDITIONS) + " |")
        for title, key in [("BM25 tokenizer", "bm25_tokenizer"), ("RRF constant k (hybrid, no rerank)", "rrf_k"), ("Fusion method", "fusion_method"),
                           ("Reranker model (hybrid top-20)", "reranker_models"), ("Rerank depth", "rerank_depth"),
                           ("Rerank candidate source", "rerank_candidate_source")]:
            L += ["", f"### {title}", "", "| Setting | Recall@3 | Hit@3 | MRR@10 | nDCG@10 | p50 latency |", "| :--- | ---: | ---: | ---: | ---: | ---: |"]
            for name, row in ab[key].items():
                if "error" in row:
                    L.append(f"| {name} | error: {row['error'][:60]} | | | | |")
                    continue
                L.append(f"| {name} | {fmt(row['recall@3'])} | {fmt(row['hit@3'])} | {fmt(row['mrr@10'])} | {fmt(row['ndcg@10'])} | {row['latency_p50_ms']} ms |")
    L.append("")
    return "\n".join(L)


# ------------------------------------------------------------------- main
def main(argv: Optional[List[str]] = None) -> Dict[str, Any]:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", default="memory", choices=["memory", "pgvector"])
    ap.add_argument("--dsn", default=os.environ.get("PGVECTOR_DSN", ""))
    ap.add_argument("--trials", type=int, default=10, help="simulated incidents per fault type")
    ap.add_argument("--seed-offset", type=int, default=10_000)
    ap.add_argument("--skip-e2e", action="store_true")
    ap.add_argument("--ablations", action="store_true")
    ap.add_argument("--llm", action="store_true", help="also run Gemini diagnosis (needs GEMINI_API_KEY)")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--check-against", help="baseline results JSON; exit non-zero if a mode regresses")
    ap.add_argument("--tolerance", type=float, default=0.02, help="allowed absolute drop in MRR@10 / Recall@3")
    args = ap.parse_args(argv)

    corpus = load_corpus()
    eval_set = load_eval_set()
    print(f"[RAG-EVAL] corpus {corpus.stats()['documents']} docs / {len(corpus.chunks)} chunks; {len(eval_set)} queries")

    t0 = time.perf_counter()
    retriever = KnowledgeRetriever.build(
        corpus, vector_store=args.store, database_url=args.dsn,
        cache_dir=os.path.join(REPO_ROOT, "data", "kb_index"),
    )
    if retriever.notes:
        print("[RAG-EVAL] WARNING:", retriever.notes)
    print(f"[RAG-EVAL] retriever ready in {time.perf_counter() - t0:.1f}s, store={retriever.store.backend if retriever.store else None}")

    results: Dict[str, Any] = {"retrieval": {}}
    for mode in MODES:
        results["retrieval"][mode] = evaluate_ranker(lambda q, m=mode: retriever.rank(q, m, 10), eval_set)
        o = results["retrieval"][mode]["overall"]
        print(f"[RAG-EVAL] {mode:14s} R@3={o['recall@3']:.3f} MRR={o['mrr@10']:.3f} Hit@3={o['hit@3']:.3f} nDCG={o['ndcg@10']:.3f}")
    base_rows = results["retrieval"]["bm25"]["per_query"]
    results["paired_vs_bm25"] = {m: paired_vs(results["retrieval"][m]["per_query"], base_rows, "mrr@10") for m in MODES if m != "bm25"}

    if not args.skip_e2e:
        t1 = time.perf_counter()
        results["end_to_end"] = run_end_to_end(retriever, args.trials, args.seed_offset, llm=args.llm)
        print(f"[RAG-EVAL] end-to-end done in {time.perf_counter() - t1:.1f}s")
        for cond, by_s in results["end_to_end"]["table"].items():
            for strat, by_m in by_s.items():
                print(f"[RAG-EVAL] e2e {cond:12s} {strat:6s} " + "  ".join(f"{m}={by_m[m]['root_cause_accuracy']:.3f}" for m in MODES))

    if args.ablations:
        t2 = time.perf_counter()
        results["ablations"] = run_ablations(eval_set, corpus, retriever, args.store, args.dsn)
        print(f"[RAG-EVAL] ablations done in {time.perf_counter() - t2:.1f}s")

    results["meta"] = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "platform": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
        "vector_store": retriever.store.backend if retriever.store else None,
        "embedding_model": retriever.embedder.name if retriever.embedder else None,
        "reranker": retriever.reranker.name if retriever.reranker else None,
        "corpus": corpus.stats(),
        "eval_queries": len(eval_set),
        "eval_labels": sum(len(q["relevant"]) for q in eval_set),
        "trials_per_fault": None if args.skip_e2e else args.trials,
        "seed_offset": args.seed_offset,
    }

    if not args.no_write:
        os.makedirs(os.path.dirname(RESULTS_PATH), exist_ok=True)
        with open(RESULTS_PATH, "w", encoding="utf-8") as fh:
            json.dump(results, fh, indent=2)
        with open(REPORT_PATH, "w", encoding="utf-8") as fh:
            fh.write(write_report(results))
        print(f"[RAG-EVAL] wrote {os.path.relpath(RESULTS_PATH, REPO_ROOT)} and {os.path.relpath(REPORT_PATH, REPO_ROOT)}")

    if args.check_against:
        failures = check_regression(results, args.check_against, args.tolerance)
        if failures:
            print("[RAG-EVAL] REGRESSION:\n  " + "\n  ".join(failures))
            sys.exit(1)
        print(f"[RAG-EVAL] no regression vs {args.check_against} (tolerance {args.tolerance})")
    return results


def check_regression(results: Dict[str, Any], baseline_path: str, tolerance: float) -> List[str]:
    with open(baseline_path, encoding="utf-8") as fh:
        baseline = json.load(fh)
    failures = []
    for mode in MODES:
        for metric in ("mrr@10", "recall@3"):
            old = baseline["retrieval"][mode]["overall"][metric]
            new = results["retrieval"][mode]["overall"][metric]
            if new < old - tolerance:
                failures.append(f"{mode} {metric}: {new:.4f} < baseline {old:.4f} - {tolerance}")
    return failures


if __name__ == "__main__":
    main(sys.argv[1:])
