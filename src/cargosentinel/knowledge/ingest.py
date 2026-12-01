"""Ingesta idempotente del corpus a `documents` y `chunks`.

Un documento se reprocesa solo si cambió su `sha256` o el modelo de embeddings; si no, no se
paga ni un embedding. Los documentos son contenido no confiable: uno con instrucciones
inyectadas no se indexa (y si ya estaba, se retira), igual que los eventos externos.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from cargosentinel.knowledge.chunking import SourceDocument, chunk_markdown, embed_text
from cargosentinel.knowledge.embeddings import EmbeddingProvider
from cargosentinel.repositories.models import Chunk, Document
from cargosentinel.security.gateway import SecurityGateway


@dataclass
class IngestSummary:
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)
    chunks: int = 0


def ingest_documents(
    session: Session,
    documents: list[SourceDocument],
    embedder: EmbeddingProvider,
    *,
    gateway: SecurityGateway | None = None,
    prune: bool = True,
) -> IngestSummary:
    gateway = gateway or SecurityGateway()
    summary = IngestSummary()
    existing = {row.code: row for row in session.scalars(select(Document))}
    seen: set[str] = set()

    for doc in documents:
        seen.add(doc.code)
        row = existing.get(doc.code)
        decision = gateway.screen_untrusted(
            [doc.text], action=f"document_ingest:{doc.code}", origin="ingestion"
        )
        if not decision.allowed:
            summary.blocked.append(doc.code)
            if row is not None:
                session.delete(row)
            continue
        if row is not None and row.sha256 == doc.sha256 and row.embed_model == embedder.model:
            summary.unchanged.append(doc.code)
            continue

        chunks = chunk_markdown(doc.text)
        vectors = embedder.embed_documents([embed_text(doc.title, chunk) for chunk in chunks])
        if row is None:
            row = Document(code=doc.code)
            session.add(row)
            summary.added.append(doc.code)
        else:
            session.execute(delete(Chunk).where(Chunk.document_id == row.id))
            session.expire(row, ["chunks"])
            row.updated_at = func.now()
            summary.updated.append(doc.code)
        row.title = doc.title
        row.doc_type = doc.doc_type
        row.sha256 = doc.sha256
        row.embed_model = embedder.model
        session.flush()
        session.add_all(
            Chunk(
                document_id=row.id,
                ordinal=chunk.ordinal,
                section=chunk.section,
                text=chunk.text,
                embedding=vector,
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        )
        summary.chunks += len(chunks)

    if prune:
        for code in sorted(set(existing) - seen):
            session.delete(existing[code])
            summary.removed.append(code)
    session.flush()
    return summary
