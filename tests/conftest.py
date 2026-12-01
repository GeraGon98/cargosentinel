from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from cargosentinel.contracts.events import ExternalEventInput
from cargosentinel.contracts.shipments import CargoLine, LocationRef, ShipmentSummary
from cargosentinel.core.llm_client import LLMClient, LLMResponse
from cargosentinel.core.logger import CallLogger

NOW = datetime(2026, 10, 12, 18, 0, tzinfo=UTC)
HOUSTON = (29.7355, -95.2690)
LONG_BEACH = (33.7542, -118.2165)


class FakeProvider:
    """Proveedor guionado: cada llamada consume la siguiente respuesta (o excepción).

    Una respuesta puede ser texto, una excepción o una lista de `ToolCall`.
    """

    name = "fake"
    model = "fake-1"

    def __init__(
        self,
        replies: list,
        *,
        supports_json_schema: bool = True,
        supports_json_object: bool = False,
    ) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[list[dict], dict]] = []
        self.supports_json_schema = supports_json_schema
        self.supports_json_object = supports_json_object

    def generate(self, messages: list[dict], **params) -> LLMResponse:
        self.calls.append(([dict(m) for m in messages], params))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        tool_calls = reply if isinstance(reply, list) else []
        return LLMResponse(
            text="" if tool_calls else reply,
            provider=self.name,
            model=self.model,
            tokens_in=10,
            tokens_out=5,
            latency_ms=1.0,
            tool_calls=tool_calls,
        )


@pytest.fixture
def make_client(tmp_path):
    def build(replies: list, **provider_kwargs) -> tuple[LLMClient, FakeProvider]:
        provider = FakeProvider(replies, **provider_kwargs)
        logger = CallLogger(tmp_path / "llm_calls.jsonl")
        return LLMClient(provider, logger, max_retries=2, sleep=lambda _: None), provider

    return build


def make_shipment(
    reference: str = "SHP-0001",
    destination: tuple[float, float] | None = HOUSTON,
    status: str = "in_transit",
) -> ShipmentSummary:
    lat, lon = destination if destination else (None, None)
    return ShipmentSummary(
        shipment_id=uuid.uuid4(),
        reference=reference,
        status=status,
        mode="sea",
        carrier="Oceanic Lines",
        origin=LocationRef(
            code="CNSHA", name="Port of Shanghai", latitude=31.366, longitude=121.614
        ),
        destination=LocationRef(code="USHOU", name="Port of Houston", latitude=lat, longitude=lon),
        estimated_arrival_at=NOW + timedelta(days=2),
        cargo=[
            CargoLine(
                sku="SKU-VAC-01",
                product_name="Vacunas refrigeradas (caja)",
                risk_class="perishable",
                quantity=40,
                value_usd=48000.0,
                customer="Clínica Delta",
            )
        ],
    )


def make_event(lat: float = 29.7604, lon: float = -95.3698) -> ExternalEventInput:
    return ExternalEventInput(
        source="synthetic-nws",
        source_event_id="TEST-0001",
        category="weather",
        severity="high",
        title="Aviso de huracán",
        description="Cierre portuario esperado de 48 a 72 horas.",
        latitude=lat,
        longitude=lon,
        occurred_at=NOW - timedelta(hours=2),
    )
