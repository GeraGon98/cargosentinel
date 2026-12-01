"""Piezas comunes a todos los adaptadores de fuentes externas."""

from __future__ import annotations

from typing import NamedTuple

import httpx

from cargosentinel.contracts.events import ExternalEventInput

USER_AGENT = "cargosentinel/0.1 (https://github.com/cargosentinel; demo@cargosentinel.dev)"
DEFAULT_TIMEOUT_S = 20.0


class FetchedEvent(NamedTuple):
    event: ExternalEventInput
    raw_payload: dict


class IngestionError(RuntimeError):
    """La fuente no respondió o devolvió un formato inesperado."""


def build_http_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT, "Accept": "application/geo+json"},
        timeout=DEFAULT_TIMEOUT_S,
        transport=transport,
    )


def get_json(client: httpx.Client, url: str, params: dict | None = None) -> dict:
    try:
        response = client.get(url, params=params)
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPError as error:
        raise IngestionError(f"Falló la consulta a {url}: {error}") from error
    except ValueError as error:
        raise IngestionError(f"{url} no devolvió JSON válido") from error
    if not isinstance(payload, dict) or not isinstance(payload.get("features"), list):
        raise IngestionError(f"{url} no devolvió un FeatureCollection GeoJSON")
    return payload
