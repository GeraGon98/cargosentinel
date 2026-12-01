"""Adaptador NWS: alertas meteorológicas activas en EE. UU. (GeoJSON, público y sin llave).

Documentación: https://www.weather.gov/documentation/services-web-api
El API exige un User-Agent identificable y solo cubre territorio estadounidense.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

import httpx

from cargosentinel.contracts.events import ExternalEventInput, Severity
from cargosentinel.contracts.shipments import LocationRef
from cargosentinel.ingestion.base import FetchedEvent, IngestionError, get_json

SOURCE = "nws"
ALERTS_URL = "https://api.weather.gov/alerts/active"

NWS_SEVERITY: dict[str, Severity] = {
    "Minor": "low",
    "Moderate": "medium",
    "Severe": "high",
    "Extreme": "critical",
}


def _ring_centroid(ring: list[list[float]]) -> tuple[float, float]:
    points = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
    lon = sum(p[0] for p in points) / len(points)
    lat = sum(p[1] for p in points) / len(points)
    return lat, lon


def geometry_centroid(geometry: dict | None) -> tuple[float, float] | None:
    """Centroide aproximado (promedio de vértices) en (lat, lon); None si no hay geometría."""
    if not geometry:
        return None
    kind, coordinates = geometry.get("type"), geometry.get("coordinates")
    if not coordinates:
        return None
    if kind == "Point":
        return coordinates[1], coordinates[0]
    if kind == "Polygon":
        return _ring_centroid(coordinates[0])
    if kind == "MultiPolygon":
        centroids = [_ring_centroid(polygon[0]) for polygon in coordinates]
        return (
            sum(c[0] for c in centroids) / len(centroids),
            sum(c[1] for c in centroids) / len(centroids),
        )
    return None


def parse_feature(feature: dict, fallback: LocationRef) -> FetchedEvent:
    """Normaliza una alerta; sin geometría (alertas por zona) usa el punto consultado."""
    props = feature.get("properties") or {}
    centroid = geometry_centroid(feature.get("geometry"))
    latitude, longitude = centroid or (fallback.latitude, fallback.longitude)
    occurred = props.get("onset") or props.get("effective") or props.get("sent")
    expires = props.get("ends") or props.get("expires")
    headline = props.get("headline") or props.get("event") or "Alerta meteorológica"
    area = props.get("areaDesc")
    description = " ".join(
        part for part in (props.get("description"), props.get("instruction")) if part
    )
    event = ExternalEventInput(
        source=SOURCE,
        source_event_id=str(props.get("id") or feature["id"]),
        category="weather",
        severity=NWS_SEVERITY.get(props.get("severity", ""), "low"),
        title=f"{headline} ({area})" if area else headline,
        description=description or None,
        latitude=latitude,
        longitude=longitude,
        occurred_at=datetime.fromisoformat(occurred),
        expires_at=datetime.fromisoformat(expires) if expires else None,
    )
    return FetchedEvent(event=event, raw_payload=feature)


def fetch_alerts_for_location(client: httpx.Client, location: LocationRef) -> list[FetchedEvent]:
    if location.latitude is None or location.longitude is None:
        return []
    payload = get_json(
        client,
        ALERTS_URL,
        params={"point": f"{location.latitude:.4f},{location.longitude:.4f}"},
    )
    try:
        return [parse_feature(feature, location) for feature in payload["features"]]
    except (KeyError, TypeError, ValueError) as error:
        raise IngestionError(f"Alerta NWS con formato inesperado: {error}") from error


def fetch_alerts(client: httpx.Client, locations: Iterable[LocationRef]) -> list[FetchedEvent]:
    """Alertas activas para cada ubicación, sin duplicar alertas que cubren varios puntos."""
    seen: dict[str, FetchedEvent] = {}
    for location in locations:
        for item in fetch_alerts_for_location(client, location):
            seen.setdefault(item.event.source_event_id, item)
    return list(seen.values())
