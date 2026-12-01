"""Registro de fuentes: consulta cada adaptador y aísla los fallos de cada una."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

import httpx

from cargosentinel.contracts.shipments import LocationRef
from cargosentinel.ingestion import nws, usgs
from cargosentinel.ingestion.base import FetchedEvent, IngestionError

SourceName = Literal["nws", "usgs"]
ALL_SOURCES: tuple[SourceName, ...] = ("nws", "usgs")


@dataclass
class FetchReport:
    items: list[FetchedEvent] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)


def fetch_sources(
    client: httpx.Client,
    sources: Iterable[SourceName],
    *,
    us_locations: Iterable[LocationRef],
    min_magnitude: float = usgs.DEFAULT_MIN_MAGNITUDE,
    now: datetime | None = None,
) -> FetchReport:
    """Una fuente caída queda en `errors` y no impide ingerir las demás."""
    report = FetchReport()
    for source in sources:
        try:
            if source == "nws":
                report.items.extend(nws.fetch_alerts(client, us_locations))
            elif source == "usgs":
                report.items.extend(
                    usgs.fetch_earthquakes(client, min_magnitude=min_magnitude, now=now)
                )
        except IngestionError as error:
            report.errors[source] = str(error)
    return report
