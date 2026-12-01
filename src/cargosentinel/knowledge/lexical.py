"""Búsqueda léxica con el full-text search de PostgreSQL (configuración `spanish`).

`websearch_to_tsquery` exige todas las palabras por defecto, demasiado estricto para una
pregunta en lenguaje natural: los términos se unen con `or` y `ts_rank_cd` premia los chunks
que contienen más de ellos y más juntos. Gana en códigos exactos (USHOU, SKU-VAC-01).
"""

from __future__ import annotations

import re

from sqlalchemy import func
from sqlalchemy.orm import Session

from cargosentinel.knowledge.store import Hit, base_query, to_hit
from cargosentinel.repositories.models import Chunk

_TERM = re.compile(r"[\w][\w-]*", re.UNICODE)
_STOPWORDS = frozenset(
    "que qué con por para los las del una uno unos unas como cómo más pero sus este esta "
    "esto ese esa son está hay muy sin sobre entre cuando cuándo también desde hasta donde "
    "dónde cada cuál cuáles quién debe puede tiene hace cuánto cuántos cuántas".split()
)
MAX_TERMS = 16


def lexical_query(text: str) -> str:
    terms = [
        term
        for term in dict.fromkeys(t.lower() for t in _TERM.findall(text))
        if len(term) > 2 and term not in _STOPWORDS
    ][:MAX_TERMS]
    return " or ".join(terms)


def lexical_search(
    session: Session, query: str, *, k: int = 5, doc_type: str | None = None
) -> list[Hit]:
    terms = lexical_query(query)
    if not terms:
        return []
    tsquery = func.websearch_to_tsquery("spanish", terms)
    rank = func.ts_rank_cd(Chunk.tsv, tsquery)
    rows = session.execute(
        base_query(doc_type)
        .add_columns(rank.label("rank"))
        .where(Chunk.tsv.op("@@")(tsquery))
        .order_by(rank.desc(), Chunk.ordinal)
        .limit(k)
    ).all()
    return [to_hit(chunk, document, score) for chunk, document, score in rows]
