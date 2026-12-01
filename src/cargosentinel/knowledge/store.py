"""Búsqueda vectorial sobre `chunks` (distancia coseno de pgvector)."""

from __future__ import annotations

from dataclasses import dataclass, replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from cargosentinel.repositories.models import Chunk, Document


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    document: str
    title: str
    doc_type: str
    section: str
    text: str
    score: float

    @property
    def citation(self) -> str:
        return f"{self.document}#{self.section}"

    def with_score(self, score: float) -> Hit:
        return replace(self, score=round(score, 4))


def base_query(doc_type: str | None):
    query = select(Chunk, Document).join(Document, Chunk.document_id == Document.id)
    if doc_type:
        query = query.where(Document.doc_type == doc_type)
    return query


def to_hit(chunk: Chunk, document: Document, score: float) -> Hit:
    return Hit(
        chunk_id=str(chunk.id),
        document=document.code,
        title=document.title,
        doc_type=document.doc_type,
        section=chunk.section,
        text=chunk.text,
        score=round(float(score), 4),
    )


def vector_search(
    session: Session, query_vector: list[float], *, k: int = 5, doc_type: str | None = None
) -> list[Hit]:
    distance = Chunk.embedding.cosine_distance(query_vector)
    rows = session.execute(
        base_query(doc_type).add_columns(distance.label("distance")).order_by(distance).limit(k)
    ).all()
    return [to_hit(chunk, document, 1 - dist) for chunk, document, dist in rows]
