"""Consultas de solo lectura para indagar órdenes, clientes, productos y embarques en riesgo.

El volumen de la operación sintética es pequeño: se cargan las relaciones con
`selectinload` y se agregan en Python, lo que mantiene las reglas legibles y testeables.
"""

from __future__ import annotations

import unicodedata
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session, selectinload

from cargosentinel.contracts.events import SEVERITY_ORDER, EventCategory, LinkedExternalEvent
from cargosentinel.contracts.operations import (
    AlertBrief,
    Candidate,
    CustomerDetail,
    CustomerRef,
    CustomerSummary,
    OperationsOverview,
    OrderBrief,
    OrderDetail,
    OrderLine,
    OrderSummary,
    ProductDetail,
    ProductOrderLine,
    ProductShipment,
    ProductSummary,
    ShipmentBrief,
    ShipmentOverview,
    ShipmentQuantity,
    TimelineEntry,
)
from cargosentinel.contracts.shipments import ACTIVE_STATUSES
from cargosentinel.repositories.events import active_events_by_shipment
from cargosentinel.repositories.models import (
    Carrier,
    Customer,
    Location,
    Order,
    OrderItem,
    Product,
    Route,
    Shipment,
    ShipmentAllocation,
)

CLOSED_ORDER_STATUSES = ("completed", "cancelled")
MAX_CANDIDATES = 5
MAX_ALERTS_PER_OVERVIEW = 3
MAX_OVERVIEW_REFERENCES = 10
_ACCENTED = "áàäâãéèëêíìïîóòöôõúùüûñç"
_PLAIN = "aaaaaeeeeiiiiooooouuuunc"


@dataclass(frozen=True)
class Ambiguous:
    """La búsqueda coincide con varios registros; el modelo debe pedir precisión."""

    candidates: list[Candidate]


@dataclass(frozen=True)
class _OrderState:
    order: Order
    brief: OrderBrief
    shipments: list[Shipment]


def _shipment_options(query: Select) -> Select:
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


def _alert(event: LinkedExternalEvent) -> AlertBrief:
    return AlertBrief(
        source=event.source,
        category=event.category,
        severity=event.severity,
        title=event.title,
        expires_at=event.expires_at,
    )


def _brief(shipment: Shipment, events: list[LinkedExternalEvent]) -> ShipmentBrief:
    route = shipment.route
    return ShipmentBrief(
        reference=shipment.reference,
        status=shipment.status,
        carrier=route.carrier.name,
        origin=route.origin.code,
        destination=route.destination.code,
        destination_name=route.destination.name,
        departed_at=shipment.departed_at,
        estimated_arrival_at=shipment.estimated_arrival_at,
        actual_arrival_at=shipment.actual_arrival_at,
        max_alert_severity=max(
            (e.severity for e in events), key=SEVERITY_ORDER.index, default=None
        ),
        active_alerts=len(events),
    )


def _customer_ref(customer: Customer) -> CustomerRef:
    return CustomerRef(code=customer.code, name=customer.name, service_tier=customer.service_tier)


def _arrival(shipment: Shipment) -> datetime | None:
    return shipment.actual_arrival_at or shipment.estimated_arrival_at


def _is_late(shipment: Shipment, promised: datetime | None) -> bool:
    arrival = _arrival(shipment)
    return promised is not None and arrival is not None and arrival > promised


def _overview(shipment: Shipment, events: list[LinkedExternalEvent]) -> ShipmentOverview:
    items = [alloc.order_item for alloc in shipment.allocations]
    return ShipmentOverview(
        shipment=_brief(shipment, events),
        customers=sorted({item.order.customer.name for item in items}),
        order_references=sorted({item.order.reference for item in items}),
        cargo_value_usd=round(
            sum(
                float(alloc.quantity_shipped * alloc.order_item.unit_price_usd)
                for alloc in shipment.allocations
            ),
            2,
        ),
        risk_classes=sorted({item.product.risk_class for item in items}),
        alerts=[_alert(e) for e in events[:MAX_ALERTS_PER_OVERVIEW]],
    )


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.strip().lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _contains(column, text: str):
    """Coincidencia parcial sin distinguir mayúsculas ni acentos ("clinica" ~ "Clínica")."""
    return func.translate(func.lower(column), _ACCENTED, _PLAIN).like(f"%{_fold(text)}%")


