import json

import pytest

from cargosentinel.contracts.risk import RiskAlert
from cargosentinel.contracts.structured_output import (
    StructuredOutputError,
    generate_structured,
    sanitize_schema,
)
from cargosentinel.services.event_matching import find_affected_shipments
from cargosentinel.services.risk_assessment import RiskAssessmentError, assess_risk
from tests.conftest import make_event, make_shipment
from tests.test_contracts import VALID

MESSAGES = [{"role": "system", "content": "Eres analista."}, {"role": "user", "content": "x"}]


def test_sanitize_schema_strips_unsupported_keywords_and_forces_required():
    schema = sanitize_schema(RiskAlert.model_json_schema())
    dumped = json.dumps(schema)
    for keyword in ("pattern", "maxLength", "maxItems", "minItems", "title"):
        assert f'"{keyword}"' not in dumped
    assert schema["required"] == list(RiskAlert.model_fields)
    assert schema["additionalProperties"] is False


def test_valid_first_answer(make_client):
    client, provider = make_client([json.dumps(VALID)])
    result = generate_structured(client, MESSAGES, RiskAlert)
    assert result.attempts == 1 and result.value.shipment_reference == "SHP-0001"
    _, params = provider.calls[0]
    assert params["response_format"]["type"] == "json_schema"


def test_repairs_invalid_answer_with_validation_feedback(make_client):
    invalid = json.dumps({**VALID, "requires_human_approval": False})
    client, provider = make_client([invalid, f"```json\n{json.dumps(VALID)}\n```"])

    result = generate_structured(client, MESSAGES, RiskAlert)

    assert result.attempts == 2
    repair_history, _ = provider.calls[1]
    assert repair_history[-2] == {"role": "assistant", "content": invalid}
    assert "requires_human_approval" in repair_history[-1]["content"]


def test_gives_up_after_max_repairs(make_client):
    client, provider = make_client(["no es json"] * 3)
    with pytest.raises(StructuredOutputError, match="3 intento"):
        generate_structured(client, MESSAGES, RiskAlert, max_repairs=2)
    assert len(provider.calls) == 3


def test_json_object_providers_get_the_schema_in_the_system(make_client):
    client, provider = make_client(
        [json.dumps(VALID)], supports_json_schema=False, supports_json_object=True
    )
    generate_structured(client, MESSAGES, RiskAlert)
    messages, params = provider.calls[0]
    assert params["response_format"] == {"type": "json_object"}
    assert "JSON Schema" in messages[0]["content"]


def test_assess_risk_end_to_end_with_fake_llm(make_client):
    event = make_event()
    (match,) = find_affected_shipments(event, [make_shipment()])
    client, provider = make_client([json.dumps(VALID)])

    result, prompt = assess_risk(client, event, match)

    assert result.value.risk_level == "high"
    assert prompt.name == "risk_assessment"
    sent_messages, params = provider.calls[0]
    assert params["temperature"] == 0
    assert "SHP-0001" in sent_messages[1]["content"]


def test_assess_risk_rejects_alert_about_another_shipment(make_client):
    event = make_event()
    (match,) = find_affected_shipments(event, [make_shipment()])
    client, _ = make_client([json.dumps({**VALID, "shipment_reference": "SHP-0002"})])
    with pytest.raises(RiskAssessmentError, match="SHP-0002"):
        assess_risk(client, event, match)
