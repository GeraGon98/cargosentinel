"""Consultas de solo lectura sobre embarques."""

from __future__ import annotations

from sqlalchemy import Select, select
from sqlalchemy.orm import Session, selectinload

from cargosentinel.contracts.shipments import (
    ACTIVE_STATUSES,
    CargoLine,
    LocationRef,
    ShipmentSummary,
)
from cargosentinel.repositories.models import (
    Location,
    Order,
    OrderItem,
    Route,
    Shipment,
    ShipmentAllocation,
)


def _with_details(query: Select[tuple[Shipment]]) -> Select[tuple[Shipment]]:
    return query.options(
        selectinload(Shipment.route).selectinload(Route.origin),
        selectinload(Shipment.route).selectinload(Route.destination),
        selectinload(Shipment.route).selectinload(Route.carrier),
        selectinload(Shipment.allocations)
        .selectinload(ShipmentAllocation.order_item)
        .selectinload(OrderItem.product),
        selectinload(Shipment.allocations)
        .selectinload(ShipmentAllocation.order_item)
        .selectinload(OrderItem.order)
        .selectinload(Order.customer),
    )


def _location(location: Location) -> LocationRef:
    return LocationRef(
        code=location.code,
        name=location.name,
        latitude=float(location.latitude) if location.latitude is not None else None,
        longitude=float(location.longitude) if location.longitude is not None else None,
    )


def to_summary(shipment: Shipment) -> ShipmentSummary:
    cargo = [
        CargoLine(
            sku=alloc.order_item.product.sku,
            product_name=alloc.order_item.product.name,
            risk_class=alloc.order_item.product.risk_class,
            quantity=alloc.quantity_shipped,
            value_usd=float(alloc.quantity_shipped * alloc.order_item.unit_price_usd),
            customer=alloc.order_item.order.customer.name,
            order_reference=alloc.order_item.order.reference,
        )
        for alloc in sorted(shipment.allocations, key=lambda a: a.order_item.product.sku)
    ]
    return ShipmentSummary(
        shipment_id=shipment.id,
        reference=shipment.reference,
        status=shipment.status,
        mode=shipment.route.mode,
        carrier=shipment.route.carrier.name,
        origin=_location(shipment.route.origin),
        destination=_location(shipment.route.destination),
        estimated_arrival_at=shipment.estimated_arrival_at,
        cargo=cargo,
    )


def list_active_shipments(session: Session) -> list[ShipmentSummary]:
    query = _with_details(
        select(Shipment).where(Shipment.status.in_(ACTIVE_STATUSES)).order_by(Shipment.reference)
    )
    return [to_summary(shipment) for shipment in session.scalars(query)]


def list_active_destinations(
    session: Session, country_code: str | None = None
) -> list[LocationRef]:
    """Destinos de embarques activos; son los puntos que vale la pena vigilar."""
    query = (
        select(Location)
        .join(Route, Route.destination_location_id == Location.id)
        .join(Shipment, Shipment.route_id == Route.id)
        .where(Shipment.status.in_(ACTIVE_STATUSES))
        .distinct()
        .order_by(Location.code)
    )
    if country_code is not None:
        query = query.where(Location.country_code == country_code)
    return [_location(location) for location in session.scalars(query)]


def get_shipment_by_reference(session: Session, reference: str) -> ShipmentSummary | None:
    query = _with_details(select(Shipment).where(Shipment.reference == reference))
    shipment = session.scalars(query).one_or_none()
    return to_summary(shipment) if shipment is not None else None