def _resolve(
    session: Session, model, code_column, name_column, query: str
) -> object | Ambiguous | None:
    """Busca por código exacto y, si no hay, por nombre parcial sin distinguir mayúsculas."""
    text = query.strip()
    exact = session.scalars(
        select(model).where(func.upper(code_column) == text.upper())
    ).one_or_none()
    if exact is not None:
        return exact
    matches = session.scalars(
        select(model)
        .where(or_(_contains(name_column, text), code_column.ilike(f"%{text}%")))
        .order_by(code_column)
        .limit(MAX_CANDIDATES + 1)
    ).all()
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    return Ambiguous([Candidate(code=getattr(m, code_column.key), name=m.name) for m in matches])


def _allocations_for(session: Session, *conditions) -> list[ShipmentAllocation]:
    query = (
        select(ShipmentAllocation)
        .join(OrderItem, ShipmentAllocation.order_item_id == OrderItem.id)
        .join(Order, OrderItem.order_id == Order.id)
        .where(*conditions)
        .options(
            selectinload(ShipmentAllocation.shipment)
            .selectinload(Shipment.route)
            .selectinload(Route.origin),
            selectinload(ShipmentAllocation.shipment)
            .selectinload(Shipment.route)
            .selectinload(Route.destination),
            selectinload(ShipmentAllocation.shipment)
            .selectinload(Shipment.route)
            .selectinload(Route.carrier),
            selectinload(ShipmentAllocation.order_item).selectinload(OrderItem.order),
        )
    )
    return list(session.scalars(query))


def _events_for(
    session: Session, shipments: Iterable[Shipment], now: datetime
) -> dict[uuid.UUID, list[LinkedExternalEvent]]:
    return active_events_by_shipment(session, {s.id for s in shipments}, now)


def _customer_matches(text: str):
    return or_(Customer.code.ilike(text), _contains(Customer.name, text))


def _order_states(
    session: Session, orders: list[Order], now: datetime
) -> tuple[list[_OrderState], dict[uuid.UUID, list[LinkedExternalEvent]]]:
    """Valor, embarques, retraso y riesgo de cada orden con un número fijo de consultas."""
    ids = [order.id for order in orders]
    if not ids:
        return [], {}
    value_by_order: dict[uuid.UUID, float] = defaultdict(float)
    for item in session.scalars(select(OrderItem).where(OrderItem.order_id.in_(ids))):
        value_by_order[item.order_id] += float(item.quantity_ordered * item.unit_price_usd)

    shipments_by_order: dict[uuid.UUID, dict[uuid.UUID, Shipment]] = defaultdict(dict)
    for alloc in _allocations_for(session, Order.id.in_(ids)):
        shipments_by_order[alloc.order_item.order_id][alloc.shipment.id] = alloc.shipment
    active = [
        s
        for group in shipments_by_order.values()
        for s in group.values()
        if s.status in ACTIVE_STATUSES
    ]
    events = _events_for(session, active, now)

    states = []
    for order in orders:
        shipments = sorted(shipments_by_order[order.id].values(), key=lambda s: s.reference)
        promised = order.promised_delivery_at
        brief = OrderBrief(
            reference=order.reference,
            status=order.status,
            promised_delivery_at=promised,
            total_value_usd=round(value_by_order[order.id], 2),
            shipment_references=[s.reference for s in shipments],
            at_risk=any(
                events.get(s.id) or _is_late(s, promised)
                for s in shipments
                if s.status in ACTIVE_STATUSES
            ),
            late=any(s.status != "cancelled" and _is_late(s, promised) for s in shipments),
        )
        states.append(_OrderState(order=order, brief=brief, shipments=shipments))
    return states, events


