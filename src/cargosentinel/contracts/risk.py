"""Contratos del cruce evento-embarque y de la alerta de riesgo que produce el LLM."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from cargosentinel.contracts.shipments import ShipmentSummary

RiskLevel = Literal["low", "medium", "high", "critical"]
MatchMethod = Literal["location_rule", "entity_rule", "manual"]


class EventShipmentMatch(BaseModel):
    """Resultado del join determinista; el LLM lo recibe, no lo decide."""

    shipment: ShipmentSummary
    match_method: MatchMethod
    distance_km: float = Field(ge=0)
    confidence_score: float = Field(ge=0, le=1)
    rationale: str


class RiskAlert(BaseModel):
    """Salida estructurada del LLM. `rationale` va primero: el modelo justifica y luego decide."""

    rationale: str = Field(max_length=600)
    risk_level: RiskLevel
    shipment_reference: str = Field(pattern=r"^SHP-\d{4}$")
    summary: str = Field(max_length=280)
    recommended_actions: list[str] = Field(min_length=1, max_length=3)
    requires_human_approval: bool

    @model_validator(mode="after")
    def high_risk_needs_approval(self) -> RiskAlert:
        if self.risk_level in ("high", "critical") and not self.requires_human_approval:
            raise ValueError(
                "requires_human_approval debe ser true cuando risk_level es high o critical"
            )
        return self
