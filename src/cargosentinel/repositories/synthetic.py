"""Generador reproducible de la operación sintética: catálogo, órdenes, embarques e incidentes.

Es idempotente: cada fila se identifica por su llave natural (código, SKU, referencia) y en
cada corrida se actualizan sus valores. `SHP-0001` a `SHP-0003` son anclas fijas que usan
los tests del join; el resto de los embarques y los incidentes salen de `random.Random(seed)`,
así que la misma semilla y el mismo `now` producen exactamente las mismas filas.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from decimal import Decimal
from typing import TypeVar

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from cargosentinel.contracts.shipments import ACTIVE_STATUSES
from cargosentinel.repositories.models import (
    Base,
    Carrier,
    Customer,
    Incident,
    Location,
    Order,
    OrderItem,
    Product,
    Route,
    Shipment,
    ShipmentAllocation,
)

M = TypeVar("M", bound=Base)

DEFAULT_SEED = 42
DEFAULT_SHIPMENTS = 31
ANCHOR_SHIPMENTS = 3
SECONDARY_STATUSES = ("in_transit", "planned", "delayed", "delivered")
SECONDARY_STATUS_WEIGHTS = (4, 3, 2, 2)
INCIDENT_TYPES = ("delay", "damage", "customs", "weather")
INCIDENT_SEVERITIES = ("low", "medium", "high", "critical")
INCIDENT_SEVERITY_WEIGHTS = (4, 3, 2, 1)


def _upsert(session: Session, model: type[M], lookup: dict, **values) -> M:
    row = session.scalars(select(model).filter_by(**lookup)).one_or_none()
    if row is None:
        row = model(**lookup)
        session.add(row)
    for key, value in values.items():
        setattr(row, key, value)
    session.flush()
    return row


def generate_operations(
    session: Session,
    *,
    seed: int = DEFAULT_SEED,
    shipments: int = DEFAULT_SHIPMENTS,
    now: datetime,
) -> list[Shipment]:
    """Siembra la operación y devuelve sus embarques ordenados por referencia."""
    if shipments < ANCHOR_SHIPMENTS:
        raise ValueError(f"shipments debe ser al menos {ANCHOR_SHIPMENTS} (los embarques ancla).")
    rng = random.Random(seed)

    def location(code: str, name: str, country: str, lat: str, lon: str) -> Location:
        return _upsert(
            session,
            Location,
            {"code": code},
            name=name,
            type="port",
            country_code=country,
            latitude=Decimal(lat),
            longitude=Decimal(lon),
        )

    shanghai = location("CNSHA", "Port of Shanghai", "CN", "31.366000", "121.614000")
    houston = location("USHOU", "Port of Houston", "US", "29.735500", "-95.269000")
    long_beach = location("USLGB", "Port of Long Beach", "US", "33.754200", "-118.216500")
    rotterdam = location("NLRTM", "Port of Rotterdam", "NL", "51.885000", "4.286000")
    singapore = location("SGSIN", "Port of Singapore", "SG", "1.264000", "103.840000")
    santos = location("BRSSZ", "Port of Santos", "BR", "-23.960000", "-46.333000")
    hamburg = location("DEHAM", "Port of Hamburg", "DE", "53.540000", "9.970000")
    dubai = location("AEDXB", "Port of Jebel Ali", "AE", "25.011000", "55.061000")

    oceanic = _upsert(session, Carrier, {"code": "OCN"}, name="Oceanic Lines")
    pacific = _upsert(session, Carrier, {"code": "PCF"}, name="Pacific Freight")
    atlantic = _upsert(session, Carrier, {"code": "ATL"}, name="Atlantic Cargo")

    def route(origin: Location, destination: Location, carrier: Carrier, hours: int) -> Route:
        return _upsert(
            session,
            Route,
            {
                "origin_location_id": origin.id,
                "destination_location_id": destination.id,
                "carrier_id": carrier.id,
            },
            mode="sea",
            expected_transit_hours=hours,
            active=True,
        )

    to_houston = route(shanghai, houston, oceanic, 816)
    to_long_beach = route(shanghai, long_beach, pacific, 384)
    secondary_routes = [
        to_long_beach,
        route(shanghai, rotterdam, atlantic, 768),
        route(shanghai, singapore, oceanic, 168),
        route(shanghai, santos, pacific, 936),
        route(shanghai, hamburg, atlantic, 840),
        route(singapore, dubai, oceanic, 240),
    ]

    def customer(code: str, name: str, tier: str) -> Customer:
        return _upsert(session, Customer, {"code": code}, name=name, service_tier=tier)

    retail = customer("CUS-001", "Norte Retail", "priority")
    clinic = customer("CUS-002", "Clínica Delta", "critical")
    customer_catalog = [
        retail,
        clinic,
        customer("CUS-003", "Mercado Horizonte", "standard"),
        customer("CUS-004", "TecnoSur Distribución", "priority"),
        customer("CUS-005", "Alimentos del Pacífico", "priority"),
        customer("CUS-006", "Hospital Central", "critical"),
    ]

    def product(sku: str, name: str, category: str, kg: str, usd: str, risk: str) -> Product:
        return _upsert(
            session,
            Product,
            {"sku": sku},
            name=name,
            category=category,
            unit_weight_kg=Decimal(kg),
            unit_value_usd=Decimal(usd),
            risk_class=risk,
            active=True,
        )

    tv = product("SKU-TV-55", "Televisor 55 pulgadas", "electronics", "18", "420", "fragile")
    vaccines = product(
        "SKU-VAC-01", "Vacunas refrigeradas (caja)", "pharma", "5", "1200", "perishable"
    )
    tools = product("SKU-TOOL-10", "Kit de herramientas", "hardware", "7", "85", "standard")
    product_catalog = [
        tv,
        vaccines,
        tools,
        product(
            "SKU-LAP-14", "Laptop empresarial 14 pulgadas", "electronics", "1.4", "980", "fragile"
        ),
        product("SKU-CAF-01", "Café de especialidad (saco)", "food", "60", "210", "perishable"),
        product("SKU-REF-02", "Refrigerador comercial", "appliances", "95", "1600", "fragile"),
        product("SKU-SOL-03", "Panel solar 450W", "energy", "24", "310", "fragile"),
        product("SKU-API-05", "API industrial", "chemicals", "18", "670", "hazardous"),
        product("SKU-MED-06", "Monitor de signos vitales", "medical", "8", "2400", "fragile"),
        product("SKU-TEX-07", "Rollo de tela técnica", "textiles", "25", "130", "standard"),
    ]

    # Antes de la salida más temprana (entregados hace ~7 días con 39 días de tránsito).
    orders_created_at = now - timedelta(days=60)

    def order(reference: str, owner: Customer, status: str, promised: datetime) -> Order:
        return _upsert(
            session,
            Order,
            {"reference": reference},
            customer_id=owner.id,
            status=status,
            promised_delivery_at=promised,
            created_at=orders_created_at,
        )

    def item(parent: Order, prod: Product, quantity: int) -> OrderItem:
        return _upsert(
            session,
            OrderItem,
            {"order_id": parent.id, "product_id": prod.id},
            quantity_ordered=quantity,
            unit_price_usd=prod.unit_value_usd,
        )

    def shipment(reference: str, rte: Route, status: str, eta: datetime, **extra) -> Shipment:
        return _upsert(
            session,
            Shipment,
            {"reference": reference},
            route_id=rte.id,
            status=status,
            departed_at=eta - timedelta(hours=rte.expected_transit_hours),
            estimated_arrival_at=eta,
            actual_arrival_at=extra.get("actual_arrival_at"),
        )

    def allocate(ship: Shipment, order_item: OrderItem, quantity: int) -> None:
        _upsert(
            session,
            ShipmentAllocation,
            {"shipment_id": ship.id, "order_item_id": order_item.id},
            quantity_shipped=quantity,
        )

    retail_order = order("ORD-1001", retail, "allocated", now + timedelta(days=5))
    clinic_order = order("ORD-1002", clinic, "allocated", now + timedelta(days=3))
    tv_item = item(retail_order, tv, 120)
    tools_item = item(retail_order, tools, 300)
    vaccines_item = item(clinic_order, vaccines, 40)

    houston_active = shipment("SHP-0001", to_houston, "in_transit", now + timedelta(days=2))
    long_beach_active = shipment("SHP-0002", to_long_beach, "in_transit", now + timedelta(days=4))
    delivered_at = now - timedelta(days=6)
    houston_delivered = shipment(
        "SHP-0003", to_houston, "delivered", delivered_at, actual_arrival_at=delivered_at
    )
    allocate(houston_active, tv_item, 120)
    allocate(houston_active, vaccines_item, 40)
    allocate(long_beach_active, tools_item, 200)
    allocate(houston_delivered, tools_item, 100)
    generated = [houston_active, long_beach_active, houston_delivered]

    # El evento de la demo solo afecta a SHP-0001: ninguna ruta secundaria llega a Houston.
    for number in range(ANCHOR_SHIPMENTS + 1, shipments + 1):
        status = rng.choices(SECONDARY_STATUSES, weights=SECONDARY_STATUS_WEIGHTS)[0]
        delivered = status == "delivered"
        eta = now + timedelta(days=rng.randint(1, 9), hours=rng.randint(0, 23))
        if delivered:
            eta = now - timedelta(days=rng.randint(1, 7), hours=rng.randint(0, 23))
        parent = order(
            f"ORD-{1000 + number:04d}",
            rng.choice(customer_catalog),
            "completed" if delivered else "allocated",
            eta + timedelta(days=rng.choice((-1, 1, 2))),
        )
        order_item = item(parent, rng.choice(product_catalog), rng.randint(2, 9) * 5)
        ship = shipment(
            f"SHP-{number:04d}",
            rng.choice(secondary_routes),
            status,
            eta,
            actual_arrival_at=eta if delivered else None,
        )
        allocate(ship, order_item, order_item.quantity_ordered)
        generated.append(ship)

    references = _generate_incidents(session, rng, generated)
    session.execute(delete(Incident).where(Incident.reference.not_in(references)))
    session.flush()
    return generated


def _generate_incidents(
    session: Session, rng: random.Random, shipments: list[Shipment]
) -> list[str]:
    references = []
    for ship in shipments:
        active = ship.status in ACTIVE_STATUSES
        if rng.random() > (0.4 if active else 0.15):
            continue
        reference = f"INC-{len(references) + 1:04d}"
        kind = rng.choice(INCIDENT_TYPES)
        severity = rng.choices(INCIDENT_SEVERITIES, weights=INCIDENT_SEVERITY_WEIGHTS)[0]
        opened_at = ship.departed_at + timedelta(hours=rng.randint(6, 96))
        is_open = active and rng.random() < 0.8
        _upsert(
            session,
            Incident,
            {"reference": reference},
            shipment_id=ship.id,
            type=kind,
            severity=severity,
            status="open" if is_open else "closed",
            opened_at=opened_at,
            closed_at=None if is_open else opened_at + timedelta(hours=rng.randint(2, 48)),
            description=f"Incidente sintético de tipo {kind} en {ship.reference}.",
        )
        references.append(reference)
    return references