def get_order_detail(
    session: Session, reference: str, now: datetime | None = None
) -> OrderDetail | None:
    now = now or datetime.now(UTC)
    order = session.scalars(
        select(Order)
        .where(func.upper(Order.reference) == reference.strip().upper())
        .options(selectinload(Order.customer))
    ).one_or_none()
    if order is None:
        return None

    items = session.scalars(
        select(OrderItem)
        .where(OrderItem.order_id == order.id)
        .options(selectinload(OrderItem.product))
        .order_by(OrderItem.created_at)
    ).all()
    allocations = _allocations_for(session, Order.id == order.id)
    by_item: dict[uuid.UUID, list[ShipmentAllocation]] = defaultdict(list)
    for alloc in allocations:
        by_item[alloc.order_item_id].append(alloc)
    shipments = {alloc.shipment.id: alloc.shipment for alloc in allocations}
    events = _events_for(session, shipments.values(), now)

    lines = []
    for item in sorted(items, key=lambda i: i.product.sku):
        allocated = sum(a.quantity_shipped for a in by_item[item.id])
        lines.append(
            OrderLine(
                sku=item.product.sku,
                product_name=item.product.name,
                risk_class=item.product.risk_class,
                quantity_ordered=item.quantity_ordered,
                quantity_allocated=allocated,
                quantity_pending=max(item.quantity_ordered - allocated, 0),
                unit_price_usd=float(item.unit_price_usd),
                line_value_usd=round(float(item.quantity_ordered * item.unit_price_usd), 2),
                shipments=[
                    ShipmentQuantity(
                        shipment_reference=a.shipment.reference, quantity=a.quantity_shipped
                    )
                    for a in sorted(by_item[item.id], key=lambda a: a.shipment.reference)
                ],
            )
        )
    ordered_units = sum(line.quantity_ordered for line in lines)
    allocated_units = sum(min(line.quantity_allocated, line.quantity_ordered) for line in lines)
    sorted_shipments = sorted(shipments.values(), key=lambda s: s.reference)

    return OrderDetail(
        reference=order.reference,
        status=order.status,
        customer=_customer_ref(order.customer),
        created_at=order.created_at,
        promised_delivery_at=order.promised_delivery_at,
        total_value_usd=round(sum(line.line_value_usd for line in lines), 2),
        allocated_pct=round(100 * allocated_units / ordered_units, 1) if ordered_units else 0.0,
        lines=lines,
        shipments=[_brief(s, events.get(s.id, [])) for s in sorted_shipments],
        late_shipments=[
            s.reference
            for s in sorted_shipments
            if s.status != "cancelled" and _is_late(s, order.promised_delivery_at)
        ],
        alerts={
            s.reference: [_alert(e) for e in events[s.id]]
            for s in sorted_shipments
            if events.get(s.id)
        },
        timeline=_order_timeline(order, sorted_shipments, now),
    )


def _order_timeline(order: Order, shipments: list[Shipment], now: datetime) -> list[TimelineEntry]:
    entries = [TimelineEntry(at=order.created_at, kind="order_created", detail=order.reference)]
    for shipment in shipments:
        destination = shipment.route.destination.code
        if shipment.departed_at:
            kind = (
                "shipment_departed" if shipment.departed_at <= now else "shipment_departure_planned"
            )
            entries.append(
                TimelineEntry(
                    at=shipment.departed_at,
                    kind=kind,
                    detail=f"{shipment.reference} desde {shipment.route.origin.code}",
                )
            )
        if shipment.actual_arrival_at:
            entries.append(
                TimelineEntry(
                    at=shipment.actual_arrival_at,
                    kind="shipment_arrived",
                    detail=f"{shipment.reference} en {destination}",
                )
            )
        elif shipment.estimated_arrival_at:
            entries.append(
                TimelineEntry(
                    at=shipment.estimated_arrival_at,
                    kind="shipment_eta",
                    detail=f"{shipment.reference} en {destination} ({shipment.status})",
                )
            )
    if order.promised_delivery_at:
        entries.append(
            TimelineEntry(
                at=order.promised_delivery_at,
                kind="promised_delivery",
                detail=f"Fecha prometida a {order.customer.name}",
            )
        )
    return sorted(entries, key=lambda e: e.at)


def get_customer_detail(
    session: Session, query: str, now: datetime | None = None, closed_limit: int = 5
) -> CustomerDetail | Ambiguous | None:
    now = now or datetime.now(UTC)
    customer = _resolve(session, Customer, Customer.code, Customer.name, query)
    if not isinstance(customer, Customer):
        return customer

    orders = session.scalars(
        select(Order)
        .where(Order.customer_id == customer.id)
        .options(selectinload(Order.customer))
        .order_by(Order.promised_delivery_at.desc().nulls_last())
    ).all()
    states, events = _order_states(session, list(orders), now)

    open_orders = [s.brief for s in states if s.order.status not in CLOSED_ORDER_STATUSES]
    closed_orders = [s.brief for s in states if s.order.status in CLOSED_ORDER_STATUSES]
    active = {sh.id: sh for s in states for sh in s.shipments if sh.status in ACTIVE_STATUSES}
    active_shipments = sorted(active.values(), key=lambda s: s.estimated_arrival_at or now)

    return CustomerDetail(
        customer=_customer_ref(customer),
        orders_by_status=dict(Counter(order.status for order in orders)),
        open_orders=open_orders,
        recent_closed_orders=closed_orders[:closed_limit],
        open_value_usd=round(sum(o.total_value_usd for o in open_orders), 2),
        active_shipments=[_brief(s, events.get(s.id, [])) for s in active_shipments],
        shipments_with_alerts=sorted(s.reference for s in active_shipments if events.get(s.id)),
    )


