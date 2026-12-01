"""Vistas de lectura para indagar la operación: orden, cliente, producto y riesgo.

Cada vista incluye referencias (`ORD-`, `SHP-`, `CUS-`, `SKU-`) para que el modelo pueda
seguir indagando con otra herramienta en lugar de recibir todo de golpe.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from cargosentinel.contracts.events import EventCategory, Severity
from cargosentinel.contracts.shipments import RiskClass, ShipmentStatus


class CustomerRef(BaseModel):
    code: str
    name: str
    service_tier: str


class AlertBrief(BaseModel):
    source: str
    category: EventCategory
    severity: Severity
    title: str
    expires_at: datetime | None = None


class ShipmentBrief(BaseModel):
    reference: str
    status: ShipmentStatus
    carrier: str
    origin: str
    destination: str
    destination_name: str
    departed_at: datetime | None = None
    estimated_arrival_at: datetime | None = None
    actual_arrival_at: datetime | None = None
    max_alert_severity: Severity | None = None
    active_alerts: int = 0


class TimelineEntry(BaseModel):
    at: datetime
    kind: str
    detail: str


class ShipmentQuantity(BaseModel):
    shipment_reference: str
    quantity: int


class OrderLine(BaseModel):
    sku: str
    product_name: str
    risk_class: RiskClass
    quantity_ordered: int
    quantity_allocated: int
    quantity_pending: int
    unit_price_usd: float
    line_value_usd: float
    shipments: list[ShipmentQuantity] = Field(default_factory=list)


class OrderDetail(BaseModel):
    reference: str
    status: str
    customer: CustomerRef
    created_at: datetime
    promised_delivery_at: datetime | None
    total_value_usd: float
    allocated_pct: float
    lines: list[OrderLine]
    shipments: list[ShipmentBrief]
    late_shipments: list[str] = Field(
        default_factory=list,
        description="Embarques cuya llegada estimada supera la fecha prometida al cliente.",
    )
    alerts: dict[str, list[AlertBrief]] = Field(default_factory=dict)
    timeline: list[TimelineEntry] = Field(default_factory=list)


class OrderBrief(BaseModel):
    reference: str
    status: str
    promised_delivery_at: datetime | None
    total_value_usd: float
    shipment_references: list[str]
    at_risk: bool
    late: bool = Field(
        default=False, description="Algún embarque llega o llegó después de la fecha prometida."
    )


class OrderSummary(OrderBrief):
    customer: str


class CustomerDetail(BaseModel):
    customer: CustomerRef
    orders_by_status: dict[str, int]
    open_orders: list[OrderBrief]
    recent_closed_orders: list[OrderBrief]
    open_value_usd: float
    active_shipments: list[ShipmentBrief]
    shipments_with_alerts: list[str]


class ProductOrderLine(BaseModel):
    order_reference: str
    order_status: str
    customer: str
    quantity_ordered: int
    quantity_allocated: int
    promised_delivery_at: datetime | None


class ProductShipment(BaseModel):
    shipment: ShipmentBrief
    quantity: int


class ProductDetail(BaseModel):
    sku: str
    name: str
    category: str
    risk_class: RiskClass
    unit_weight_kg: float
    unit_value_usd: float
    active: bool
    units_pending_allocation: int = Field(
        description="Unidades en órdenes abiertas que aún no tienen embarque asignado."
    )
    units_in_active_shipments: int
    units_exposed_to_alerts: int
    customers: list[str]
    orders: list[ProductOrderLine]
    active_shipments: list[ProductShipment]


class ShipmentOverview(BaseModel):
    shipment: ShipmentBrief
    customers: list[str]
    order_references: list[str]
    cargo_value_usd: float
    risk_classes: list[RiskClass]
    alerts: list[AlertBrief]


class Candidate(BaseModel):
    code: str
    name: str


class CustomerSummary(BaseModel):
    code: str
    name: str
    service_tier: str
    open_orders: int
    open_value_usd: float
    at_risk_orders: int
    active_shipments: int
    shipments_with_alerts: int


class ProductSummary(BaseModel):
    sku: str
    name: str
    category: str
    risk_class: RiskClass
    units_pending_allocation: int
    units_in_active_shipments: int
    units_exposed_to_alerts: int
    open_orders: int


class OperationsOverview(BaseModel):
    generated_at: datetime
    customers: int
    products: int
    orders_by_status: dict[str, int]
    open_orders: int
    open_value_usd: float
    at_risk_open_count: int = Field(description="Órdenes abiertas con alerta o retraso.")
    at_risk_open_orders: list[str] = Field(description="Hasta 10 referencias.")
    late_open_count: int
    late_open_orders: list[str] = Field(description="Hasta 10 referencias.")
    shipments_by_status: dict[str, int]
    active_shipments_with_alerts_count: int
    active_shipments_with_alerts: list[str] = Field(description="Hasta 10 referencias.")
    active_alerts_by_severity: dict[str, int] = Field(
        description="Eventos externos vigentes distintos que afectan embarques activos."
    )
