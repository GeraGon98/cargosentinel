"""Grafo de conocimiento de la operación, construido con reglas desde PostgreSQL.

Nodos: puertos, transportistas, rutas, clientes, órdenes, productos, embarques, eventos
externos, niveles de servicio, clases de riesgo y chunks de documentos. Las aristas salen de
las llaves foráneas (embarque -> ruta -> transportista) y de menciones explícitas en los
chunks (un contrato que nombra a Oceanic Lines o a USHOU). Sin LLM: cada arista se puede
explicar y el grafo se reconstruye igual con los mismos datos.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

import networkx as nx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from cargosentinel.repositories.models import (
    Carrier,
    Chunk,
    Customer,
    Document,
    ExternalEvent,
    Location,
    Order,
    OrderItem,
    Product,
    Route,
    Shipment,
    ShipmentAllocation,
)

# Sinónimos en español para nodos cuyo nombre técnico no aparece en los documentos.
CONCEPT_ALIASES: dict[str, tuple[str, ...]] = {
    "risk_class:perishable": ("perishable", "refrigerad", "cadena de frío", "reefer"),
    "risk_class:hazardous": ("hazardous", "materiales peligrosos", "carga peligrosa"),
    "risk_class:fragile": ("fragile", "carga frágil"),
    "tier:critical": ("critical",),
    "tier:priority": ("priority",),
    "tier:standard": ("standard",),
}
MIN_ALIAS_CHARS = 5


def node_id(kind: str, key: str) -> str:
    return f"{kind}:{key}"


def _add(graph: nx.Graph, kind: str, key: str, label: str, **attrs) -> str:
    nid = node_id(kind, key)
    graph.add_node(nid, kind=kind, key=key, label=label, **attrs)
    return nid


def entity_aliases(graph: nx.Graph) -> dict[str, list[str]]:
    """Textos que identifican cada entidad: código, nombre, nombre corto del puerto y primera
    palabra del producto ("Vacunas" encuentra "vacunas refrigeradas")."""
    aliases: dict[str, list[str]] = {}
    for nid, data in graph.nodes(data=True):
        kind = data["kind"]
        if kind in ("chunk", "route", "event", "order"):
            if kind == "order":
                aliases[nid] = [data["key"]]
            continue
        names = list(CONCEPT_ALIASES.get(nid, ()))
        if kind not in ("tier", "risk_class"):
            names += [data["key"], data["label"]]
        if kind == "location":
            names.append(data["label"].removeprefix("Port of "))
        if kind == "product":
            first = data["label"].split()[0]
            if len(first) >= MIN_ALIAS_CHARS:
                names.append(first)
        aliases[nid] = list(dict.fromkeys(n for n in names if n))
    return aliases


def alias_pattern(alias: str) -> re.Pattern[str]:
    """Códigos en mayúsculas se comparan exactos; nombres, como prefijo sin mayúsculas."""
    if re.fullmatch(r"[A-Z0-9-]+", alias):
        return re.compile(rf"(?<![\w-]){re.escape(alias)}(?![\w-])")
    return re.compile(rf"(?<!\w){re.escape(alias)}", re.IGNORECASE)


def alias_patterns(graph: nx.Graph) -> dict[str, list[re.Pattern[str]]]:
    return {
        nid: [alias_pattern(name) for name in names] for nid, names in entity_aliases(graph).items()
    }


def mentions(text: str, patterns: dict[str, list[re.Pattern[str]]]) -> set[str]:
    return {nid for nid, compiled in patterns.items() if any(p.search(text) for p in compiled)}


def build_graph(session: Session, *, now: datetime | None = None) -> nx.Graph:
    now = now or datetime.now(UTC)
    graph = nx.Graph()

    for loc in session.scalars(select(Location)):
        _add(graph, "location", loc.code, loc.name, country=loc.country_code)
    for carrier in session.scalars(select(Carrier)):
        _add(graph, "carrier", carrier.code, carrier.name)
    for customer in session.scalars(select(Customer)):
        cid = _add(graph, "customer", customer.code, customer.name, tier=customer.service_tier)
        tier = _add(graph, "tier", customer.service_tier, f"nivel {customer.service_tier}")
        graph.add_edge(cid, tier, relation="has_tier")
    for product in session.scalars(select(Product)):
        pid = _add(graph, "product", product.sku, product.name, risk_class=product.risk_class)
        if product.risk_class != "standard":
            rc = _add(graph, "risk_class", product.risk_class, f"carga {product.risk_class}")
            graph.add_edge(pid, rc, relation="has_risk_class")

    routes = session.scalars(
        select(Route).options(
            joinedload(Route.origin), joinedload(Route.destination), joinedload(Route.carrier)
        )
    )
    route_ids: dict = {}
    for route in routes:
        key = f"{route.origin.code}-{route.destination.code}-{route.carrier.code}"
        rid = _add(
            graph,
            "route",
            key,
            f"{route.origin.code} → {route.destination.code} ({route.carrier.code})",
        )
        route_ids[route.id] = rid
        graph.add_edge(rid, node_id("location", route.origin.code), relation="origin")
        graph.add_edge(rid, node_id("location", route.destination.code), relation="destination")
        graph.add_edge(rid, node_id("carrier", route.carrier.code), relation="operated_by")

    for order in session.scalars(select(Order).options(joinedload(Order.customer))):
        oid = _add(graph, "order", order.reference, order.reference, status=order.status)
        graph.add_edge(oid, node_id("customer", order.customer.code), relation="placed_by")

    shipments = session.scalars(select(Shipment)).all()
    shipment_ids = {}
    for ship in shipments:
        sid = _add(graph, "shipment", ship.reference, ship.reference, status=ship.status)
        shipment_ids[ship.id] = sid
        graph.add_edge(sid, route_ids[ship.route_id], relation="follows")

    allocations = session.execute(
        select(ShipmentAllocation.shipment_id, Order.reference, Product.sku)
        .join(OrderItem, ShipmentAllocation.order_item_id == OrderItem.id)
        .join(Order, OrderItem.order_id == Order.id)
        .join(Product, OrderItem.product_id == Product.id)
    )
    for shipment_id, order_ref, sku in allocations:
        sid = shipment_ids[shipment_id]
        graph.add_edge(sid, node_id("order", order_ref), relation="carries_order")
        graph.add_edge(sid, node_id("product", sku), relation="carries_product")

    events = session.scalars(
        select(ExternalEvent)
        .options(joinedload(ExternalEvent.links))
        .where(or_(ExternalEvent.expires_at.is_(None), ExternalEvent.expires_at > now))
    ).unique()
    for event in events:
        eid = _add(
            graph,
            "event",
            f"{event.source}:{event.source_event_id}",
            event.title,
            severity=event.severity,
            category=event.category,
        )
        for link in event.links:
            if link.status != "rejected":
                graph.add_edge(eid, shipment_ids[link.shipment_id], relation="threatens")

    _add_chunks(graph, session.execute(select(Chunk, Document).join(Document)).all())
    return graph


def _add_chunks(graph: nx.Graph, rows: Iterable[tuple[Chunk, Document]]) -> None:
    patterns = alias_patterns(graph)
    for chunk, document in rows:
        citation = f"{document.code}#{chunk.section}"
        cid = _add(
            graph,
            "chunk",
            f"{document.code}#{chunk.ordinal}",
            citation,
            chunk_id=str(chunk.id),
            document=document.code,
            title=document.title,
            doc_type=document.doc_type,
            section=chunk.section,
            text=chunk.text,
        )
        for target in mentions(f"{chunk.section}\n{chunk.text}", patterns):
            graph.add_edge(cid, target, relation="mentions")


def save_graph(graph: nx.Graph, path: Path | str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = nx.node_link_data(graph, edges="edges")
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def load_graph(path: Path | str) -> nx.Graph:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return nx.node_link_graph(data, edges="edges")
