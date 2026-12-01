"""Carga del corpus markdown y corte en chunks por sección.

Cada documento vive en `data/docs/<doc_type>/<nombre>.md`; su código (`policy/cold-chain`)
y la sección del chunk forman la cita `[policy/cold-chain#Rango de temperatura]`. Se corta
por encabezados `##`/`###` y, si una sección rebasa `max_chars`, por párrafos con un traslape
de `overlap` caracteres para no partir una idea en dos chunks sin contexto.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

DocType = Literal["policy", "runbook", "sla", "contract"]
DOC_TYPES: tuple[str, ...] = ("policy", "runbook", "sla", "contract")
INTRO_SECTION = "Introducción"
MAX_CHARS = 900
OVERLAP = 120

_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*$")


@dataclass(frozen=True)
class SourceDocument:
    code: str
    doc_type: str
    title: str
    text: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class TextChunk:
    ordinal: int
    section: str
    text: str


def load_documents(root: Path | str) -> list[SourceDocument]:
    root = Path(root)
    documents = []
    for path in sorted(root.glob("*/*.md")):
        doc_type = path.parent.name
        if doc_type not in DOC_TYPES:
            raise ValueError(f"{path}: la carpeta debe ser una de {', '.join(DOC_TYPES)}")
        text = path.read_text(encoding="utf-8")
        documents.append(
            SourceDocument(
                code=f"{doc_type}/{path.stem}",
                doc_type=doc_type,
                title=_title(text) or path.stem,
                text=text,
            )
        )
    return documents


def _title(text: str) -> str | None:
    for line in text.splitlines():
        match = _HEADING.match(line)
        if match and len(match.group(1)) == 1:
            return match.group(2)
    return None


def _sections(text: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, list[str]]] = [(INTRO_SECTION, [])]
    parent = None
    for line in text.splitlines():
        match = _HEADING.match(line)
        if match is None:
            sections[-1][1].append(line)
            continue
        level, name = len(match.group(1)), match.group(2)
        if level == 1:
            continue
        if level == 2:
            parent = name
            sections.append((name, []))
        else:
            sections.append((f"{parent} > {name}" if parent else name, []))
    return [(name, "\n".join(lines).strip()) for name, lines in sections if "".join(lines).strip()]


def _tail(text: str, overlap: int) -> str:
    if overlap <= 0 or len(text) <= overlap:
        return ""
    tail = text[-overlap:]
    space = tail.find(" ")
    return tail[space + 1 :] if space >= 0 else tail


def _split_long(paragraph: str, max_chars: int) -> list[str]:
    words, pieces, current = paragraph.split(), [], ""
    for word in words:
        if current and len(current) + 1 + len(word) > max_chars:
            pieces.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        pieces.append(current)
    return pieces


def _pack(body: str, max_chars: int, overlap: int) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    units = [piece for p in paragraphs for piece in _split_long(p, max_chars)]
    pieces: list[str] = []
    current = ""
    for unit in units:
        if current and len(current) + 2 + len(unit) > max_chars:
            pieces.append(current)
            carry = _tail(current, overlap)
            current = f"{carry}\n\n{unit}" if carry else unit
        else:
            current = f"{current}\n\n{unit}" if current else unit
    if current:
        pieces.append(current)
    return pieces


def chunk_markdown(
    text: str, *, max_chars: int = MAX_CHARS, overlap: int = OVERLAP
) -> list[TextChunk]:
    chunks = []
    for section, body in _sections(text):
        for piece in _pack(body, max_chars, overlap):
            chunks.append(TextChunk(ordinal=len(chunks), section=section, text=piece))
    return chunks


def embed_text(title: str, chunk: TextChunk) -> str:
    """Texto que se embebe: el título y la sección dan contexto al párrafo."""
    return f"{title} > {chunk.section}\n{chunk.text}"
