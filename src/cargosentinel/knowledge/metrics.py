"""Métricas de recuperación sobre citas (`documento#sección`), con relevancia binaria."""

from __future__ import annotations

import math
from dataclasses import dataclass


def hit_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    return 1.0 if any(c in relevant for c in retrieved[:k]) else 0.0


def recall_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 0.0
    return len(relevant & set(retrieved[:k])) / len(relevant)


def reciprocal_rank(retrieved: list[str], relevant: set[str]) -> float:
    for position, citation in enumerate(retrieved, start=1):
        if citation in relevant:
            return 1 / position
    return 0.0


def ndcg_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    seen: set[str] = set()
    dcg = 0.0
    for position, citation in enumerate(retrieved[:k], start=1):
        if citation in relevant and citation not in seen:
            dcg += 1 / math.log2(position + 1)
            seen.add(citation)
    ideal = sum(1 / math.log2(p + 1) for p in range(1, min(len(relevant), k) + 1))
    return dcg / ideal if ideal else 0.0


@dataclass(frozen=True)
class RetrievalScores:
    cases: int
    hit_at_1: float
    hit_at_5: float
    recall_at_5: float
    mrr: float
    ndcg_at_10: float


def score_runs(runs: list[tuple[list[str], set[str]]]) -> RetrievalScores:
    """`runs` es una lista de (citas recuperadas en orden, citas relevantes)."""
    n = len(runs) or 1

    def mean(fn) -> float:
        return round(sum(fn(retrieved, relevant) for retrieved, relevant in runs) / n, 3)

    return RetrievalScores(
        cases=len(runs),
        hit_at_1=mean(lambda r, rel: hit_at_k(r, rel, 1)),
        hit_at_5=mean(lambda r, rel: hit_at_k(r, rel, 5)),
        recall_at_5=mean(lambda r, rel: recall_at_k(r, rel, 5)),
        mrr=mean(reciprocal_rank),
        ndcg_at_10=mean(lambda r, rel: ndcg_at_k(r, rel, 10)),
    )
