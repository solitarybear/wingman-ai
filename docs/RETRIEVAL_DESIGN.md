# Hybrid RAG — Design, Evaluation Method and Findings

This document explains how Wingman AI retrieves operational knowledge during an
investigation, how that retrieval was evaluated, and what the evaluation showed.
All numbers come from `benchmarks/benchmark_retrieval.py`; the full generated tables
are in [`RETRIEVAL_EVALUATION.md`](RETRIEVAL_EVALUATION.md) and the runtime comparison
in [`benchmarks/results/embedding_runtime_benchmark.json`](../benchmarks/results/embedding_runtime_benchmark.json).

## 1. Problem with the previous design

The original retriever ran BM25 over 6 runbooks (~30 chunks) and queried it with the
ML classifier's label, e.g. `"DB_POOL_EXHAUSTION order-service"`. Two problems:

1. **The query leaked the answer.** Retrieval could only succeed if the classifier was
   already right, so it added no independent evidence.
2. **The corpus was too small to compare anything.** With ~30 chunks every method finds
   the right runbook, and a BM25-vs-dense comparison measures noise.

## 2. Corpus

`knowledge_base/` holds **56 documents → 244 section chunks**: 18 runbooks, 20
postmortems, 18 error-code references, covering 17 fault families (the simulator's 7
plus 10 hard negatives such as lock contention, DNS, TLS and disk pressure). Vocabulary
mismatch is built in: literal error strings live mostly in error-code references,
while runbooks and postmortems use prose. See [`knowledge_base/README.md`](../knowledge_base/README.md).

## 3. Pipeline

```
evidence (logs + metrics) ─► query builder ─┬─► BM25 (top 50) ───────────┐
                                            └─► bge-small ONNX ─► pgvector ┴─► RRF k=60 ─► [cross-encoder top 20] ─► top-k
```

