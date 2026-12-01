"""Decisión del enrutador del chat: qué capa atiende cada mensaje."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ChatRoute = Literal["operations", "general", "off_topic"]
KnowledgeHint = Literal["operations_data", "documents", "graph", "memory", "none"]


class RouteDecision(BaseModel):
    reason: str = Field(max_length=200, description="Justificación breve, antes de decidir.")
    route: ChatRoute
    knowledge_hint: KnowledgeHint | None = Field(
        default=None, description="Fuente sugerida; solo para la ruta operations."
    )
