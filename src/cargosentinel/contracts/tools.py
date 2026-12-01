"""Contrato de una herramienta: qué recibe, cómo se describe al modelo y cómo se ejecuta."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel

from cargosentinel.contracts.operations_tools import ToolErrorCode, ToolErrorResult
from cargosentinel.contracts.structured_output import sanitize_schema
from cargosentinel.security.contracts import RiskTier
from cargosentinel.security.tool_guardrail import ToolCheck, check_tool_call

logger = logging.getLogger(__name__)

SCHEMA_RULES = frozenset({"schema_validation", "unexpected_arguments"})


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]
    handler: Callable[[BaseModel], dict]
    risk: RiskTier = "read"
    # Solo para `mutate`: valida contra el estado actual antes de pedir aprobación.
    # Devuelve un `tool_error` si la propuesta es imposible, o `None` si procede.
    preflight: Callable[[BaseModel], dict | None] | None = None

    def to_openai(self) -> dict:
        """Definición en el formato `tools` de la API compatible con OpenAI."""
        parameters = sanitize_schema(self.args_model.model_json_schema(), strict=False)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": parameters,
            },
        }


def tool_error(error: str, code: ToolErrorCode, **details) -> dict:
    return ToolErrorResult(error=error, code=code, details=details).model_dump(
        exclude_defaults=True
    )


def execute_tool(
    name: str,
    arguments: str,
    tools: dict[str, ToolSpec],
    *,
    on_check: Callable[[ToolSpec, ToolCheck], None] | None = None,
    on_result: Callable[[ToolSpec, ToolCheck, dict, float], None] | None = None,
) -> dict:
    """Valida los argumentos (JSON tal como llega del modelo) y ejecuta. Nunca lanza.

    Los errores se devuelven como `{"error": ..., "code": ...}` para que el modelo pueda
    explicarlos; los detalles internos se quedan en el log. Las herramientas `mutate` nunca
    se ejecutan aquí: devuelven una solicitud de aprobación humana.

    `on_check` recibe la decisión del guardrail y `on_result` el resultado final con su
    duración, para que cada llamada quede auditada.
    """
    started = time.perf_counter()
    spec = tools.get(name)
    if spec is None:
        return tool_error(f"La herramienta {name} no existe", "not_found")
    check = check_tool_call(spec, arguments)

    def finish(result: dict) -> dict:
        if "error" in result and "code" not in result:
            result = {**result, "code": "internal"}
        if on_result is not None:
            on_result(spec, check, result, (time.perf_counter() - started) * 1000)
        return result

    if check.status == "rejected":
        if on_check is not None:
            on_check(spec, check)
        code = "invalid_arguments" if set(check.rules) <= SCHEMA_RULES else "blocked"
        return finish(tool_error(check.error, code))

    if spec.preflight is not None:
        try:
            refused = spec.preflight(check.args)
        except Exception:
            logger.warning("La prevalidación de %s falló", name, exc_info=True)
            refused = tool_error(f"La herramienta {name} falló", "internal")
        if refused is not None:
            return finish(refused)

    if on_check is not None:
        on_check(spec, check)
    if check.status == "pending_approval":
        return finish(
            {
                "status": "pending_approval",
                "tool": name,
                "approval_id": check.approval.arguments_sha256[:16],
                "message": "La acción requiere aprobación humana y no se ejecutó.",
            }
        )
    try:
        return finish(spec.handler(check.args))
    except Exception:
        logger.warning("La herramienta %s falló", name, exc_info=True)
        return finish(tool_error(f"La herramienta {name} falló", "internal"))
