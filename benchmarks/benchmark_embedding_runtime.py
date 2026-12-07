"""Embedding runtime trade-off: PyTorch (sentence-transformers) vs ONNX (fastembed).

Each backend runs in a fresh subprocess so memory numbers are isolated:

  * torch      - sentence-transformers + PyTorch CPU, BAAI/bge-small-en-v1.5 (fp32)
  * onnx-fp32  - onnxruntime via fastembed, the fp32 ONNX export shipped in the
                 BAAI/bge-small-en-v1.5 repository (onnx/model.onnx)
  * onnx-q     - onnxruntime via fastembed, Qdrant's optimised/quantised export
                 (what the backend uses by default)

Measured per backend: import + model-load time, RSS after load, peak RSS, corpus
embedding time, single-query latency, and dense retrieval quality on the labelled
eval set. Parity is the cosine similarity between each ONNX embedding and the
PyTorch reference for the same text.

Requires `pip install -r requirements-bench.txt` (PyTorch is not a runtime dependency).

    PYTHONPATH=. python -m benchmarks.benchmark_embedding_runtime
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List

import numpy as np

MODEL = "BAAI/bge-small-en-v1.5"
INSTRUCTION = "Represent this sentence for searching relevant passages: "
BACKENDS = ("torch", "onnx-fp32", "onnx-q")


# --------------------------------------------------------------- worker
def _rss_mib() -> float:
    import psutil

    return psutil.Process().memory_info().rss / 2**20


def _peak_mib() -> float:
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / 2**20 if sys.platform == "darwin" else peak / 1024


def worker(backend: str, texts_path: str, out_prefix: str) -> None:
    with open(texts_path, encoding="utf-8") as fh:
        payload = json.load(fh)
    docs, queries = payload["docs"], [INSTRUCTION + q for q in payload["queries"]]
    base_rss = _rss_mib()

    t0 = time.perf_counter()
    if backend == "torch":
        import torch  # noqa: F401
        from sentence_transformers import SentenceTransformer

        torch.set_num_threads(os.cpu_count() or 1)
        model = SentenceTransformer(MODEL, device="cpu")
        encode = lambda xs: model.encode(xs, batch_size=32, normalize_embeddings=True, convert_to_numpy=True)  # noqa: E731
    else:
        from fastembed import TextEmbedding

        if backend == "onnx-fp32":
            from fastembed.common.model_description import ModelSource, PoolingType

            name = "BAAI/bge-small-en-v1.5-onnx-fp32"
            if name not in [m["model"] for m in TextEmbedding.list_supported_models()]:
                TextEmbedding.add_custom_model(
                    model=name, pooling=PoolingType.CLS, normalization=True,
                    sources=ModelSource(hf=MODEL), dim=384, model_file="onnx/model.onnx",
                )
            model = TextEmbedding(name)
        else:
            model = TextEmbedding(MODEL)

        def encode(xs):
            v = np.vstack(list(model.embed(xs, batch_size=32)))
            return v / np.linalg.norm(v, axis=1, keepdims=True)
    load_s = time.perf_counter() - t0
    rss_loaded = _rss_mib()

    encode(["warm-up"])
    t1 = time.perf_counter()
    doc_vecs = encode(docs)
    corpus_s = time.perf_counter() - t1

    lat = []
    q_vecs = []
    for q in queries:
        t = time.perf_counter()
        q_vecs.append(encode([q])[0])
        lat.append((time.perf_counter() - t) * 1000)

    np.save(out_prefix + "_docs.npy", np.asarray(doc_vecs, dtype=np.float32))
    np.save(out_prefix + "_queries.npy", np.asarray(q_vecs, dtype=np.float32))
    print(json.dumps({
        "backend": backend,
        "interpreter_rss_mib": round(base_rss, 1),
        "load_seconds": round(load_s, 2),
        "rss_after_load_mib": round(rss_loaded, 1),
        "peak_rss_mib": round(_peak_mib(), 1),
        "corpus_embed_seconds": round(corpus_s, 2),
        "corpus_chunks": len(docs),
        "query_latency_ms_p50": round(float(np.percentile(lat, 50)), 2),
        "query_latency_ms_p95": round(float(np.percentile(lat, 95)), 2),
    }))


# --------------------------------------------------------------- parent
def _package_size_mib(python: str, packages: List[str]) -> Dict[str, float]:
    code = (
        "import importlib, os, json, sys\n"
        "out = {}\n"
        f"for p in {packages!r}:\n"
        "    try:\n"
        "        m = importlib.import_module(p)\n"
        "    except Exception:\n"
        "        continue\n"
        "    root = os.path.dirname(m.__file__)\n"
        "    out[p] = round(sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(root) for f in fs) / 2**20, 1)\n"
        "print(json.dumps(out))\n"
    )
    res = subprocess.run([python, "-c", code], capture_output=True, text=True)
    try:
        return json.loads(res.stdout.strip().splitlines()[-1])
    except Exception:
        return {}


def main(argv=None) -> Dict[str, Any]:
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default=sys.executable, help="interpreter with torch, sentence-transformers and fastembed")
    ap.add_argument("--worker", choices=BACKENDS)
    ap.add_argument("--texts")
    ap.add_argument("--out")
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args(argv)
    if args.worker:
        worker(args.worker, args.texts, args.out)
        return {}

    from agent.retrieval.corpus import REPO_ROOT, load_corpus
    from agent.retrieval.metrics import hit_at_k, mean, recall_at_k, reciprocal_rank
    from benchmarks.benchmark_retrieval import load_eval_set

    corpus = load_corpus()
    eval_set = load_eval_set()
    ids = [c.chunk_id for c in corpus.chunks]
    tmp = tempfile.mkdtemp(prefix="emb-runtime-")
    texts_path = os.path.join(tmp, "texts.json")
    with open(texts_path, "w", encoding="utf-8") as fh:
        json.dump({"docs": [c.text for c in corpus.chunks], "queries": [q["query"] for q in eval_set]}, fh)

    env = {**os.environ, "PYTHONPATH": REPO_ROOT, "TOKENIZERS_PARALLELISM": "false"}
    runs: Dict[str, Any] = {}
    for backend in BACKENDS:
        prefix = os.path.join(tmp, backend)
        proc = subprocess.run(
            [args.python, "-m", "benchmarks.benchmark_embedding_runtime", "--worker", backend, "--texts", texts_path, "--out", prefix],
            capture_output=True, text=True, env=env, cwd=REPO_ROOT,
        )
        lines = [l for l in proc.stdout.splitlines() if l.startswith("{")]
        if proc.returncode != 0 or not lines:
            runs[backend] = {"error": (proc.stderr or proc.stdout)[-800:]}
            print(f"[EMB] {backend}: FAILED\n{runs[backend]['error']}")
            continue
        r = json.loads(lines[-1])
        docs = np.load(prefix + "_docs.npy")
        qs = np.load(prefix + "_queries.npy")
        sims = qs @ docs.T
        recall3, mrr, hit3 = [], [], []
        for q, row in zip(eval_set, sims):
            ranked = [ids[i] for i in np.argsort(-row)[:10]]
            rel = set(q["relevant"])
            recall3.append(recall_at_k(ranked, rel, 3))
            hit3.append(hit_at_k(ranked, rel, 3))
            mrr.append(reciprocal_rank(ranked, rel, 10))
        r["dense_retrieval"] = {"recall@3": round(mean(recall3), 4), "hit@3": round(mean(hit3), 4), "mrr@10": round(mean(mrr), 4)}
        r["_docs"], r["_queries"] = docs, qs
        runs[backend] = r
        print(f"[EMB] {backend}: load {r['load_seconds']}s, RSS {r['rss_after_load_mib']} MiB (peak {r['peak_rss_mib']}), "
              f"query p50 {r['query_latency_ms_p50']} ms, dense MRR {r['dense_retrieval']['mrr@10']}")

    ref = runs.get("torch")
    for backend, r in runs.items():
        if "error" in r:
            continue
        if ref and "error" not in ref:
            d = np.sum(r["_docs"] * ref["_docs"], axis=1)
            q = np.sum(r["_queries"] * ref["_queries"], axis=1)
            r["cosine_vs_torch"] = {
                "docs_mean": round(float(d.mean()), 6), "docs_min": round(float(d.min()), 6),
                "queries_mean": round(float(q.mean()), 6), "queries_min": round(float(q.min()), 6),
            }
            top10_overlap = []
            for a, b in zip(r["_queries"] @ r["_docs"].T, ref["_queries"] @ ref["_docs"].T):
                top10_overlap.append(len(set(np.argsort(-a)[:10]) & set(np.argsort(-b)[:10])) / 10)
            r["top10_overlap_vs_torch"] = round(mean(top10_overlap), 4)
    for r in runs.values():
        r.pop("_docs", None)
        r.pop("_queries", None)

    sizes = _package_size_mib(args.python, ["torch", "sentence_transformers", "transformers", "onnxruntime", "fastembed", "tokenizers"])
    result = {
        "model": MODEL,
        "runs": runs,
        "installed_package_mib": sizes,
        # Interpreter identity only: a full path would leak the local machine layout.
        "python": "current interpreter" if args.python == sys.executable else os.path.basename(os.path.dirname(os.path.dirname(args.python))) or "custom",
        "generated_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
    }
    if not args.no_write:
        path = os.path.join(REPO_ROOT, "benchmarks", "results", "embedding_runtime_benchmark.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
        print(f"[EMB] wrote {os.path.relpath(path, REPO_ROOT)}")
    return result


if __name__ == "__main__":
    main(sys.argv[1:])
