from contextlib import nullcontext

from cargosentinel.contracts.events import LinkedExternalEvent
from cargosentinel.contracts.operations import OrderSummary
from cargosentinel.contracts.tools import execute_tool
from cargosentinel.tools import build_read_only_tools
from cargosentinel.tools import operations as operations_tool
from cargosentinel.tools import shipments as shipments_tool
from cargosentinel.tools.shipments import build_get_shipment_tool
from tests.conftest import NOW, make_shipment


def tools_with(monkeypatch, lookup, events=None) -> dict:
    monkeypatch.setattr(shipments_tool, "get_shipment_by_reference", lookup)
    monkeypatch.setattr(
        shipments_tool, "list_events_for_shipment", lambda session, shipment_id: events or []
    )
    spec = build_get_shipment_tool(lambda: nullcontext(object()))
    return {spec.name: spec}


def test_definition_matches_openai_format(monkeypatch):
    spec = tools_with(monkeypatch, lambda s, r: None)["get_shipment"]
    definition = spec.to_openai()
    assert definition["type"] == "function"
    assert definition["function"]["parameters"]["properties"]["reference"]["type"] == "string"
    assert "pattern" not in definition["function"]["parameters"]["properties"]["reference"]


def test_returns_shipment_detail(monkeypatch):
    tools = tools_with(monkeypatch, lambda session, ref: make_shipment(ref))
    result = execute_tool("get_shipment", '{"reference": "SHP-0001"}', tools)
    assert result["reference"] == "SHP-0001"
    assert result["customers"] == ["Clínica Delta"]
    assert result["total_value_usd"] == 48000.0
    assert result["external_events"] == []


def test_includes_linked_external_events(monkeypatch):
    event = LinkedExternalEvent(
        source="nws",
        source_event_id="urn:oid:2.49.0.1.840.0.abc",
        category="weather",
        severity="high",
        title="Hurricane Warning (Harris, TX)",
        occurred_at=NOW,
        confidence_score=0.9,
        rationale="El destino USHOU está a 10.1 km del evento.",
    )
    tools = tools_with(monkeypatch, lambda session, ref: make_shipment(ref), events=[event])
    result = execute_tool("get_shipment", '{"reference": "SHP-0001"}', tools)
    assert result["external_events"][0]["source"] == "nws"
    assert result["external_events"][0]["severity"] == "high"
    assert result["external_events"][0]["rationale"].startswith("El destino USHOU")


def test_unknown_reference_is_an_error_for_the_model(monkeypatch):
    tools = tools_with(monkeypatch, lambda session, ref: None)
    assert execute_tool("get_shipment", '{"reference": "SHP-9999"}', tools) == {
        "error": "No existe el embarque SHP-9999",
        "code": "not_found",
    }


def test_invalid_arguments_are_rejected_before_running(monkeypatch):
    called = []
    tools = tools_with(monkeypatch, lambda session, ref: called.append(ref))
    result = execute_tool("get_shipment", '{"reference": "DROP TABLE"}', tools)
    assert result["error"].startswith("Argumentos inválidos: reference")
    assert called == []


def test_unknown_tool_and_handler_failures_never_raise(monkeypatch):
    def boom(session, ref):
        raise RuntimeError("detalle interno")

    tools = tools_with(monkeypatch, boom)
    assert execute_tool("borrar_todo", "{}", tools) == {
        "error": "La herramienta borrar_todo no existe",
        "code": "not_found",
    }
    result = execute_tool("get_shipment", '{"reference": "SHP-0001"}', tools)
    assert result == {"error": "La herramienta get_shipment falló", "code": "internal"}


def test_read_only_tools_include_exploration_tools():
    definitions = [spec.to_openai() for spec in build_read_only_tools(lambda: nullcontext())]
    names = [d["function"]["name"] for d in definitions]
    assert {"get_operations_overview", "list_orders", "list_customers", "list_products"} <= set(
        names
    )
    assert len(names) == len(set(names))
    overview = next(d for d in definitions if d["function"]["name"] == "get_operations_overview")
    assert overview["function"]["parameters"]["properties"] == {}


def test_list_orders_reports_total_and_validates_limit(monkeypatch):
    received = {}
    row = OrderSummary(
        reference="ORD-1001",
        status="allocated",
        promised_delivery_at=NOW,
        total_value_usd=10.0,
        shipment_references=["SHP-0001"],
        at_risk=True,
        customer="Norte Retail",
    )

    def fake_list_orders(session, **kwargs):
        received.update(kwargs)
        return [row], 12

    monkeypatch.setattr(operations_tool.repo, "list_orders", fake_list_orders)
    tools = {s.name: s for s in build_read_only_tools(lambda: nullcontext())}

    result = execute_tool("list_orders", '{"only_at_risk": true}', tools)
    assert (result["count"], result["total"]) == (1, 12)
    assert result["results"][0]["customer"] == "Norte Retail"
    assert received["only_at_risk"] is True and received["limit"] == 10
    assert execute_tool("list_orders", '{"limit": 500}', tools)["error"].startswith(
        "Argumentos inválidos"
    )
