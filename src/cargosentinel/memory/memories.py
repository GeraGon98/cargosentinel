"""Memoria de largo plazo: lo que el asistente sabe de cada actor entre sesiones.

Tipos de CoALA: `semantic` (hechos del usuario y su trabajo), `episodic` (lo que pasó) y
`procedural` (cómo quiere que se le responda). Cada recuerdo caduca (`expires_at`) y se
puede borrar uno por uno o todos los de un actor. El puntaje suma la similitud coseno y un
poco de recencia, como en Generative Agents: la similitud manda y la recencia desempata.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from cargosentinel.knowledge.embeddings import EmbeddingProvider
from cargosentinel.repositories.models import Memory

MemoryKind = Literal["semantic", "episodic", "procedural"]
DEFAULT_TTL_DAYS: dict[str, int] = {"semantic": 180, "episodic": 30, "procedural": 365}
DECAY_PER_HOUR = 0.995
RECENCY_WEIGHT = 0.1
DUPLICATE_SIMILARITY = 0.92
CANDIDATES = 20


@dataclass(frozen=True)
class MemoryHit:
    id: str
    text: str
    kind: str
    updated_at: datetime
    similarity: float
    score: float


def recency(updated_at: datetime, now: datetime) -> float:
    hours = max((now - updated_at).total_seconds() / 3600, 0)
    return DECAY_PER_HOUR**hours


def combined_score(similarity: float, updated_at: datetime, now: datetime) -> float:
    return similarity + RECENCY_WEIGHT * recency(updated_at, now)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class MemoryStore:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        embedder: Callable[[], EmbeddingProvider],
        *,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.session_factory = session_factory
        self.embedder = embedder
        self.clock = clock

    def _active(self, actor: str, now: datetime):
        return (Memory.actor == actor, or_(Memory.expires_at.is_(None), Memory.expires_at > now))

    def add(
        self,
        actor: str,
        text: str,
        kind: MemoryKind,
        *,
        session_id: str | None = None,
        ttl_days: int | None = None,
    ) -> tuple[str, bool]:
        """Guarda el recuerdo o, si ya existe uno casi igual, lo actualiza. Devuelve
        `(id, creado)`."""
        now = self.clock()
        embedder = self.embedder()
        vector = embedder.embed_documents([text])[0]
        expires_at = now + timedelta(days=ttl_days or DEFAULT_TTL_DAYS[kind])
        distance = Memory.embedding.cosine_distance(vector)
        with self.session_factory() as db, db.begin():
            nearest = db.execute(
                select(Memory, distance.label("distance"))
                .where(*self._active(actor, now))
                .order_by(distance)
                .limit(1)
            ).first()
            if nearest is not None and 1 - nearest.distance >= DUPLICATE_SIMILARITY:
                row = nearest.Memory
                row.text, row.kind, row.embedding = text, kind, vector
                row.updated_at, row.expires_at = now, expires_at
                return str(row.id), False
            row = Memory(
                actor=actor,
                text=text,
                kind=kind,
                embedding=vector,
                embed_model=embedder.model,
                session_id=session_id,
                created_at=now,
                updated_at=now,
                expires_at=expires_at,
            )
            db.add(row)
            db.flush()
            return str(row.id), True

    def search(self, actor: str, query: str, *, k: int = 4) -> list[MemoryHit]:
        now = self.clock()
        vector = self.embedder().embed_query(query)
        distance = Memory.embedding.cosine_distance(vector)
        with self.session_factory() as db:
            rows = db.execute(
                select(Memory, distance.label("distance"))
                .where(*self._active(actor, now))
                .order_by(distance)
                .limit(CANDIDATES)
            ).all()
        hits = [
            MemoryHit(
                id=str(row.Memory.id),
                text=row.Memory.text,
                kind=row.Memory.kind,
                updated_at=row.Memory.updated_at,
                similarity=round(1 - row.distance, 4),
                score=round(combined_score(1 - row.distance, row.Memory.updated_at, now), 4),
            )
            for row in rows
        ]
        return sorted(hits, key=lambda hit: hit.score, reverse=True)[:k]

    def list_active(self, actor: str) -> list[Memory]:
        with self.session_factory() as db:
            return list(
                db.scalars(
                    select(Memory)
                    .where(*self._active(actor, self.clock()))
                    .order_by(Memory.updated_at.desc())
                )
            )

    def forget(self, actor: str, memory_id: str) -> bool:
        try:
            parsed = uuid.UUID(memory_id)
        except ValueError:
            return False
        with self.session_factory() as db, db.begin():
            result = db.execute(delete(Memory).where(Memory.id == parsed, Memory.actor == actor))
            return result.rowcount > 0

    def purge(self, actor: str) -> int:
        with self.session_factory() as db, db.begin():
            return db.execute(delete(Memory).where(Memory.actor == actor)).rowcount

    def purge_expired(self) -> int:
        with self.session_factory() as db, db.begin():
            return db.execute(delete(Memory).where(Memory.expires_at <= self.clock())).rowcount
