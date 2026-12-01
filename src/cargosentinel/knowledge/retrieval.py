"""Retriever de documentos: vectorial, léxico o híbrido, con reescritura y re-ranking opcionales.

Es la única puerta a `chunks` para la tool `search_documents`, la CLI y las evaluaciones,
así que lo que se mide es exactamente lo que usa el agente.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from sqlalchemy.orm import Session

from cargosentinel.knowledge.embeddings import EmbeddingProvider
from cargosentinel.knowledge.hybrid import rrf
from cargosentinel.knowledge.lexical import lexical_search
from cargosentinel.knowledge.rerank import Reranker
from cargosentinel.knowledge.store import Hit, vector_search

SearchMode = Literal["vector", "lexical", "hybrid"]
SEARCH_MODES: tuple[str, ...] = ("vector", "lexical", "hybrid")
CANDIDATES = 20
# Cada candidato cuesta ~600 caracteres en el prompt del reranker.
RERANK_CANDIDATES = 12


class DocumentRetriever:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        embedder: EmbeddingProvider | Callable[[], EmbeddingProvider],
        *,
        reranker: Reranker | None = None,
        rewriter: Callable[[str], str] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self._embedder = embedder
        self.reranker = reranker
        self.rewriter = rewriter

    @property
    def embedder(self) -> EmbeddingProvider:
        if callable(self._embedder) and not hasattr(self._embedder, "embed_query"):
            self._embedder = self._embedder()
        return self._embedder

    def search(
        self,
        query: str,
        *,
        k: int = 5,
        mode: SearchMode = "hybrid",
        doc_type: str | None = None,
        rerank: bool = False,
        rewrite: bool = False,
    ) -> list[Hit]:
        search_query = self.rewriter(query) if rewrite and self.rewriter else query
        use_reranker = rerank and self.reranker is not None
        pool = max(k, CANDIDATES) if use_reranker or mode == "hybrid" else k
        with self.session_factory() as session:
            rankings = []
            if mode in ("vector", "hybrid"):
                vector = self.embedder.embed_query(search_query)
                rankings.append(vector_search(session, vector, k=pool, doc_type=doc_type))
            if mode in ("lexical", "hybrid"):
                rankings.append(lexical_search(session, search_query, k=pool, doc_type=doc_type))
        hits = rrf(rankings) if mode == "hybrid" else rankings[0]
        if use_reranker:
            return self.reranker.rerank(query, hits[:RERANK_CANDIDATES], k)
        return hits[:k]
