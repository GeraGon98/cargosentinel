"""Contratos del firewall: hallazgos, decisiones, eventos de auditoría y aprobaciones."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RiskTier = Literal["read", "generate", "mutate"]
SecurityEventType = Literal[
    "prompt_injection",
    "output_redacted",
    "output_blocked",
    "sql_violation",
    "tool_schema_violation",
    "tool_approval_requested",
    "tool_call_executed",
    "tool_call_failed",
]
SecurityOutcome = Literal["blocked", "redacted", "pending_approval", "allowed", "error"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Finding(_Strict):
    rule: str
    category: str


class GuardDecision(_Strict):
    allowed: bool
    findings: tuple[Finding, ...] = ()

    @property
    def rules(self) -> list[str]:
        return sorted({finding.rule for finding in self.findings})


class SanitizedOutput(_Strict):
    text: str
    blocked: bool = False
    redactions: dict[str, int] = Field(default_factory=dict)

    @property
    def changed(self) -> bool:
        return self.blocked or bool(self.redactions)


class ApprovalRequest(_Strict):
    """Mutación validada que espera a una persona. Nunca se ejecuta desde el firewall."""

    tool: str
    arguments: dict[str, Any]
    arguments_sha256: str
    requested_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SecurityEvent(_Strict):
    event_type: SecurityEventType
    action: str = Field(min_length=1, max_length=128)
    outcome: SecurityOutcome
    actor: str = Field(min_length=1, max_length=128)
    origin: str = Field(min_length=1, max_length=128)
    request_id: str | None = Field(default=None, max_length=64)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    details: dict[str, Any] = Field(default_factory=dict)
