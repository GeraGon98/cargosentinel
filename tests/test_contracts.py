import pytest
from pydantic import ValidationError

from cargosentinel.contracts.risk import RiskAlert

VALID = {
    "rationale": "El huracán cerrará el puerto de destino antes de la llegada estimada.",
    "risk_level": "high",
    "shipment_reference": "SHP-0001",
    "summary": "Retraso probable de SHP-0001 por cierre del Port of Houston.",
    "recommended_actions": ["Evaluar desvío a un puerto alterno"],
    "requires_human_approval": True,
}


def alert(**overrides) -> RiskAlert:
    return RiskAlert.model_validate({**VALID, **overrides})


def test_valid_alert():
    assert alert().risk_level == "high"


@pytest.mark.parametrize("level", ["high", "critical"])
def test_high_risk_requires_human_approval(level):
    with pytest.raises(ValidationError, match="requires_human_approval"):
        alert(risk_level=level, requires_human_approval=False)


def test_low_risk_may_skip_approval():
    assert alert(risk_level="low", requires_human_approval=False).requires_human_approval is False


@pytest.mark.parametrize(
    "overrides",
    [
        {"summary": "x" * 281},
        {"recommended_actions": []},
        {"recommended_actions": ["a", "b", "c", "d"]},
        {"shipment_reference": "ABC-1"},
        {"risk_level": "severe"},
    ],
)
def test_contract_rejects_invalid_fields(overrides):
    with pytest.raises(ValidationError):
        alert(**overrides)
