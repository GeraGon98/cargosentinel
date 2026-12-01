"""Contratos de las tools operativas por nivel de riesgo: lectura, generación y mutación.

Los argumentos rechazan campos inesperados: un modelo que inventa parámetros recibe un
error en vez de que se ignoren en silencio.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cargosentinel.contracts.events import Severity

ToolErrorCode = Literal["invalid_arguments", "not_found", "conflict", "blocked", "internal"]
RiskReason = Literal["external_alert", "delay", "open_incident"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolErrorResult(_Strict):
    error: str
    code: ToolErrorCode
    details: dict[str, Any] = Field(default_factory=dict)


class GetShipmentsAtRiskArgs(_Strict):
    min_severity: Severity = Field(
        default="low", description="Severidad mínima de alertas e incidentes"
    )
    destination: str | None = Field(
        default=None, max_length=80, description="Código, nombre parcial o país del destino"
    )
    include_incidents: bool = Field(
        default=True, description="false para ignorar incidentes operativos abiertos"
    )
    limit: int = Field(default=10, ge=1, le=25)


class ShipmentAtRisk(_Strict):
    reference: str
    destination: str
    eta: datetime | None
    risk_level: Severity
    reasons: list[RiskReason] = Field(min_length=1)
    cargo_value_usd: float


class ShipmentsAtRiskResult(_Strict):
    count: int
    items: list[ShipmentAtRisk]


class GenerateDelayReportArgs(_Strict):
    group_by: Literal["carrier", "destination", "customer"] = "carrier"
    since_days: int = Field(default=30, ge=1, le=90, description="Ventana de ETA en días")
    format: Literal["csv"] = "csv"


class ReportResult(_Strict):
    report_id: str
    path: str
    rows: int
    sha256: str
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ProposeRerouteArgs(_Strict):
    shipment_reference: str = Field(pattern=r"^SHP-\d{4}$", description="p. ej. SHP-0001")
    new_destination_code: str = Field(pattern=r"^[A-Z]{5}$", description="UN/LOCODE, p. ej. USLGB")
    reason: str = Field(min_length=10, max_length=300)
