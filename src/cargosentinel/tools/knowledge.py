"""Tools de solo lectura sobre la capa de conocimiento: documentos internos y grafo operativo.

El embedder y el cliente LLM se construyen la primera vez que se usan, no al registrar las
tools: así el servidor MCP arranca aunque falte la llave de embeddings y los tests no
necesitan configuración.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from cargosentinel.contracts.knowledge_tools import QueryNetworkGraphArgs, SearchDocumentsArgs
from cargosentinel.contracts.tools import ToolSpec, tool_error
from cargosentinel.core.config import get_settings
from cargosentinel.core.errors import LLMConfigurationError, ProviderError
from cargosentinel.core.llm_client import LLMClient, build_llm_client
from cargosentinel.knowledge.embeddings import EmbeddingProvider, make_embedder
from cargosentinel.knowledge.graph_search import GraphIndex
from cargosentinel.knowledge.rerank import LLMReranker
from cargosentinel.knowledge.retrieval import DocumentRetriever
from cargosentinel.knowledge.store import Hit

logger = logging.getLogger(__name__)
SessionFactory = Callable[[], Session]
MAX_SNIPPET_CHARS = 1_000


@dataclass(frozen=True)
class KnowledgeDeps:
    embedder: Callable[[], EmbeddingProvider]
    client: Callable[[], LLMClient | None]
    graph_path: Callable[[], Path]


def default_deps() -> KnowledgeDeps:
    @cache
    def embedder() -> EmbeddingProvider:
        return make_embedder(get_settings())

    @cache
    def client() -> LLMClient | None:
        try:
            return build_llm_client(get_settings())
        except LLMConfigurationError:
            logger.warning("Sin cliente LLM: el re-ranking queda desactivado")
            return None

    return KnowledgeDeps(embedder, client, lambda: get_settings().graph_path)


def hit_result(hit: Hit) -> dict:
    return {
        "citation": hit.citation,
        "title": hit.title,
        "doc_type": hit.doc_type,
        "text": hit.text[:MAX_SNIPPET_CHARS],
    }


class GraphCache:
    """Carga `var/graph.json` la primera vez y lo recarga si `build_graph` lo regeneró."""

    def __init__(self, path: Callable[[], Path]) -> None:
        self._path = path
        self._index: GraphIndex | None = None
        self._mtime: float | None = None

    def get(self) -> GraphIndex | None:
        path = self._path()
        if not path.exists():
            return None
        mtime = path.stat().st_mtime
        if self._index is None or mtime != self._mtime:
            self._index, self._mtime = GraphIndex.load(path), mtime
        return self._index


def build_knowledge_tools(
    session_factory: SessionFactory, deps: KnowledgeDeps | None = None
) -> list[ToolSpec]:
    deps = deps or default_deps()
    graphs = GraphCache(deps.graph_path)

    def search_documents(args: SearchDocumentsArgs) -> dict:
        client = deps.client() if args.rerank else None
        retriever = DocumentRetriever(
            session_factory,
            deps.embedder,
            reranker=LLMReranker(client) if client else None,
        )
        try:
            hits = retriever.search(
                args.query, k=args.k, mode=args.mode, doc_type=args.doc_type, rerank=args.rerank
            )
        except (LLMConfigurationError, ProviderError, SQLAlchemyError):
            logger.warning("search_documents falló", exc_info=True)
            return tool_error(
                "El índice de documentos no está disponible; corre la ingesta de documentos.",
                "internal",
            )
        return {
            "count": len(hits),
            "results": [hit_result(hit) for hit in hits],
            **({"message": "Ningún documento coincide con la búsqueda."} if not hits else {}),
        }

    def query_network_graph(args: QueryNetworkGraphArgs) -> dict:
        index = graphs.get()
        if index is None:
            return tool_error(
                "El grafo no está construido; corre `python -m cargosentinel.cli.build_graph`.",
                "internal",
            )
        answer = index.answer(args.question, entity=args.entity, hops=args.hops, k=args.k)
        if not answer.seeds:
            return tool_error(
                "No reconocí ninguna entidad (SHP-, ORD-, CUS-, SKU-, puerto o transportista); "
                "usa search_documents para preguntas sin entidad.",
                "not_found",
            )
        return {
            "seeds": answer.seeds,
            "related": answer.related,
            "paths": [" → ".join(path) for path in answer.paths],
            "count": len(answer.hits),
            "results": [hit_result(hit) for hit in answer.hits],
        }

    return [
        ToolSpec(
            name="search_documents",
            description=(
                "Busca en los documentos internos de la empresa: políticas (cadena de frío, "
                "materiales peligrosos, carga frágil, notificación, escalamiento, "
                "aprobaciones), niveles de servicio (SLA y compensación), runbooks (huracán, "
                "cierre de puerto, sismo, desvío, aduana) y contratos con transportistas "
                "(penalizaciones, tiempos de respuesta, fuerza mayor). Úsala para preguntas de "
                "'qué dice la política', '¿qué hago si...?' o 'cuánto se penaliza'. Cita cada "
                "dato con su `citation` entre corchetes."
            ),
            args_model=SearchDocumentsArgs,
            handler=search_documents,
        ),
        ToolSpec(
            name="query_network_graph",
            description=(
                "Recorre el grafo de la operación (embarques, órdenes, clientes, productos, "
                "rutas, puertos, transportistas, alertas y documentos que los mencionan). Úsala "
                "cuando la pregunta nombra una entidad y pide un dato de otra que no nombra: "
                "'¿qué penalización aplica al transportista de SHP-0001?', '¿qué nivel de "
                "servicio tiene el cliente de ORD-1002?', '¿qué embarques se afectan si cierra "
                "SGSIN?'. Devuelve las entidades relacionadas, el camino y los fragmentos "
                "citables."
            ),
            args_model=QueryNetworkGraphArgs,
            handler=query_network_graph,
        ),
    ]
