"""Datos sintéticos de la demo: la operación ficticia y un evento climático.

La operación la genera `repositories/synthetic.py` (idempotente y reproducible por semilla).
Las fechas son relativas a `now` para que la demo siempre muestre embarques en tránsito.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from cargosentinel.contracts.events import ExternalEventInput
from cargosentinel.repositories.synthetic import (
    DEFAULT_SEED,
    DEFAULT_SHIPMENTS,
    generate_operations,
)


def demo_event(now: datetime) -> ExternalEventInput:
    return ExternalEventInput(
        source="synthetic-nws",
        source_event_id="DEMO-NWS-0001",
        category="weather",
        severity="high",
        title="Aviso de huracán para la costa alta de Texas",
        description=(
            "Se emite aviso de huracán categoría 2 con vientos sostenidos de 160 km/h y "
            "marejada ciclónica en Galveston Bay y el Houston Ship Channel. Se esperan "
            "cierres portuarios de 48 a 72 horas a partir de las próximas 24 horas."
        ),
        latitude=29.7604,
        longitude=-95.3698,
        occurred_at=now - timedelta(hours=2),
        expires_at=now + timedelta(hours=72),
    )


def seed_demo_data(
    session: Session,
    now: datetime | None = None,
    *,
    seed: int = DEFAULT_SEED,
    shipments: int = DEFAULT_SHIPMENTS,
) -> ExternalEventInput:
    """Siembra la operación sintética y devuelve el evento de la demo (aún sin persistir)."""
    now = now or datetime.now(UTC)
    generate_operations(session, seed=seed, shipments=shipments, now=now)
    return demo_event(now)
