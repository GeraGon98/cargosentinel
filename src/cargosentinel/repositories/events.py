"""Persistencia de eventos externos y de sus vínculos con embarques.

Ambas operaciones son idempotentes: se identifican por sus llaves únicas del esquema.
Hacen `flush`, no `commit`; quien abre la sesión decide cuándo confirmar.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from cargosentinel.contracts.events import ExternalEventInput, LinkedExternalEvent
from cargosentinel.contracts.risk import EventShipmentMatch
from cargosentinel.repositories.models import EventShipmentLink, ExternalEvent


def upsert_event(
    session: Session, event: ExternalEventInput, raw_payload: dict | None = None
) -> ExternalEvent:
    row = session.scalars(
        select(ExternalEvent).where(
            ExternalEvent.source == event.source,
            ExternalEvent.source_event_id == event.source_event_id,
        )
    ).one_or_none()
    if row is None:
        row = ExternalEvent(source=event.source, source_event_id=event.source_event_id)
        session.add(row)
    row.category = event.category
    row.severity = event.severity
    row.title = event.title
    row.description = event.description
    row.latitude = Decimal(str(event.latitude))
    row.longitude = Decimal(str(event.longitude))
    row.occurred_at = event.occurred_at
    row.expires_at = event.expires_at
    row.raw_payload = raw_payload or event.model_dump(mode="json")
    session.flush()
    return row


def upsert_link(
    session: Session, event_id: uuid.UUID, match: EventShipmentMatch
) -> EventShipmentLink:
    shipment_id = match.shipment.shipment_id
    row = session.scalars(
        select(EventShipmentLink).where(
            EventShipmentLink.event_id == event_id,
            EventShipmentLink.shipment_id == shipment_id,
        )
    ).one_or_none()
    if row is None:
        row = EventShipmentLink(event_id=event_id, shipment_id=shipment_id)
        session.add(row)
    row.match_method = match.match_method
    row.confidence_score = Decimal(str(match.confidence_score))
    row.rationale = match.rationale
    session.flush()
    return row


MAX_TITLE_CHARS = 160
MAX_DESCRIPTION_CHARS = 500


def _clip(text: str | None, limit: int) -> str | None:
    if text is None or len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _linked(event: ExternalEvent, link: EventShipmentLink) -> LinkedExternalEvent:
    """Vista para el LLM: recorta textos largos de la fuente; el original queda en la base."""
    return LinkedExternalEvent(
        source=event.source,
        source_event_id=event.source_event_id,
        category=event.category,
        severity=event.severity,
        title=_clip(event.title, MAX_TITLE_CHARS),
        description=_clip(event.description, MAX_DESCRIPTION_CHARS),
        occurred_at=event.occurred_at,
        expires_at=event.expires_at,
        confidence_score=float(link.confidence_score),
        rationale=link.rationale,
    )


def active_events_by_shipment(
    session: Session,
    shipment_ids: Iterable[uuid.UUID],
    now: datetime | None = None,
    limit_per_shipment: int = 5,
) -> dict[uuid.UUID, list[LinkedExternalEvent]]:
    """Eventos vigentes por embarque. Sin `expires_at` se consideran vigentes; los vínculos
    rechazados por una persona no se muestran."""
    ids = list(shipment_ids)
    if not ids:
        return {}
    now = now or datetime.now(UTC)
    query = (
        select(ExternalEvent, EventShipmentLink)
        .join(EventShipmentLink, EventShipmentLink.event_id == ExternalEvent.id)
        .where(
            EventShipmentLink.shipment_id.in_(ids),
            EventShipmentLink.status != "rejected",
            or_(ExternalEvent.expires_at.is_(None), ExternalEvent.expires_at > now),
        )
        .order_by(EventShipmentLink.confidence_score.desc(), ExternalEvent.occurred_at.desc())
    )
    grouped: dict[uuid.UUID, list[LinkedExternalEvent]] = {}
    for event, link in session.execute(query):
        bucket = grouped.setdefault(link.shipment_id, [])
        if len(bucket) < limit_per_shipment:
            bucket.append(_linked(event, link))
    return grouped


def list_events_for_shipment(
    session: Session, shipment_id: uuid.UUID, now: datetime | None = None, limit: int = 5
) -> list[LinkedExternalEvent]:
    return active_events_by_shipment(session, [shipment_id], now, limit).get(shipment_id, [])