def get_product_detail(
    session: Session, query: str, now: datetime | None = None, orders_limit: int = 20
) -> ProductDetail | Ambiguous | None:
    now = now or datetime.now(UTC)
    product = _resolve(session, Product, Product.sku, Product.name, query)
    if not isinstance(product, Product):
        return product

    items = session.scalars(
        select(OrderItem)
        .where(OrderItem.product_id == product.id)
        .options(selectinload(OrderItem.order).selectinload(Order.customer))
    ).all()
    allocations = _allocations_for(session, OrderItem.product_id == product.id)
    allocated_by_item: dict[uuid.UUID, int] = defaultdict(int)
    for alloc in allocations:
        allocated_by_item[alloc.order_item_id] += alloc.quantity_shipped

    active_allocs = [a for a in allocations if a.shipment.status in ACTIVE_STATUSES]
    events = _events_for(session, (a.shipment for a in active_allocs), now)
    units_by_shipment: dict[uuid.UUID, int] = defaultdict(int)
    shipments: dict[uuid.UUID, Shipment] = {}
    for alloc in active_allocs:
        units_by_shipment[alloc.shipment.id] += alloc.quantity_shipped
        shipments[alloc.shipment.id] = alloc.shipment

    open_items = [i for i in items if i.order.status not in CLOSED_ORDER_STATUSES]
    order_lines = sorted(
        (
            ProductOrderLine(
                order_reference=item.order.reference,
                order_status=item.order.status,
                customer=item.order.customer.name,
                quantity_ordered=item.quantity_ordered,
                quantity_allocated=allocated_by_item[item.id],
                promised_delivery_at=item.order.promised_delivery_at,
            )
            for item in items
        ),
        key=lambda line: (line.order_status in CLOSED_ORDER_STATUSES, line.order_reference),
    )

    return ProductDetail(
        sku=product.sku,
        name=product.name,
        category=product.category,
        risk_class=product.risk_class,
        unit_weight_kg=float(product.unit_weight_kg),
        unit_value_usd=float(product.unit_value_usd),
        active=product.active,
        units_pending_allocation=sum(
            max(i.quantity_ordered - allocated_by_item[i.id], 0) for i in open_items
        ),
        units_in_active_shipments=sum(units_by_shipment.values()),
        units_exposed_to_alerts=sum(
            units for sid, units in units_by_shipment.items() if events.get(sid)
        ),
        customers=sorted({i.order.customer.name for i in items}),
        orders=order_lines[:orders_limit],
        active_shipments=[
            ProductShipment(
                shipment=_brief(s, events.get(s.id, [])), quantity=units_by_shipment[sid]
            )
            for sid, s in sorted(shipments.items(), key=lambda kv: kv[1].reference)
        ],
    )


def search_shipments(
    session: Session,
    *,
    destination: str | None = None,
    origin: str | None = None,
    status: str | None = None,
    carrier: str | None = None,
    customer: str | None = None,
    only_active: bool = True,
    limit: int = 20,
    now: datetime | None = None,
) -> list[ShipmentOverview]:
    """Filtros por código o nombre parcial de ubicación, transportista y cliente."""
    now = now or datetime.now(UTC)
    origin_location = Location.__table__.alias("origin_location")
    destination_location = Location.__table__.alias("destination_location")
    query = (
        select(Shipment)
        .join(Route, Shipment.route_id == Route.id)
        .join(origin_location, Route.origin_location_id == origin_location.c.id)
        .join(destination_location, Route.destination_location_id == destination_location.c.id)
        .join(Carrier, Route.carrier_id == Carrier.id)
        .order_by(Shipment.estimated_arrival_at.asc().nulls_last(), Shipment.reference)
    )
    if only_active:
        query = query.where(Shipment.status.in_(ACTIVE_STATUSES))
    if status:
        query = query.where(Shipment.status == status)
    if destination:
        query = query.where(_location_matches(destination_location, destination))
    if origin:
        query = query.where(_location_matches(origin_location, origin))
    if carrier:
        query = query.where(or_(Carrier.code.ilike(carrier), _contains(Carrier.name, carrier)))
    if customer:
        customer_shipments = (
            select(ShipmentAllocation.shipment_id)
            .join(OrderItem, ShipmentAllocation.order_item_id == OrderItem.id)
            .join(Order, OrderItem.order_id == Order.id)
            .join(Customer, Order.customer_id == Customer.id)
            .where(_customer_matches(customer))
        )
        query = query.where(Shipment.id.in_(customer_shipments))

    shipments = list(session.scalars(_shipment_options(query.limit(limit))))
    events = _events_for(session, shipments, now)
    return [_overview(s, events.get(s.id, [])) for s in shipments]


