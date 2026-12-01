"""Enrutador del chat: decide qué capa atiende cada mensaje antes de gastar tokens en tools.

- operations: tool loop con datos de la empresa (`operations_chat`).
- general: conocimiento de logística sin tools (`general_chat`), más barato.
- off_topic: respuesta fija, sin otra llamada al modelo.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from cargosentinel.contracts.routing import RouteDecision
from cargosentinel.contracts.structured_output import StructuredOutputError, generate_structured
from cargosentinel.core.llm_client import LLMClient, LLMResponse
from cargosentinel.core.prompts import PromptKit

logger = logging.getLogger(__name__)

PROMPT_NAME = "chat_router"
CONTEXT_MESSAGES = 4
CONTEXT_CHARS = 300
OFF_TOPIC_REPLY = (
    "Solo puedo ayudarte con la operación logística: embarques, órdenes, clientes, "
    "productos y riesgos externos (clima, sismos). ¿Hay algo de eso que quieras revisar?"
)
FALLBACK_DECISION = RouteDecision(
    reason="Clasificación inválida; se usa la ruta operativa.", route="operations"
)


@dataclass(frozen=True)
class Routing:
    decision: RouteDecision
    response: LLMResponse | None


def route_message(
    client: LLMClient, prompts: PromptKit, message: str, history: list[dict[str, str]]
) -> Routing:
    """Clasifica el mensaje. Si el JSON no es válido, cae a `operations`, que también
    rechaza temas ajenos; los errores del proveedor se propagan."""
    prompt = prompts.get(PROMPT_NAME)
    context = [
        {"role": m["role"], "content": m["content"][:CONTEXT_CHARS]}
        for m in history[-CONTEXT_MESSAGES:]
    ]
    try:
        result = generate_structured(
            client,
            prompt.render(message=message, context=context),
            RouteDecision,
            max_repairs=1,
            log_extra={"prompt_name": prompt.name, "prompt_version": prompt.version},
            **prompt.model_params,
        )
    except StructuredOutputError:
        logger.warning("El enrutador no devolvió una decisión válida", exc_info=True)
        return Routing(decision=FALLBACK_DECISION, response=None)
    return Routing(decision=result.value, response=result.response)
