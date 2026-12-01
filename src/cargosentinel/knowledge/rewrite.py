"""Reescritura de la pregunta antes de buscar: jerga y siglas a vocabulario de documento."""

from __future__ import annotations

import logging

from pydantic import BaseModel, Field

from cargosentinel.contracts.structured_output import StructuredOutputError, generate_structured
from cargosentinel.core.errors import AllProvidersFailedError
from cargosentinel.core.llm_client import LLMClient
from cargosentinel.core.prompts import PromptKit

logger = logging.getLogger(__name__)
PROMPT_NAME = "query_rewrite"


class QueryRewrite(BaseModel):
    reason: str = Field(max_length=200, description="Qué se expandió o aclaró.")
    query: str = Field(min_length=3, max_length=400)


class QueryRewriter:
    def __init__(self, client: LLMClient, prompts: PromptKit | None = None) -> None:
        self.client = client
        self.prompts = prompts or PromptKit()

    def __call__(self, question: str) -> str:
        """Si el modelo falla, se busca con la pregunta original."""
        prompt = self.prompts.get(PROMPT_NAME)
        try:
            result = generate_structured(
                self.client,
                prompt.render(question=question),
                QueryRewrite,
                max_repairs=1,
                log_extra={"prompt_name": prompt.name, "prompt_version": prompt.version},
                **prompt.model_params,
            )
        except (StructuredOutputError, AllProvidersFailedError):
            logger.warning("No se pudo reescribir la pregunta", exc_info=True)
            return question
        return result.value.query
