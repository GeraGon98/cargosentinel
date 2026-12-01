import pytest

from cargosentinel.services.event_matching import find_affected_shipments, haversine_km
from tests.conftest import LONG_BEACH, make_event, make_shipment


def test_haversine_one_degree_at_equator():
    assert haversine_km(0, 0, 0, 1) == pytest.approx(111.19, abs=0.01)


def test_only_active_shipments_near_the_event_are_linked():
    shipments = [
        make_shipment("SHP-0001"),
        make_shipment("SHP-0002", destination=LONG_BEACH),
        make_shipment("SHP-0003", status="delivered"),
        make_shipment("SHP-0004", destination=None),
    ]
    matches = find_affected_shipments(make_event(), shipments)

    assert [m.shipment.reference for m in matches] == ["SHP-0001"]
    match = matches[0]
    assert match.match_method == "location_rule"
    assert match.distance_km == pytest.approx(10.1, abs=0.1)
    assert 0 < match.confidence_score < 1
    assert "USHOU" in match.rationale


def test_radius_controls_the_join():
    shipments = [make_shipment()]
    assert find_affected_shipments(make_event(), shipments, radius_km=5) == []
    assert len(find_affected_shipments(make_event(), shipments, radius_km=50)) == 1


def test_matches_are_sorted_by_distance():
    far = make_event(lat=29.30, lon=-94.80)
    shipments = [make_shipment("SHP-0001"), make_shipment("SHP-0009", destination=(29.31, -94.79))]
    matches = find_affected_shipments(far, shipments)
    assert [m.shipment.reference for m in matches] == ["SHP-0009", "SHP-0001"]
