"""Contratos de las tools de conocimiento: documentos, grafo operativo y memoria."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DocTypeArg = Literal["policy", "runbook", "sla", "contract"]
SearchModeArg = Literal["vector", "lexical", "hybrid"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchDocumentsArgs(_Strict):
    query: str = Field(
        min_length=3, max_length=300, description="Pregunta o términos a buscar en documentos"
    )
    doc_type: DocTypeArg | None = Field(
        default=None, description="policy, runbook, sla o contract; omítelo si dudas"
    )
    mode: SearchModeArg = Field(
        default="hybrid", description="hybrid por defecto; lexical para códigos exactos"
    )
    rerank: bool = Field(default=False, description="true si la primera búsqueda fue ambigua")
    k: int = Field(default=4, ge=1, le=5)


class QueryNetworkGraphArgs(_Strict):
    question: str = Field(min_length=3, max_length=300, description="La pregunta del usuario")
    entity: str | None = Field(
        default=None,
        max_length=80,
        description="Entidad de partida: SHP-0001, CUS-002, SKU-VAC-01, USHOU, OCN o un nombre",
    )
    hops: int = Field(default=2, ge=1, le=3, description="Saltos para propagar el riesgo")
    k: int = Field(default=4, ge=1, le=6)


class RecallMemoryArgs(_Strict):
    query: str = Field(min_length=3, max_length=300, description="Qué recordar del usuario")
    k: int = Field(default=4, ge=1, le=8)
