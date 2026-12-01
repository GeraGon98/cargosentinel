"""Adaptador USGS: sismos recientes del catálogo FDSN (GeoJSON, público y sin llave).

Documentación: https://earthquake.usgs.gov/fdsnws/event/1/
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx

from cargosentinel.contracts.events import SEVERITY_ORDER, ExternalEventInput, Severity
from cargosentinel.ingestion.base import FetchedEvent, IngestionError, get_json

SOURCE = "usgs"
QUERY_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
DEFAULT_MIN_MAGNITUDE = 4.5
DEFAULT_LOOKBACK = timedelta(days=1)
# USGS no publica una vigencia; 72 h cubre réplicas e inspecciones portuarias típicas.
RELEVANCE_WINDOW = timedelta(hours=72)

PAGER_SEVERITY: dict[str, Severity] = {
    "green": "low",
    "yellow": "medium",
    "orange": "high",
    "red": "critical",
}


def magnitude_severity(magnitude: float) -> Severity:
    if magnitude >= 7.0:
        return "critical"
    if magnitude >= 6.0:
        return "high"
    if magnitude >= 5.0:
        return "medium"
    return "low"


def _severity(magnitude: float, pager_alert: str | None) -> Severity:
    by_magnitude = magnitude_severity(magnitude)
    by_pager = PAGER_SEVERITY.get(pager_alert or "")
    if by_pager is None:
        return by_magnitude
    return max(by_magnitude, by_pager, key=SEVERITY_ORDER.index)


def parse_feature(feature: dict) -> FetchedEvent | None:
    """Normaliza un feature; devuelve None si le faltan magnitud o coordenadas."""
    props = feature.get("properties") or {}
    coordinates = (feature.get("geometry") or {}).get("coordinates") or []
    magnitude = props.get("mag")
    if magnitude is None or len(coordinates) < 2 or props.get("time") is None:
        return None
    longitude, latitude = coordinates[0], coordinates[1]
    place = props.get("place") or "ubicación no informada"
    depth = f", profundidad {coordinates[2]:.0f} km" if len(coordinates) > 2 else ""
    description = f"Sismo de magnitud {magnitude} en {place}{depth}. {props.get('url') or ''}"
    occurred_at = datetime.fromtimestamp(props["time"] / 1000, tz=UTC)
    event = ExternalEventInput(
        source=SOURCE,
        source_event_id=str(feature["id"]),
        category="earthquake",
        severity=_severity(float(magnitude), props.get("alert")),
        title=props.get("title") or f"Sismo M{magnitude} - {place}",
        description=description.strip(),
        latitude=latitude,
        longitude=longitude,
        occurred_at=occurred_at,
        expires_at=occurred_at + RELEVANCE_WINDOW,
    )
    return FetchedEvent(event=event, raw_payload=feature)


def fetch_earthquakes(
    client: httpx.Client,
    *,
    min_magnitude: float = DEFAULT_MIN_MAGNITUDE,
    since: datetime | None = None,
    now: datetime | None = None,
) -> list[FetchedEvent]:
    since = since or (now or datetime.now(UTC)) - DEFAULT_LOOKBACK
    payload = get_json(
        client,
        QUERY_URL,
        params={
            "format": "geojson",
            "minmagnitude": min_magnitude,
            "starttime": since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S"),
            "orderby": "time",
        },
    )
    events = []
    for feature in payload["features"]:
        try:
            parsed = parse_feature(feature)
        except (KeyError, TypeError, ValueError) as error:
            raise IngestionError(f"Feature USGS con formato inesperado: {error}") from error
        if parsed is not None:
            events.append(parsed)
    return events
