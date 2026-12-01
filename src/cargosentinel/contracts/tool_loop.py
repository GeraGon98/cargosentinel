"""Ciclo de herramientas: el modelo pide, ejecutamos, devolvemos el resultado y repetimos."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from cargosentinel.contracts.tools import ToolSpec, execute_tool
from cargosentinel.core.llm_client import LLMClient, LLMResponse
from cargosentinel.security.gateway import SecurityGateway

MAX_ITERS = 5
# Cada vuelta reenvía todo el historial: resultados grandes agotan rápido los límites
# de tokens por minuto de los proveedores gratuitos.
MAX_TOOL_RESULT_CHARS = 8_000


class MaxIterationsError(RuntimeError):
    """El modelo siguió pidiendo herramientas después de `max_iters` vueltas."""

    def __init__(self, max_iters: int) -> None:
        super().__init__(
            f"El modelo siguió pidiendo herramientas después de {max_iters} iteraciones."
        )
        self.max_iters = max_iters


@dataclass(frozen=True)
class ToolInvocation:
    name: str
    arguments: str
    ok: bool


@dataclass
class ToolLoopResult:
    text: str
    response: LLMResponse
    invocations: list[ToolInvocation] = field(default_factory=list)
    total_latency_ms: float = 0.0


def _prune(value):
    """Quita `None`, listas y mapas vacíos: no aportan información y sí cuestan tokens."""
    if isinstance(value, dict):
        pruned = {k: _prune(v) for k, v in value.items()}
        return {k: v for k, v in pruned.items() if v is not None and v != [] and v != {}}
    if isinstance(value, list):
        return [_prune(item) for item in value]
    return value


def _tool_content(result: dict) -> str:
    content = json.dumps(_prune(result), ensure_ascii=False, separators=(",", ":"), default=str)
    if len(content) <= MAX_TOOL_RESULT_CHARS:
        return content
    return json.dumps(
        {"error": "Resultado demasiado grande; usa filtros más específicos o un límite menor."},
        ensure_ascii=False,
    )


def run_tool_loop(
    client: LLMClient,
    messages: list[dict],
    tools: list[ToolSpec],
    *,
    max_iters: int = MAX_ITERS,
    log_extra: dict | None = None,
    gateway: SecurityGateway | None = None,
    **params,
) -> ToolLoopResult:
    """Llama al modelo hasta que responda sin pedir herramientas. No modifica `messages`.

    Cada resultado de herramienta pasa por el gateway: se revisa en busca de inyección
    indirecta y se entrega aislado en `<untrusted_data>`.
    """
    gateway = gateway or SecurityGateway()
    history = list(messages)
    by_name = {tool.name: tool for tool in tools}
    definitions = [tool.to_openai() for tool in tools]
    invocations: list[ToolInvocation] = []
    total_latency_ms = 0.0

    for iteration in range(max_iters):
        extra = {**(log_extra or {}), "tool_iteration": iteration}
        response = client.generate(history, log_extra=extra, tools=definitions, **params)
        total_latency_ms += response.latency_ms
        if not response.tool_calls:
            return ToolLoopResult(response.text, response, invocations, total_latency_ms)
        history.append(response.as_message())
        for call in response.tool_calls:
            result = execute_tool(
                call.name,
                call.arguments,
                by_name,
                on_check=gateway.record_tool_check,
                on_result=gateway.record_tool_result,
            )
            invocations.append(ToolInvocation(call.name, call.arguments, "error" not in result))
            content = gateway.tool_result_for_model(call.name, _tool_content(result))
            history.append({"role": "tool", "tool_call_id": call.id, "content": content})

    raise MaxIterationsError(max_iters)
