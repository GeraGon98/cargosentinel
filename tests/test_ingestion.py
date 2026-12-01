from __future__ import annotations

import uuid
from types import SimpleNamespace

import httpx
import pytest

from cargosentinel.contracts.shipments import LocationRef
from cargosentinel.ingestion import nws, usgs
from cargosentinel.ingestion.base import FetchedEvent, IngestionError, build_http_client
from cargosentinel.ingestion.sources import fetch_sources
from cargosentinel.services import ingestion as ingestion_service
from tests.conftest import HOUSTON, LONG_BEACH, NOW, make_event, make_shipment

HOUSTON_PORT = LocationRef(
    code="USHOU", name="Port of Houston", latitude=HOUSTON[0], longitude=HOUSTON[1]
)
LONG_BEACH_PORT = LocationRef(
    code="USLGB", name="Port of Long Beach", latitude=LONG_BEACH[0], longitude=LONG_BEACH[1]
)


def usgs_feature(mag: float | None = 6.2, alert: str | None = None) -> dict:
    return {
        "type": "Feature",
        "id": "us7000abcd",
        "properties": {
            "mag": mag,
            "place": "10 km SE of Houston, Texas",
            "time": 1_791_828_000_000,
            "title": "M 6.2 - 10 km SE of Houston, Texas",
            "url": "https://earthquake.usgs.gov/earthquakes/eventpage/us7000abcd",
            "alert": alert,
        },
        "geometry": {"type": "Point", "coordinates": [-95.30, 29.70, 10.0]},
    }


def nws_feature(alert_id: str = "urn:oid:nws-1", geometry: dict | None = None) -> dict:
    return {
        "id": f"https://api.weather.gov/alerts/{alert_id}",
        "type": "Feature",
        "geometry": geometry,
        "properties": {
            "id": alert_id,
            "areaDesc": "Harris, TX",
            "headline": "Hurricane Warning issued by NWS Houston/Galveston TX",
            "event": "Hurricane Warning",
            "severity": "Extreme",
            "description": "Hurricane conditions expected.",
            "instruction": "Complete preparations.",
            "onset": "2026-10-12T16:00:00-05:00",
            "expires": "2026-10-13T04:00:00-05:00",
            "ends": "2026-10-14T16:00:00-05:00",
        },
    }


def collection(*features: dict) -> dict:
    return {"type": "FeatureCollection", "features": list(features)}


def client_for(handler) -> httpx.Client:
    return build_http_client(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    ("mag", "alert", "expected"),
    [
        (4.6, None, "low"),
        (5.4, None, "medium"),
        (6.2, None, "high"),
        (7.1, None, "critical"),
        (5.0, "red", "critical"),
        (7.5, "green", "critical"),
    ],
)
def test_usgs_severity_uses_magnitude_and_pager(mag, alert, expected):
    parsed = usgs.parse_feature(usgs_feature(mag, alert))
    assert parsed.event.severity == expected


def test_usgs_normalizes_geojson_feature():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=collection(usgs_feature(), usgs_feature(mag=None)))

    with client_for(handler) as client:
        items = usgs.fetch_earthquakes(client, min_magnitude=5, now=NOW)

    assert len(items) == 1
    event = items[0].event
    assert (event.source, event.source_event_id, event.category) == (
        "usgs",
        "us7000abcd",
        "earthquake",
    )
    assert (event.latitude, event.longitude) == (29.70, -95.30)
    assert event.occurred_at.tzinfo is not None
    assert items[0].raw_payload["id"] == "us7000abcd"
    assert requests[0].url.params["minmagnitude"] == "5"
    assert requests[0].url.params["starttime"] == "2026-10-11T18:00:00"


def test_nws_alert_without_geometry_falls_back_to_port():
    item = nws.parse_feature(nws_feature(), HOUSTON_PORT)
    assert (item.event.latitude, item.event.longitude) == HOUSTON
    assert item.event.severity == "critical"
    assert item.event.category == "weather"
    assert item.event.title.endswith("(Harris, TX)")
    assert "Complete preparations." in item.event.description


