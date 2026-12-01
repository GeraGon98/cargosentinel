"""Fachada del firewall: combina los guardrails puros con la bitácora de auditoría.

Es independiente de FastAPI, LangGraph y MCP: la API web, el tool loop, la ingesta y,
cuando existan, los nodos de LangGraph, el servidor MCP y Text-to-SQL deben pasar por
estos mismos métodos para que la política y la auditoría sean una sola.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from cargosentinel.security.audit import DatabaseAuditSink, SecurityAuditor
from cargosentinel.security.context import wrap_untrusted
from cargosentinel.security.contracts import GuardDecision, SanitizedOutput
from cargosentinel.security.input_guardrail import DEFAULT_MAX_CHARS, inspect_many
from cargosentinel.security.output_guardrail import DEFAULT_BLOCK_CATEGORIES, sanitize_output
from cargosentinel.security.sql_guardrail import SQLGuardError, validate_read_only_sql
from cargosentinel.security.tool_guardrail import ToolCheck

if TYPE_CHECKING:
    from cargosentinel.contracts.tools import ToolSpec

BLOCKED_TOOL_RESULT = json.dumps(
    {
        "error": (
            "El resultado contenía instrucciones no confiables y se bloqueó por la política "
            "de seguridad. Informa al usuario que esos datos requieren revisión manual."
        )
    },
    ensure_ascii=False,
)


def fingerprint(text: str) -> str:
    """Hash para correlacionar incidentes sin almacenar el contenido."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SecurityGateway:
    def __init__(
        self,
        auditor: SecurityAuditor | None = None,
        *,
        max_input_chars: int = DEFAULT_MAX_CHARS,
        block_categories: frozenset[str] = DEFAULT_BLOCK_CATEGORIES,
    ) -> None:
        self.auditor = auditor or SecurityAuditor()
        self.max_input_chars = max_input_chars
        self.block_categories = block_categories

    def screen_untrusted(
        self, texts: list[str | None], *, action: str, origin: str | None = None
    ) -> GuardDecision:
        """Input guardrail para texto de usuarios o fuentes externas. Audita los bloqueos."""
        decision = inspect_many(texts, max_chars=self.max_input_chars)
        if not decision.allowed:
            joined = "\n".join(text for text in texts if text)
            self.auditor.record(
                "prompt_injection",
                "blocked",
                action=action,
                origin=origin,
                details={
                    "rules": decision.rules,
                    "categories": sorted({f.category for f in decision.findings}),
                    "content_sha256": fingerprint(joined),
                    "content_chars": len(joined),
                },
            )
        return decision

    def tool_result_for_model(self, tool_name: str, content: str) -> str:
        """Defensa indirecta: revisa el resultado de una herramienta y lo aísla."""
        decision = self.screen_untrusted([content], action=f"tool_result:{tool_name}")
        body = content if decision.allowed else BLOCKED_TOOL_RESULT
        return wrap_untrusted(body, source=f"tool:{tool_name}")

    def record_tool_check(self, spec: ToolSpec, check: ToolCheck) -> None:
        action = f"tool_call:{spec.name}"
        if check.status == "rejected":
            event_type = (
                "prompt_injection"
                if not set(check.rules) & {"schema_validation", "unexpected_arguments"}
                else "tool_schema_violation"
            )
            self.auditor.record(
                event_type,
                "blocked",
                action=action,
                details={"risk": spec.risk, "rules": list(check.rules)},
            )
        elif check.status == "pending_approval" and check.approval is not None:
            self.auditor.record(
                "tool_approval_requested",
                "pending_approval",
                action=action,
                details={
                    "risk": spec.risk,
                    "arguments": check.approval.arguments,
                    "arguments_sha256": check.approval.arguments_sha256,
                },
            )

    def record_tool_result(
        self, spec: ToolSpec, check: ToolCheck, result: dict, duration_ms: float
    ) -> None:
        """Audita la ejecución o el fallo de una tool con un resumen, nunca el contenido.

        Los rechazos del guardrail y las solicitudes de aprobación ya los registra
        `record_tool_check`: así cada llamada deja exactamente un evento.
        """
        if check.status == "rejected" or result.get("status") == "pending_approval":
            return
        details = {
            "risk": spec.risk,
            "arguments": check.args.model_dump(mode="json") if check.args else {},
            "duration_ms": round(duration_ms, 1),
            "result_sha256": fingerprint(json.dumps(result, sort_keys=True, default=str)),
        }
        if "error" in result:
            self.auditor.record(
                "tool_call_failed",
                "error",
                action=f"tool_call:{spec.name}",
                details={**details, "code": result.get("code", "internal")},
            )
            return
        summary = {key: result[key] for key in ("status", "count", "rows") if key in result}
        self.auditor.record(
            "tool_call_executed",
            "allowed",
            action=f"tool_call:{spec.name}",
            details={**details, "summary": summary},
        )

    def validate_sql(self, sql: str, **kwargs) -> str:
        """Punto de entrada para Text-to-SQL: audita y relanza `SQLGuardError`."""
        try:
            return validate_read_only_sql(sql, **kwargs)
        except SQLGuardError as error:
            self.auditor.record(
                "sql_violation",
                "blocked",
                action="text_to_sql",
                details={"rule": error.rule, "sql_sha256": fingerprint(sql)},
            )
            raise

    def sanitize_output(self, text: str, *, action: str) -> SanitizedOutput:
        """Output guardrail (DLP) antes de entregar texto al cliente."""
        result = sanitize_output(text, block_categories=self.block_categories)
        if result.changed:
            self.auditor.record(
                "output_blocked" if result.blocked else "output_redacted",
                "blocked" if result.blocked else "redacted",
                action=action,
                details={"redactions": result.redactions},
            )
        return result


def build_database_gateway(session_factory: Callable[[], Session]) -> SecurityGateway:
    """Gateway que persiste su bitácora en `audit_log` (y cae al log si la base falla)."""
    return SecurityGateway(SecurityAuditor(DatabaseAuditSink(session_factory)))
