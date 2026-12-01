"""Tool `recall_memory`: recuerdos de largo plazo del actor de la petición.

El actor sale del contexto de seguridad (`X-Actor-Id` en la web, `CARGOSENTINEL_ACTOR` en
MCP), nunca de los argumentos: el modelo no puede pedir los recuerdos de otra persona.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from cargosentinel.contracts.knowledge_tools import RecallMemoryArgs
from cargosentinel.contracts.tools import ToolSpec, tool_error
from cargosentinel.core.errors import LLMConfigurationError, ProviderError
from cargosentinel.knowledge.embeddings import EmbeddingProvider
from cargosentinel.memory.memories import MemoryStore
from cargosentinel.security.audit import current_context

logger = logging.getLogger(__name__)


def build_memory_tools(
    session_factory: Callable[[], Session], embedder: Callable[[], EmbeddingProvider]
) -> list[ToolSpec]:
    store = MemoryStore(session_factory, embedder)

    def recall_memory(args: RecallMemoryArgs) -> dict:
        actor = current_context().actor
        try:
            hits = store.search(actor, args.query, k=args.k)
        except (LLMConfigurationError, ProviderError, SQLAlchemyError):
            logger.warning("recall_memory falló", exc_info=True)
            return tool_error("La memoria de largo plazo no está disponible.", "internal")
        return {
            "count": len(hits),
            "results": [
                {"text": hit.text, "kind": hit.kind, "updated_at": hit.updated_at.date()}
                for hit in hits
            ],
            **({"message": "No hay recuerdos relacionados."} if not hits else {}),
        }

    return [
        ToolSpec(
            name="recall_memory",
            description=(
                "Recuerdos de sesiones anteriores de esta persona: en qué trabaja, qué dejó "
                "pendiente, qué acordó y cómo prefiere las respuestas. Úsala cuando la "
                "pregunta habla en primera persona sobre el pasado ('¿qué quedé de revisar?', "
                "'lo de la semana pasada', 'mis clientes'). No contiene datos de la operación."
            ),
            args_model=RecallMemoryArgs,
            handler=recall_memory,
        ),
    ]