def _location_matches(table, text: str):
    return or_(
        table.c.code.ilike(text),
        _contains(table.c.name, text),
        table.c.country_code.ilike(text),
    )


def list_at_risk_shipments(
    session: Session,
    *,
    min_severity: str = "low",
    category: EventCategory | None = None,
    destination: str | None = None,
    customer: str | None = None,
    limit: int = 20,
    now: datetime | None = None,
) -> list[ShipmentOverview]:
    """Embarques activos con alertas externas vigentes, de mayor a menor severidad y valor."""
    now = now or datetime.now(UTC)
    candidates = search_shipments(
        session, destination=destination, customer=customer, limit=1_000, now=now
    )
    threshold = SEVERITY_ORDER.index(min_severity)
    at_risk = []
    for overview in candidates:
        alerts = [
            a
            for a in overview.alerts
            if SEVERITY_ORDER.index(a.severity) >= threshold
            and (category is None or a.category == category)
        ]
        if alerts:
            at_risk.append(overview.model_copy(update={"alerts": alerts}))
    at_risk.sort(
        key=lambda o: (
            -SEVERITY_ORDER.index(o.shipment.max_alert_severity or "low"),
            -o.cargo_value_usd,
        )
    )
    return at_risk[:limit]


def list_orders(
    session: Session,
    *,
    status: str | None = None,
    customer: str | None = None,
    include_closed: bool = False,
    only_late: bool = False,
    only_at_risk: bool = False,
    limit: int = 10,
    now: datetime | None = None,
) -> tuple[list[OrderSummary], int]:
    """Órdenes por fecha prometida; devuelve la página y el total que cumple los filtros."""
    now = now or datetime.now(UTC)
    query = (
        select(Order)
        .join(Customer, Order.customer_id == Customer.id)
        .options(selectinload(Order.customer))
        .order_by(Order.promised_delivery_at.asc().nulls_last(), Order.reference)
    )
    if status:
        query = query.where(func.lower(Order.status) == status.strip().lower())
    elif not include_closed:
        query = query.where(Order.status.not_in(CLOSED_ORDER_STATUSES))
    if customer:
        query = query.where(_customer_matches(customer))

    states, _ = _order_states(session, list(session.scalars(query)), now)
    rows = [
        OrderSummary(customer=s.order.customer.name, **s.brief.model_dump())
        for s in states
        if (not only_late or s.brief.late) and (not only_at_risk or s.brief.at_risk)
    ]
    return rows[:limit], len(rows)


def list_customers(
    session: Session, *, limit: int = 25, now: datetime | None = None
) -> tuple[list[CustomerSummary], int]:
    """Clientes con su carga abierta, primero los que tienen más órdenes en riesgo."""
    now = now or datetime.now(UTC)
    customers = session.scalars(select(Customer).order_by(Customer.code)).all()
    open_orders = session.scalars(
        select(Order).where(Order.status.not_in(CLOSED_ORDER_STATUSES))
    ).all()
    states, events = _order_states(session, list(open_orders), now)
    by_customer: dict[uuid.UUID, list[_OrderState]] = defaultdict(list)
    for state in states:
        by_customer[state.order.customer_id].append(state)

    rows = []
    for customer in customers:
        group = by_customer[customer.id]
        active = {sh.id for s in group for sh in s.shipments if sh.status in ACTIVE_STATUSES}
        rows.append(
            CustomerSummary(
                code=customer.code,
                name=customer.name,
                service_tier=customer.service_tier,
                open_orders=len(group),
                open_value_usd=round(sum(s.brief.total_value_usd for s in group), 2),
                at_risk_orders=sum(s.brief.at_risk for s in group),
                active_shipments=len(active),
                shipments_with_alerts=sum(1 for sid in active if events.get(sid)),
            )
        )
    rows.sort(key=lambda r: (-r.at_risk_orders, -r.open_value_usd, r.code))
    return rows[:limit], len(rows)


