"""Fusión de rankings con Reciprocal Rank Fusion: `score = Σ 1 / (k + posición)`.

RRF solo usa posiciones, así que no hay que calibrar la similitud coseno contra `ts_rank_cd`,
que viven en escalas distintas.
"""

from __future__ import annotations

from cargosentinel.knowledge.store import Hit

RRF_K = 60


def rrf(rankings: list[list[Hit]], *, k: int = RRF_K, limit: int | None = None) -> list[Hit]:
    scores: dict[str, float] = {}
    first: dict[str, Hit] = {}
    for ranking in rankings:
        for position, hit in enumerate(ranking, start=1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1 / (k + position)
            first.setdefault(hit.chunk_id, hit)
    ordered = sorted(scores, key=lambda chunk_id: scores[chunk_id], reverse=True)
    fused = [first[chunk_id].with_score(scores[chunk_id]) for chunk_id in ordered]
    return fused[:limit] if limit is not None else fused
