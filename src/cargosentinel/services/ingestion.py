"""Caso de uso: persistir eventos externos y vincularlos con los embarques activos.

Corre dentro de la sesión de quien llama, así que eventos y vínculos se confirman juntos.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from sqlalchemy.orm import Session, sessionmaker

from cargosentinel.contracts.events import ExternalEventInput
from cargosentinel.contracts.risk import EventShipmentMatch
from cargosentinel.contracts.shipments import ShipmentSummary
from cargosentinel.ingestion.base import FetchedEvent, build_http_client
from cargosentinel.ingestion.sources import ALL_SOURCES, FetchReport, fetch_sources
from cargosentinel.repositories.events import upsert_event, upsert_link
from cargosentinel.repositories.shipments import list_active_destinations, list_active_shipments
from cargosentinel.security.gateway import SecurityGateway
from cargosentinel.services.event_matching import DEFAULT_RADIUS_KM, find_affected_shipments


@dataclass(frozen=True)
class IngestedEvent:
    event: ExternalEventInput
    matches: list[EventShipmentMatch]


@dataclass(frozen=True)
class IngestionSummary:
    results: list[IngestedEvent] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)

    @property
    def events_ingested(self) -> int:
        return len(self.results)

    @property
    def links_created(self) -> int:
        return sum(len(result.matches) for result in self.results)

    @property
    def matched_shipments(self) -> list[str]:
        return sorted(
            {match.shipment.reference for result in self.results for match in result.matches}
        )


def _passes_firewall(item: FetchedEvent, gateway: SecurityGateway) -> bool:
    """El texto de la fuente llega después al LLM vía herramientas: se revisa antes de
    persistirlo para que un evento envenenado nunca entre a la base ni al join."""
    event = item.event
    decision = gateway.screen_untrusted(
        [event.title, event.description],
        action=f"ingest_event:{event.source_event_id}"[:128],
        origin=f"ingestion:{event.source}",
    )
    return decision.allowed


def ingest_events(
    session: Session,
    items: Iterable[FetchedEvent],
    shipments: list[ShipmentSummary],
    radius_km: float = DEFAULT_RADIUS_KM,
    gateway: SecurityGateway | None = None,
) -> IngestionSummary:
    gateway = gateway or SecurityGateway()
    results, blocked = [], []
    for item in items:
        if not _passes_firewall(item, gateway):
            blocked.append(item.event.source_event_id)
            continue
        event_row = upsert_event(session, item.event, raw_payload=item.raw_payload)
        matches = find_affected_shipments(item.event, shipments, radius_km=radius_km)
        for match in matches:
            upsert_link(session, event_row.id, match)
        results.append(IngestedEvent(event=item.event, matches=matches))
    return IngestionSummary(results=results, blocked=blocked)


def refresh_from_sources(
    session_factory: sessionmaker[Session] | Callable[[], Session],
    radius_km: float = DEFAULT_RADIUS_KM,
    gateway: SecurityGateway | None = None,
) -> tuple[FetchReport, IngestionSummary]:
    """Consulta todas las fuentes y vincula sus eventos. Las llamadas HTTP van fuera de
    cualquier transacción para no retener conexiones de la base mientras se espera la red."""
    with session_factory() as session:
        us_locations = list_active_destinations(session, country_code="US")
        shipments = list_active_shipments(session)
    with build_http_client() as client:
        report = fetch_sources(client, ALL_SOURCES, us_locations=us_locations)
    with session_factory() as session, session.begin():
        summary = ingest_events(
            session, report.items, shipments, radius_km=radius_km, gateway=gateway
        )
    return report, summary
