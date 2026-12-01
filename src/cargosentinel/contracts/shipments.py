"""Vista de lectura de un embarque: ruta, carga y clientes, lista para el LLM o una tool."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

RiskClass = Literal["standard", "fragile", "perishable", "hazardous"]
ShipmentStatus = Literal["planned", "in_transit", "delayed", "delivered", "cancelled"]

ACTIVE_STATUSES: tuple[ShipmentStatus, ...] = ("planned", "in_transit", "delayed")


class LocationRef(BaseModel):
    code: str
    name: str
    latitude: float | None
    longitude: float | None


class CargoLine(BaseModel):
    sku: str
    product_name: str
    risk_class: RiskClass
    quantity: int
    value_usd: float
    customer: str
    order_reference: str | None = None


class ShipmentSummary(BaseModel):
    shipment_id: UUID
    reference: str
    status: ShipmentStatus
    mode: str
    carrier: str
    origin: LocationRef
    destination: LocationRef
    estimated_arrival_at: datetime | None
    cargo: list[CargoLine] = Field(default_factory=list)

    @property
    def total_value_usd(self) -> float:
        return round(sum(line.value_usd for line in self.cargo), 2)

    @property
    def customers(self) -> list[str]:
        return sorted({line.customer for line in self.cargo})
