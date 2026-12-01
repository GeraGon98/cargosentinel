"""Re-ranking de candidatos con el LLM (salida estructurada).

`Reranker` es la interfaz: un cross-encoder como `bge-reranker-v2-m3` puede sustituir a
`LLMReranker` sin tocar el retriever.
"""

from __future__ import annotations

import logging
from typing import Protocol

from pydantic import BaseModel, Field

from cargosentinel.contracts.structured_output import StructuredOutputError, generate_structured
from cargosentinel.core.errors import AllProvidersFailedError
from cargosentinel.core.llm_client import LLMClient
from cargosentinel.core.prompts import PromptKit
from cargosentinel.knowledge.store import Hit
from cargosentinel.security.context import wrap_untrusted

logger = logging.getLogger(__name__)
PROMPT_NAME = "rerank"
SNIPPET_CHARS = 600


class Reranker(Protocol):
    def rerank(self, question: str, hits: list[Hit], k: int) -> list[Hit]: ...


class RelevanceScore(BaseModel):
    id: int
    score: int = Field(ge=0, le=3)


class RerankResult(BaseModel):
    scores: list[RelevanceScore]


def order_by_scores(hits: list[Hit], scores: dict[int, int], k: int) -> list[Hit]:
    """Mayor puntaje primero; los empates conservan el orden de la búsqueda."""
    ranked = sorted(range(len(hits)), key=lambda i: (-scores.get(i + 1, 0), i))
    return [hits[i].with_score(float(scores.get(i + 1, 0))) for i in ranked[:k]]


class LLMReranker:
    def __init__(self, client: LLMClient, prompts: PromptKit | None = None) -> None:
        self.client = client
        self.prompts = prompts or PromptKit()

    def rerank(self, question: str, hits: list[Hit], k: int) -> list[Hit]:
        if len(hits) <= 1:
            return hits[:k]
        prompt = self.prompts.get(PROMPT_NAME)
        candidates = "\n\n".join(
            f"[{n}] {hit.citation}\n{hit.text[:SNIPPET_CHARS]}"
            for n, hit in enumerate(hits, start=1)
        )
        try:
            result = generate_structured(
                self.client,
                prompt.render(
                    question=question, candidates=wrap_untrusted(candidates, source="candidates")
                ),
                RerankResult,
                max_repairs=1,
                log_extra={"prompt_name": prompt.name, "prompt_version": prompt.version},
                **prompt.model_params,
            )
        except (StructuredOutputError, AllProvidersFailedError):
            logger.warning("El re-ranking falló; se conserva el orden original", exc_info=True)
            return hits[:k]
        return order_by_scores(hits, {s.id: s.score for s in result.value.scores}, k)