def test_nws_expiration_prefers_end_of_event_over_message_expiry():
    item = nws.parse_feature(nws_feature(), HOUSTON_PORT)
    assert item.event.expires_at.isoformat() == "2026-10-14T16:00:00-05:00"

    feature = nws_feature()
    del feature["properties"]["ends"]
    item = nws.parse_feature(feature, HOUSTON_PORT)
    assert item.event.expires_at.isoformat() == "2026-10-13T04:00:00-05:00"


def test_usgs_events_expire_after_the_relevance_window():
    event = usgs.parse_feature(usgs_feature()).event
    assert event.expires_at - event.occurred_at == usgs.RELEVANCE_WINDOW


def test_nws_alert_with_polygon_uses_centroid():
    polygon = {
        "type": "Polygon",
        "coordinates": [
            [[-96.0, 29.0], [-95.0, 29.0], [-95.0, 30.0], [-96.0, 30.0], [-96.0, 29.0]]
        ],
    }
    item = nws.parse_feature(nws_feature(geometry=polygon), HOUSTON_PORT)
    assert (item.event.latitude, item.event.longitude) == (29.5, -95.5)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Minor", "low"), ("Moderate", "medium"), ("Severe", "high"), ("Unknown", "low")],
)
def test_nws_severity_mapping(raw, expected):
    feature = nws_feature()
    feature["properties"]["severity"] = raw
    assert nws.parse_feature(feature, HOUSTON_PORT).event.severity == expected


def test_nws_queries_each_port_and_dedupes_shared_alerts():
    points = []

    def handler(request: httpx.Request) -> httpx.Response:
        points.append(request.url.params["point"])
        assert request.headers["User-Agent"].startswith("cargosentinel/")
        return httpx.Response(200, json=collection(nws_feature("shared")))

    with client_for(handler) as client:
        items = nws.fetch_alerts(client, [HOUSTON_PORT, LONG_BEACH_PORT])

    assert points == ["29.7355,-95.2690", "33.7542,-118.2165"]
    assert [item.event.source_event_id for item in items] == ["shared"]


def test_http_errors_and_bad_payloads_raise_ingestion_error():
    with client_for(lambda request: httpx.Response(503)) as client, pytest.raises(IngestionError):
        usgs.fetch_earthquakes(client, now=NOW)
    with (
        client_for(lambda r: httpx.Response(200, json={"x": 1})) as client,
        pytest.raises(IngestionError),
    ):
        nws.fetch_alerts(client, [HOUSTON_PORT])

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timeout", request=request)

    with client_for(timeout) as client, pytest.raises(IngestionError):
        usgs.fetch_earthquakes(client, now=NOW)


def test_a_failing_source_does_not_block_the_others():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.weather.gov":
            return httpx.Response(500)
        return httpx.Response(200, json=collection(usgs_feature()))

    with client_for(handler) as client:
        report = fetch_sources(client, ["nws", "usgs"], us_locations=[HOUSTON_PORT], now=NOW)

    assert [item.event.source for item in report.items] == ["usgs"]
    assert set(report.errors) == {"nws"}


def test_ingest_events_persists_events_and_links_affected_shipments(monkeypatch):
    saved_events, saved_links = [], []

    def fake_upsert_event(session, event, raw_payload=None):
        saved_events.append((event.source_event_id, raw_payload))
        return SimpleNamespace(id=uuid.uuid4())

    monkeypatch.setattr(ingestion_service, "upsert_event", fake_upsert_event)
    monkeypatch.setattr(
        ingestion_service,
        "upsert_link",
        lambda session, event_id, match: saved_links.append(match.shipment.reference),
    )

    near = FetchedEvent(event=make_event(), raw_payload={"origin": "test"})
    far = FetchedEvent(
        event=make_event(lat=0, lon=0).model_copy(update={"source_event_id": "FAR"}),
        raw_payload={},
    )
    shipments = [make_shipment("SHP-0001"), make_shipment("SHP-0002", destination=LONG_BEACH)]

    summary = ingestion_service.ingest_events(object(), [near, far], shipments)

    assert saved_events == [("TEST-0001", {"origin": "test"}), ("FAR", {})]
    assert saved_links == ["SHP-0001"]
    assert summary.events_ingested == 2
    assert summary.links_created == 1
    assert summary.matched_shipments == ["SHP-0001"]