| Stage | Implementation | Notes |
| :--- | :--- | :--- |
| Query | `agent/retrieval/query_builder.py` | Top-3 distinct ERROR/WARN log templates + plain-language abnormal metrics. Never uses the classifier label. |
| Sparse | `rank_bm25` over CamelCase-aware tokens | `ConnectionPoolTimeoutError` also yields `connection pool timeout error`. |
| Dense | `BAAI/bge-small-en-v1.5`, 384-d, ONNX via fastembed | BGE query instruction prepended (fastembed's `query_embed` does not add it). |
| Vector store | pgvector `kb_chunks.embedding vector(384)`, HNSW `vector_cosine_ops` | In-memory exact search on SQLite / tests. Incremental sync by content hash. |
| Fusion | Reciprocal Rank Fusion, `score(d) = Σ 1/(60 + rank_i(d))` | Ranks, not scores: BM25 is unbounded, cosine is in [-1, 1]. |
| Rerank | `Xenova/ms-marco-MiniLM-L-6-v2` cross-encoder (ONNX) on top 20 | Optional mode, see findings. |
| Diagnosis | Rank-weighted vote of the top-5 chunks' `fault_type` | Gives the agent a classifier-independent second opinion. |

Each stage degrades instead of failing: no reranker → `hybrid`; no embedding model →
`bm25`; Postgres unreachable → in-memory vectors. `/api/retrieval/status` reports which.

### How the agent uses it

`agent/graph/investigation_graph.py` fetches metrics and logs concurrently, builds the
evidence query, retrieves the top 5 chunks, and records the retrieval vote.

* Retrieved passages (not just titles) go into the Gemini prompt with chunk-id citations.
* Without Gemini, the deterministic path cites the matching chunk and uses retrieval to
  pick latency-vs-outage wording, which the classifier cannot tell apart (it has one
  `DOWNSTREAM_API_FAILURE` class).
* If the classifier's calibrated confidence is below 0.85 or it says `UNKNOWN`, the retrieval vote decides
  the category (threshold chosen on dev seeds, see [`DETECTION_EVALUATION.md`](DETECTION_EVALUATION.md));
  if both disagree, the retrieval reading is kept as hypothesis #2.

## 4. Evaluation method

**Labelled set.** 64 queries → 146 relevant chunk ids, written before any retriever was
run and never edited afterwards. Four query types: exact log lines (23), paraphrased log
lines (19), metric descriptions (10), on-call symptoms (12). Metrics: Recall@3, Recall@5,
Hit@3, MRR@10, nDCG@10, document-level Hit@3, with 2,000-sample bootstrap CIs and paired
per-query win/loss counts.

**End-to-end.** Seeded simulator incidents: inject one of 7 faults at random intensity,
drive 120 synthetic requests, collect evidence with the agent's own diagnostic tools,
build the query, retrieve, and diagnose by vote. Three evidence conditions (full,
single log line, metrics only) × two query strategies (one concatenated query, or one
sub-query per evidence item fused with RRF). **Model selection used dev seeds (offset
500, 42 incidents); reported numbers use held-out seeds (offset 10,000, 70 incidents).**

## 5. Results (held-out)

| Retriever | Recall@3 | MRR@10 | Hit@3 | nDCG@10 | E2E, full evidence | E2E, 1 log line | E2E, metrics only |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 | 0.505 | **0.842** | 0.906 | 0.663 | 100% | 94.3% | 82.9% |
| Dense (bge-small, ONNX) | 0.456 | 0.764 | 0.875 | 0.611 | 100% | 88.6% | 82.9% |
| Hybrid (RRF) | 0.500 | 0.804 | **0.922** | 0.665 | **100%** | **97.1%** | **95.7%** |
| Hybrid + rerank | **0.549** | 0.828 | **0.922** | **0.707** | 90.0% | **97.1%** | 75.7% |

Recall@3 is bounded below 1 because many queries have three relevant chunks.

## 6. Findings

1. **The hypothesis "dense beats BM25 on vocabulary mismatch" did not hold for this
   model.** On paraphrased log lines BM25 reached MRR 0.76 vs 0.57 for bge-small. Log
   lines are dense with identifiers and exception names, which a small general-purpose
   embedder handles poorly, while a CamelCase-aware tokenizer turns those identifiers
   into words that do match runbook prose. Stating this plainly is more useful than a
   table that confirms the expected story.
2. **Hybrid is the robust choice for the agent.** It never loses badly: it is the best
   or tied-best retriever in every end-to-end condition, and beats BM25 by **12.8 points
   when only metrics are available** (95.7% vs 82.9%), the case where there are no error
   strings to match. Its labelled-set MRR sits between its two components, which is
   expected when one component is clearly weaker on most query types.
3. **The ms-marco cross-encoder is a specialist.** It gives the best Recall@3 and nDCG
   overall and the best MRR on exact error strings, but on metric-description queries it
   drops end-to-end accuracy to 75.7%. It was trained on web search questions, not
   telemetry. The agent therefore defaults to `hybrid`; reranking remains available in
   the API, the MCP tool and the UI for human-typed queries.
4. **The BGE query instruction matters** (+0.05 dense MRR), and fastembed does not apply
   it automatically, a silent loss in many deployments.
5. **Significance.** End-to-end differences were tested with an exact McNemar test on
   paired incidents: hybrid vs BM25 on metrics-only evidence is 9 wins / 0 losses
   (p = 0.004); hybrid+rerank vs hybrid on full evidence loses 7 (p = 0.016). On the
   labelled set the 95% bootstrap CIs of all four modes overlap; 64 queries cannot
   separate them there, and this document does not claim they do.
6. **Fusion method.** Min-max score fusion scored a higher labelled MRR (0.859) than RRF,
   but on dev incidents with a single log line it reached 88.1% vs 95.2% for RRF, so RRF
   stays. Weighted RRF tuned by 2-fold cross-validation picked different weights per fold
   (0.0 and 0.5), a sign there is no stable gain to be had from tuning.
7. **Bigger models are not free wins.** `bge-base` lifts hybrid MRR to 0.829 at 2.4× the
   query latency; `bge-reranker-base` reaches MRR 0.850 but costs ~2.1 s p50 per query on
   CPU. Neither is worth it for an agent that must answer within seconds.
8. **Multi-query fusion did not help** the agent's evidence queries; concatenation was
   equal or better in 10 of 12 comparisons, so the agent sends one query.

## 7. Deployment trade-off: ONNX instead of PyTorch

`sentence-transformers` pulls in PyTorch. The backend instead runs the same model as
ONNX on onnxruntime via fastembed, and the Docker build bakes the ONNX files into the
image (`FASTEMBED_CACHE_PATH=/opt/models`) so containers start offline.
`benchmarks/benchmark_embedding_runtime.py` measures both runtimes in isolated
processes (same model, same 244 chunks and 64 queries, CPU only):

| | PyTorch (sentence-transformers) | ONNX fp32 (fastembed) | ONNX optimised (fastembed, used) |
| :--- | ---: | ---: | ---: |
| RSS after model load | 573 MiB | 299 MiB | **267 MiB** |
| Peak RSS | 767 MiB | 407 MiB | **371 MiB** |
| Import + model load | 5.8 s | 0.7 s | **0.6 s** |
| Embed 244 chunks | 11.1 s | **5.3 s** | 5.9 s |
| Single-query latency p50 | 39 ms | **10 ms** | **10 ms** |
| Dense MRR@10 on the labelled set | 0.764 | 0.764 | 0.764 |
| Top-10 overlap with PyTorch | — | 100% | 100% |
| Installed packages | torch 770 + transformers 107 MiB | onnxruntime 76 + fastembed 1 MiB | same |

Retrieval quality is unchanged (embedding cosine to the PyTorch reference ≈ 0.999999).
The saving is about **2.1× RAM**, less than the 3× often quoted: the interpreter, the
tokenizer and the model weights are the same in both, and PyTorch's own overhead is what
goes away. The bigger wins in practice are the ~11× smaller install (smaller image,
faster CI) and an 8× faster cold start.

## 8. Reproduce

```bash
PYTHONPATH=. python -m benchmarks.benchmark_retrieval --trials 10 --seed-offset 10000 --ablations
pip install -r requirements-bench.txt --extra-index-url https://download.pytorch.org/whl/cpu
PYTHONPATH=. python -m benchmarks.benchmark_embedding_runtime
```

With PostgreSQL + pgvector: add `--store pgvector --dsn postgresql://user:pass@host/db`.
