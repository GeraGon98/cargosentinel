"""Contrato de un evento externo normalizado, independiente de la fuente."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

EventCategory = Literal["weather", "earthquake", "strike", "closure", "other"]
Severity = Literal["low", "medium", "high", "critical"]

SEVERITY_ORDER: tuple[Severity, ...] = ("low", "medium", "high", "critical")


class ExternalEventInput(BaseModel):
    source: str = Field(min_length=1)
    source_event_id: str = Field(min_length=1)
    category: EventCategory
    severity: Severity
    title: str = Field(min_length=1)
    description: str | None = None
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    occurred_at: datetime
    expires_at: datetime | None = None


class LinkedExternalEvent(BaseModel):
    """Evento externo ya vinculado a un embarque, con la evidencia del join."""

    source: str
    source_event_id: str
    category: EventCategory
    severity: Severity
    title: str
    description: str | None = None
    occurred_at: datetime
    expires_at: datetime | None = None
    confidence_score: float = Field(ge=0, le=1)
    rationale: str