def list_products(
    session: Session,
    *,
    category: str | None = None,
    limit: int = 25,
    now: datetime | None = None,
) -> tuple[list[ProductSummary], int]:
    """Catálogo con exposición: primero lo que va en embarques con alertas vigentes."""
    now = now or datetime.now(UTC)
    query = select(Product).order_by(Product.sku)
    if category:
        query = query.where(Product.category.ilike(category.strip()))
    products = session.scalars(query).all()
    ids = [p.id for p in products]
    if not ids:
        return [], 0

    allocated_by_item: dict[uuid.UUID, int] = defaultdict(int)
    active_units: dict[uuid.UUID, dict[uuid.UUID, int]] = defaultdict(lambda: defaultdict(int))
    shipments: dict[uuid.UUID, Shipment] = {}
    for alloc in _allocations_for(session, OrderItem.product_id.in_(ids)):
        allocated_by_item[alloc.order_item_id] += alloc.quantity_shipped
        if alloc.shipment.status in ACTIVE_STATUSES:
            active_units[alloc.order_item.product_id][alloc.shipment.id] += alloc.quantity_shipped
            shipments[alloc.shipment.id] = alloc.shipment
    events = _events_for(session, shipments.values(), now)

    pending: dict[uuid.UUID, int] = defaultdict(int)
    open_orders: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    open_items = session.scalars(
        select(OrderItem)
        .join(Order)
        .where(OrderItem.product_id.in_(ids), Order.status.not_in(CLOSED_ORDER_STATUSES))
    )
    for item in open_items:
        pending[item.product_id] += max(item.quantity_ordered - allocated_by_item[item.id], 0)
        open_orders[item.product_id].add(item.order_id)

    rows = [
        ProductSummary(
            sku=p.sku,
            name=p.name,
            category=p.category,
            risk_class=p.risk_class,
            units_pending_allocation=pending[p.id],
            units_in_active_shipments=sum(active_units[p.id].values()),
            units_exposed_to_alerts=sum(
                units for sid, units in active_units[p.id].items() if events.get(sid)
            ),
            open_orders=len(open_orders[p.id]),
        )
        for p in products
    ]
    rows.sort(key=lambda r: (-r.units_exposed_to_alerts, -r.units_in_active_shipments, r.sku))
    return rows[:limit], len(rows)


def get_operations_overview(session: Session, now: datetime | None = None) -> OperationsOverview:
    """Foto general de la operación para preguntas abiertas."""
    now = now or datetime.now(UTC)
    orders = session.scalars(select(Order).order_by(Order.reference)).all()
    open_orders = [o for o in orders if o.status not in CLOSED_ORDER_STATUSES]
    states, _ = _order_states(session, open_orders, now)

    active = session.scalars(
        select(Shipment).where(Shipment.status.in_(ACTIVE_STATUSES)).order_by(Shipment.reference)
    ).all()
    events = _events_for(session, active, now)
    distinct_events = {
        (e.source, e.source_event_id): e.severity for group in events.values() for e in group
    }
    severity_counts = Counter(distinct_events.values())
    shipment_counts = session.execute(
        select(Shipment.status, func.count()).group_by(Shipment.status)
    ).all()
    at_risk = [s.brief.reference for s in states if s.brief.at_risk]
    late = [s.brief.reference for s in states if s.brief.late]
    with_alerts = [s.reference for s in active if events.get(s.id)]

    return OperationsOverview(
        generated_at=now,
        customers=session.scalar(select(func.count()).select_from(Customer)),
        products=session.scalar(select(func.count()).select_from(Product)),
        orders_by_status=dict(Counter(o.status for o in orders)),
        open_orders=len(open_orders),
        open_value_usd=round(sum(s.brief.total_value_usd for s in states), 2),
        at_risk_open_count=len(at_risk),
        at_risk_open_orders=at_risk[:MAX_OVERVIEW_REFERENCES],
        late_open_count=len(late),
        late_open_orders=late[:MAX_OVERVIEW_REFERENCES],
        shipments_by_status={status: total for status, total in shipment_counts},
        active_shipments_with_alerts_count=len(with_alerts),
        active_shipments_with_alerts=with_alerts[:MAX_OVERVIEW_REFERENCES],
        active_alerts_by_severity={
            severity: severity_counts[severity]
            for severity in reversed(SEVERITY_ORDER)
            if severity_counts[severity]
        },
    )
