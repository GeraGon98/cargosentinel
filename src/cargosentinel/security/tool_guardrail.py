"""Validación de llamadas a herramientas antes de ejecutarlas (Excessive Agency).

Orden: esquema Pydantic -> argumentos inesperados (mutaciones) -> inyección en strings ->
nivel de riesgo. Una mutación válida solo produce una `ApprovalRequest`; ejecutarla es
responsabilidad del flujo de aprobación humana, nunca de este módulo.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ValidationError

from cargosentinel.security.contracts import ApprovalRequest
from cargosentinel.security.input_guardrail import inspect_many

if TYPE_CHECKING:
    from cargosentinel.contracts.tools import ToolSpec

ToolCheckStatus = Literal["allowed", "rejected", "pending_approval"]


@dataclass(frozen=True)
class ToolCheck:
    status: ToolCheckStatus
    args: BaseModel | None = None
    error: str | None = None
    rules: tuple[str, ...] = ()
    approval: ApprovalRequest | None = None


def describe_validation_error(error: ValidationError) -> str:
    parts = []
    for err in error.errors():
        where = ".".join(str(p) for p in err["loc"])
        parts.append(f"{where}: {err['msg']}" if where else err["msg"])
    return "; ".join(parts)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _unexpected_keys(spec: ToolSpec, arguments: str) -> list[str]:
    try:
        raw = json.loads(arguments or "{}")
    except ValueError:
        return []
    if not isinstance(raw, dict):
        return []
    known = set()
    for name, field in spec.args_model.model_fields.items():
        known.update({name, field.alias} - {None})
    return sorted(set(raw) - known)


def check_tool_call(spec: ToolSpec, arguments: str) -> ToolCheck:
    try:
        args = spec.args_model.model_validate_json(arguments or "{}")
    except ValidationError as error:
        return ToolCheck(
            "rejected",
            error=f"Argumentos inválidos: {describe_validation_error(error)}",
            rules=("schema_validation",),
        )

    if spec.risk == "mutate" and (unexpected := _unexpected_keys(spec, arguments)):
        return ToolCheck(
            "rejected",
            error=f"Argumentos inválidos: campos no permitidos {', '.join(unexpected)}",
            rules=("unexpected_arguments",),
        )

    dumped = args.model_dump(mode="json")
    decision = inspect_many(list(_strings(dumped)))
    if not decision.allowed:
        return ToolCheck(
            "rejected",
            error="Argumentos bloqueados por la política de seguridad.",
            rules=tuple(decision.rules),
        )

    if spec.risk == "mutate":
        canonical = json.dumps(dumped, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        approval = ApprovalRequest(
            tool=spec.name,
            arguments=dumped,
            arguments_sha256=hashlib.sha256(f"{spec.name}:{canonical}".encode()).hexdigest(),
        )
        return ToolCheck("pending_approval", args=args, approval=approval)
    return ToolCheck("allowed", args=args)
