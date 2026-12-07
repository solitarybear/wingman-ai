"""Sparse, dense, fused and reranked retrieval over knowledge-base chunks.

All retrievers return ``[(chunk_id, score), ...]`` sorted best-first, so fusion only
ever consumes *ranks*: BM25 scores are unbounded and cosine similarities live in
[-1, 1], so adding raw scores would be meaningless.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from rank_bm25 import BM25Okapi

from agent.retrieval.corpus import Chunk
from agent.retrieval.embeddings import Embedder
from agent.retrieval.vector_store import VectorStore

logger = logging.getLogger("wingman.retrieval")

Ranking = List[Tuple[str, float]]

RRF_K = 60
DEFAULT_RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"

_STOPWORDS = frozenset(
    "a an and are as at be been but by for from has have if in into is it its of on or "
    "so than that the their then there these this to was were when which while will with".split()
)
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def tokenize(text: str) -> List[str]:
    """Lower-cased word tokens; CamelCase identifiers also contribute their parts.

    ``ConnectionPoolTimeoutError`` -> ``connectionpooltimeouterror connection pool timeout error``
    so exception class names in logs can match prose in runbooks. This gives BM25 a
    fair, reasonably strong baseline rather than a strawman.
    """
    tokens: List[str] = []
    for raw in re.findall(r"[A-Za-z0-9_]+", text):
        parts = [p for p in _CAMEL.sub(" ", raw).replace("_", " ").split() if p]
        whole = raw.lower()
        if whole not in _STOPWORDS:
            tokens.append(whole)
        if len(parts) > 1:
            tokens.extend(p.lower() for p in parts if p.lower() not in _STOPWORDS)
    return tokens


class BM25Retriever:
    name = "bm25"

    def __init__(self, chunks: Sequence[Chunk]):
        self._ids = [c.chunk_id for c in chunks]
        self._bm25 = BM25Okapi([tokenize(c.text) for c in chunks])

    def search(self, query: str, k: int) -> Ranking:
        q = tokenize(query)
        if not q:
            return []
        scores = self._bm25.get_scores(q)
        order = np.argsort(-scores)[:k]
        return [(self._ids[i], float(scores[i])) for i in order if scores[i] > 0]


class DenseRetriever:
    name = "dense"

    def __init__(self, embedder: Embedder, store: VectorStore):
        self.embedder = embedder
        self.store = store

    def search(self, query: str, k: int) -> Ranking:
        if not query.strip():
            return []
        return self.store.search(self.embedder.embed_query(query), k)


def reciprocal_rank_fusion(
    rankings: Dict[str, Ranking], k: int = RRF_K, weights: Optional[Dict[str, float]] = None
) -> List[Tuple[str, float, Dict[str, int]]]:
    """score(d) = sum_i w_i / (k + rank_i(d)), ranks starting at 1.

    Documents missing from a ranking simply get no contribution from it.
    Returns (chunk_id, fused_score, {retriever: rank}) sorted best-first.
    """
    fused: Dict[str, float] = {}
    ranks: Dict[str, Dict[str, int]] = {}
    for name, ranking in rankings.items():
        w = (weights or {}).get(name, 1.0)
        for rank, (doc_id, _score) in enumerate(ranking, start=1):
            fused[doc_id] = fused.get(doc_id, 0.0) + w / (k + rank)
            ranks.setdefault(doc_id, {})[name] = rank
    # Ties broken by best individual rank, then id, for deterministic output.
    return sorted(
        ((d, s, ranks[d]) for d, s in fused.items()),
        key=lambda t: (-t[1], min(t[2].values()), t[0]),
    )


def minmax_fusion(rankings: Dict[str, Ranking], weights: Optional[Dict[str, float]] = None) -> List[Tuple[str, float, Dict[str, int]]]:
    """Alternative fusion: min-max normalise each retriever's scores to [0, 1] and sum.

    Kept for the fusion ablation; RRF remains the default (see docs/RETRIEVAL_DESIGN.md).
    """
    fused: Dict[str, float] = {}
    ranks: Dict[str, Dict[str, int]] = {}
    for name, ranking in rankings.items():
        if not ranking:
            continue
        w = (weights or {}).get(name, 1.0)
        vals = [s for _, s in ranking]
        lo, hi = min(vals), max(vals)
        for rank, (doc_id, s) in enumerate(ranking, start=1):
            fused[doc_id] = fused.get(doc_id, 0.0) + w * ((s - lo) / (hi - lo) if hi > lo else 1.0)
            ranks.setdefault(doc_id, {})[name] = rank
    return sorted(((d, s, ranks[d]) for d, s in fused.items()), key=lambda t: (-t[1], min(t[2].values()), t[0]))


class CrossEncoderReranker:
    """Cross-encoder (query, passage) scorer, ONNX via fastembed."""

    def __init__(self, model_name: str = DEFAULT_RERANK_MODEL):
        from fastembed.rerank.cross_encoder import TextCrossEncoder
        from agent.retrieval.embeddings import model_cache_dir

        self.name = model_name
        self._model = TextCrossEncoder(model_name=model_name, cache_dir=model_cache_dir())
        self._lock = threading.Lock()

    def score(self, query: str, passages: Sequence[str]) -> List[float]:
        if not passages:
            return []
        with self._lock:
            return [float(s) for s in self._model.rerank(query, list(passages), batch_size=32)]
