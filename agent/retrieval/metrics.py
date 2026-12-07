"""Ranking metrics for retrieval evaluation (binary relevance)."""

from __future__ import annotations

import math
from typing import Iterable, List, Sequence, Set


def recall_at_k(ranked: Sequence[str], relevant: Set[str], k: int) -> float:
    """Fraction of the relevant items that appear in the top k."""
    if not relevant:
        return 0.0
    return len(set(ranked[:k]) & relevant) / len(relevant)


def hit_at_k(ranked: Sequence[str], relevant: Set[str], k: int) -> float:
    """1 if at least one relevant item is in the top k (a.k.a. success@k)."""
    return 1.0 if set(ranked[:k]) & relevant else 0.0


def reciprocal_rank(ranked: Sequence[str], relevant: Set[str], k: int = 10) -> float:
    """1 / rank of the first relevant item within the top k, else 0. Averaged -> MRR@k."""
    for i, item in enumerate(ranked[:k], start=1):
        if item in relevant:
            return 1.0 / i
    return 0.0


def ndcg_at_k(ranked: Sequence[str], relevant: Set[str], k: int) -> float:
    dcg = sum(1.0 / math.log2(i + 1) for i, item in enumerate(ranked[:k], start=1) if item in relevant)
    ideal = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(relevant), k) + 1))
    return dcg / ideal if ideal else 0.0


def dedupe_to_docs(ranked_chunk_ids: Iterable[str]) -> List[str]:
    """Collapse a chunk ranking to a document ranking (first occurrence wins)."""
    seen, out = set(), []
    for cid in ranked_chunk_ids:
        doc = cid.split("#", 1)[0]
        if doc not in seen:
            seen.add(doc)
            out.append(doc)
    return out


def mean(values: Iterable[float]) -> float:
    vals = list(values)
    return sum(vals) / len(vals) if vals else 0.0
