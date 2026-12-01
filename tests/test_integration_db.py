"""Seed, consultas y join contra el PostgreSQL de docker compose.

Cada test corre dentro de una transacción que se revierte al final: no deja datos.
"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session

from cargosentinel.contracts.tools import execute_tool
from cargosentinel.core.config import get_settings
from cargosentinel.repositories.audit import insert_security_event
from cargosentinel.repositories.db import make_engine
from cargosentinel.repositories.events import (
    list_events_for_shipment,
    upsert_event,
    upsert_link,
)
from cargosentinel.repositories.models import (
    AuditLog,
    EventShipmentLink,
    Incident,
    Order,
    Shipment,
    ShipmentAllocation,
)
from cargosentinel.repositories.operations import (
    Ambiguous,
    get_customer_detail,
    get_operations_overview,
    get_order_detail,
    get_product_detail,
    list_at_risk_shipments,
    list_customers,
    list_orders,
    list_products,
    search_shipments,
)
from cargosentinel.repositories.readonly_sql import execute_read_only
from cargosentinel.repositories.seed import seed_demo_data
from cargosentinel.repositories.shipments import list_active_shipments
from cargosentinel.security.contracts import SecurityEvent
from cargosentinel.security.sql_guardrail import validate_read_only_sql
from cargosentinel.services.event_matching import find_affected_shipments
from cargosentinel.tools.risk_actions import build_risk_action_tools
from cargosentinel.tools.shipments import build_get_shipment_tool
from tests.conftest import NOW, make_event

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def engine():
    try:
        engine = make_engine(get_settings().database_url)
        with engine.connect():
            pass
    except (OperationalError, ValueError) as e:
        pytest.skip(f"PostgreSQL no disponible: {e}")
    yield engine
    engine.dispose()


@pytest.fixture
def connection(engine):
    with engine.connect() as conn:
        transaction = conn.begin()
        yield conn
        transaction.rollback()


@pytest.fixture
def session(connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
        yield session


def count(session: Session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def test_seed_is_idempotent(session):
    seed_demo_data(session, now=NOW)
    before = (count(session, Order), count(session, Shipment), count(session, ShipmentAllocation))
    assert before[0] >= 30
    assert before[1] >= 30
    seed_demo_data(session, now=NOW)
    assert (
        count(session, Order),
        count(session, Shipment),
        count(session, ShipmentAllocation),
    ) == before


def test_active_shipments_include_cargo_and_skip_delivered(session):
    seed_demo_data(session, now=NOW)
    by_reference = {s.reference: s for s in list_active_shipments(session)}

    assert len(by_reference) >= 20
    assert {"SHP-0001", "SHP-0002"} <= set(by_reference)
    assert "SHP-0003" not in by_reference
    houston = by_reference["SHP-0001"]
    assert houston.destination.code == "USHOU"
    assert {line.sku for line in houston.cargo} == {"SKU-TV-55", "SKU-VAC-01"}
    assert houston.total_value_usd == 120 * 420 + 40 * 1200


def test_demo_event_links_only_the_houston_shipment_once(session):
    event = seed_demo_data(session, now=NOW)
    event_row = upsert_event(session, event)
    matches = find_affected_shipments(event, list_active_shipments(session))
    assert [m.shipment.reference for m in matches] == ["SHP-0001"]

    for _ in range(2):
        link = upsert_link(session, event_row.id, matches[0])
    links = session.scalars(
        select(EventShipmentLink).where(EventShipmentLink.event_id == event_row.id)
    ).all()
    assert len(links) == 1
    assert link.status == "candidate" and link.match_method == "location_rule"


def test_get_shipment_tool_reads_from_postgres(connection, session):
    seed_demo_data(session, now=NOW)
    session.flush()
    spec = build_get_shipment_tool(
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint")
    )
    result = execute_tool(spec.name, '{"reference": "SHP-0001"}', {spec.name: spec})
    assert result["destination"]["code"] == "USHOU"
    assert result["customers"] == ["Clínica Delta", "Norte Retail"]
    assert {line["order_reference"] for line in result["cargo"]} == {"ORD-1001", "ORD-1002"}


def link_demo_event(session: Session) -> None:
    event = seed_demo_data(session, now=NOW)
    event_row = upsert_event(session, event)
    for match in find_affected_shipments(event, list_active_shipments(session)):
        upsert_link(session, event_row.id, match)


def test_expired_events_are_hidden(session):
    link_demo_event(session)
    shipment = session.scalars(select(Shipment).where(Shipment.reference == "SHP-0001")).one()
    expired = make_event().model_copy(
        update={
            "source_event_id": "EXPIRED-0001",
            "title": "Alerta vencida",
            "expires_at": NOW - timedelta(hours=1),
        }
    )
    expired_row = upsert_event(session, expired)
    (match,) = [
        m
        for m in find_affected_shipments(expired, list_active_shipments(session))
        if m.shipment.reference == "SHP-0001"
    ]
    upsert_link(session, expired_row.id, match)

    titles = [e.title for e in list_events_for_shipment(session, shipment.id, now=NOW)]
    assert "Alerta vencida" not in titles
    assert any(title.startswith("Aviso de huracán") for title in titles)


def test_order_detail_shows_lines_shipments_alerts_and_timeline(session):
    link_demo_event(session)
    detail = get_order_detail(session, "ord-1001", now=NOW)

    assert detail.customer.code == "CUS-001"
    tools_line = next(line for line in detail.lines if line.sku == "SKU-TOOL-10")
    assert (tools_line.quantity_ordered, tools_line.quantity_allocated) == (300, 300)
    assert {s.shipment_reference for s in tools_line.shipments} == {"SHP-0002", "SHP-0003"}
    assert detail.allocated_pct == 100.0
    assert [s.reference for s in detail.shipments] == ["SHP-0001", "SHP-0002", "SHP-0003"]
    assert any(a.title.startswith("Aviso de huracán") for a in detail.alerts["SHP-0001"])
    kinds = [entry.kind for entry in detail.timeline]
    assert kinds[0] == "order_created" and "promised_delivery" in kinds
    assert get_order_detail(session, "ORD-9999") is None


def test_customer_lookup_by_name_and_ambiguity(session):
    link_demo_event(session)
    detail = get_customer_detail(session, "clínica", now=NOW)

    assert detail.customer.code == "CUS-002"
    assert "ORD-1002" in [o.reference for o in detail.open_orders]
    assert next(o for o in detail.open_orders if o.reference == "ORD-1002").at_risk is True
    assert "SHP-0001" in detail.shipments_with_alerts
    assert isinstance(get_customer_detail(session, "CUS-00"), Ambiguous)
    assert get_customer_detail(session, "no existe") is None


def test_product_detail_reports_exposure(session):
    link_demo_event(session)
    detail = get_product_detail(session, "vacunas", now=NOW)

    assert detail.sku == "SKU-VAC-01"
    assert detail.units_exposed_to_alerts >= 40
    assert "SHP-0001" in [p.shipment.reference for p in detail.active_shipments]
    assert "Clínica Delta" in detail.customers


def test_search_and_at_risk_shipments(session):
    link_demo_event(session)

    long_beach = search_shipments(session, destination="long beach", now=NOW)
    assert long_beach and all(o.shipment.destination == "USLGB" for o in long_beach)
    assert all(o.shipment.status != "delivered" for o in long_beach)
    by_customer = search_shipments(session, customer="CUS-002", now=NOW)
    assert all("Clínica Delta" in o.customers for o in by_customer)

    at_risk = list_at_risk_shipments(session, min_severity="high", now=NOW)
    houston = next(o for o in at_risk if o.shipment.reference == "SHP-0001")
    assert houston.cargo_value_usd == 120 * 420 + 40 * 1200
    assert "perishable" in houston.risk_classes
    quakes = list_at_risk_shipments(session, category="earthquake", now=NOW)
    assert all(a.category == "earthquake" for o in quakes for a in o.alerts)


def test_list_orders_pages_and_filters(session):
    link_demo_event(session)

    page, total = list_orders(session, limit=5, now=NOW)
    assert len(page) == 5 and total >= 20
    assert all(o.status not in ("completed", "cancelled") for o in page)
    promised = [o.promised_delivery_at for o in page]
    assert promised == sorted(promised)

    clinic, _ = list_orders(session, customer="clínica", limit=25, now=NOW)
    assert clinic and all(o.customer == "Clínica Delta" for o in clinic)
    unaccented, _ = list_orders(session, customer="CLINICA", limit=25, now=NOW)
    assert unaccented == clinic
    assert get_customer_detail(session, "clinica delta", now=NOW).customer.code == "CUS-002"
    at_risk, _ = list_orders(session, only_at_risk=True, limit=25, now=NOW)
    assert {"ORD-1001", "ORD-1002"} <= {o.reference for o in at_risk}
    _, with_closed = list_orders(session, include_closed=True, now=NOW)
    assert with_closed > total
    completed, _ = list_orders(session, status="COMPLETED", limit=25, now=NOW)
    assert completed and all(o.status == "completed" for o in completed)


def test_list_customers_and_products_show_exposure(session):
    link_demo_event(session)

    customers, total = list_customers(session, now=NOW)
    assert total == len(customers) >= 6
    clinic = next(c for c in customers if c.code == "CUS-002")
    assert clinic.at_risk_orders >= 1 and clinic.shipments_with_alerts >= 1

    products, _ = list_products(session, now=NOW)
    vaccines = next(p for p in products if p.sku == "SKU-VAC-01")
    assert vaccines.units_exposed_to_alerts >= 40
    assert products[0].units_exposed_to_alerts >= products[-1].units_exposed_to_alerts
    pharma, pharma_total = list_products(session, category="PHARMA", now=NOW)
    assert pharma_total == len(pharma) and all(p.category == "pharma" for p in pharma)


def test_operations_overview_counts(session):
    link_demo_event(session)
    overview = get_operations_overview(session, now=NOW)

    assert overview.customers >= 6 and overview.products >= 10
    assert overview.open_orders == overview.orders_by_status.get("allocated", 0)
    assert "ORD-1002" in overview.at_risk_open_orders
    assert overview.at_risk_open_count >= len(overview.at_risk_open_orders)
    assert "SHP-0001" in overview.active_shipments_with_alerts
    assert overview.shipments_by_status["delivered"] >= 1
    assert overview.active_alerts_by_severity.get("high", 0) >= 1


def test_security_events_are_persisted_and_append_only(session, connection):
    event = SecurityEvent(
        event_type="prompt_injection",
        action="ingest_event:NWS-EVIL",
        outcome="blocked",
        actor="system",
        origin="ingestion:nws",
        details={"rules": ["override_previous_instructions"]},
    )
    row = insert_security_event(session, event)
    stored = session.get(AuditLog, row.id)
    assert (stored.category, stored.event_type, stored.outcome) == (
        "security",
        "prompt_injection",
        "blocked",
    )
    assert stored.details == {"rules": ["override_previous_instructions"]}

    with pytest.raises(DBAPIError, match="append-only"), connection.begin_nested():
        connection.execute(text("UPDATE audit_log SET outcome = 'redacted'"))


def _snapshot(session: Session) -> dict:
    shipments = session.execute(
        select(
            Shipment.reference, Shipment.status, Shipment.route_id, Shipment.estimated_arrival_at
        ).order_by(Shipment.reference)
    ).all()
    incidents = session.execute(
        select(
            Incident.reference,
            Incident.shipment_id,
            Incident.type,
            Incident.severity,
            Incident.status,
            Incident.opened_at,
        ).order_by(Incident.reference)
    ).all()
    return {"shipments": shipments, "incidents": incidents}


def test_generator_is_reproducible_by_seed(session):
    seed_demo_data(session, now=NOW, seed=42)
    first = _snapshot(session)
    seed_demo_data(session, now=NOW, seed=7)
    other = _snapshot(session)
    seed_demo_data(session, now=NOW, seed=42)

    assert _snapshot(session) == first
    assert other != first
    assert first["incidents"]
    anchors = {row.reference: row.status for row in first["shipments"][:3]}
    assert anchors == {"SHP-0001": "in_transit", "SHP-0002": "in_transit", "SHP-0003": "delivered"}


def test_generator_honors_the_requested_volume(session):
    seed_demo_data(session, now=NOW, shipments=45)
    references = set(session.scalars(select(Shipment.reference)))
    assert {"SHP-0001", "SHP-0045"} <= references


def _risk_tools(connection, tmp_path) -> dict:
    def factory() -> Session:
        return Session(bind=connection, join_transaction_mode="create_savepoint")

    specs = build_risk_action_tools(factory, reports_dir=tmp_path, clock=lambda: NOW)
    return {spec.name: spec for spec in specs}


def test_risk_tools_against_postgres(connection, session, tmp_path):
    link_demo_event(session)
    session.flush()
    tools = _risk_tools(connection, tmp_path)

    at_risk = execute_tool("get_shipments_at_risk", '{"limit": 25}', tools)
    references = {item["reference"] for item in at_risk["items"]}
    assert "SHP-0001" in references and "SHP-0003" not in references
    houston = next(item for item in at_risk["items"] if item["reference"] == "SHP-0001")
    assert "external_alert" in houston["reasons"]
    assert houston["risk_level"] in ("high", "critical")

    report = execute_tool("generate_delay_report", '{"group_by": "destination"}', tools)
    assert "error" not in report
    assert report["rows"] >= 1


def test_reroute_is_validated_against_state_and_never_mutates(connection, session, tmp_path):
    seed_demo_data(session, now=NOW)
    session.flush()
    tools = _risk_tools(connection, tmp_path)
    before = _snapshot(session)

    def propose(reference: str, destination: str = "USLGB") -> dict:
        arguments = {
            "shipment_reference": reference,
            "new_destination_code": destination,
            "reason": "Cierre del Port of Houston por huracán",
        }
        return execute_tool("propose_reroute", json.dumps(arguments), tools)

    assert propose("SHP-0001")["status"] == "pending_approval"
    assert propose("SHP-0003")["code"] == "conflict"
    assert propose("SHP-9999")["code"] == "not_found"
    assert propose("SHP-0001", "ZZZZZ")["code"] == "not_found"
    session.expire_all()
    assert _snapshot(session) == before


def test_read_only_executor_runs_validated_sql_and_refuses_writes(engine):
    validated = validate_read_only_sql("SELECT count(*) AS total FROM shipments")
    with Session(engine) as fresh:
        assert "total" in execute_read_only(fresh, validated)[0]
    with Session(engine) as fresh, pytest.raises(DBAPIError, match="read-only"):
        execute_read_only(fresh, "DELETE FROM audit_log")
