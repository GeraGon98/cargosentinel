"""Consultas de incidentes operativos y del estado necesario para validar propuestas."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cargosentinel.repositories.models import Incident, Location, Route, Shipment


@dataclass(frozen=True)
class OpenIncident:
    reference: str
    type: str
    severity: str


@dataclass(frozen=True)
class ShipmentRouting:
    reference: str
    status: str
    destination_code: str


def open_incidents_by_shipment(
    session: Session, references: Iterable[str]
) -> dict[str, list[OpenIncident]]:
    """Incidentes abiertos agrupados por referencia de embarque."""
    references = list(references)
    if not references:
        return {}
    rows = session.execute(
        select(Shipment.reference, Incident.reference, Incident.type, Incident.severity)
        .join(Shipment, Incident.shipment_id == Shipment.id)
        .where(Shipment.reference.in_(references), Incident.status == "open")
        .order_by(Incident.reference)
    ).all()
    grouped: dict[str, list[OpenIncident]] = defaultdict(list)
    for shipment_reference, reference, kind, severity in rows:
        grouped[shipment_reference].append(OpenIncident(reference, kind, severity))
    return grouped


def get_shipment_routing(session: Session, reference: str) -> ShipmentRouting | None:
    row = session.execute(
        select(Shipment.reference, Shipment.status, Location.code)
        .join(Route, Shipment.route_id == Route.id)
        .join(Location, Route.destination_location_id == Location.id)
        .where(func.upper(Shipment.reference) == reference.strip().upper())
    ).one_or_none()
    return ShipmentRouting(*row) if row else None


def location_exists(session: Session, code: str) -> bool:
    query = select(func.count()).select_from(Location).where(Location.code == code.upper())
    return session.scalar(query) > 0
