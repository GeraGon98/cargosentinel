"""Respuesta con citas sobre los fragmentos recuperados (prompt `document_qa`).

El chat no usa este módulo: ahí el tool loop llama a `search_documents` y redacta. Sirve
para la CLI y para evaluar la generación aislada del agente.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from cargosentinel.core.llm_client import LLMClient, LLMResponse
from cargosentinel.core.prompts import PromptKit
from cargosentinel.knowledge.store import Hit
from cargosentinel.security.context import wrap_untrusted

PROMPT_NAME = "document_qa"
_CITATION = re.compile(r"\[(\d+)\]")


@dataclass
class RAGAnswer:
    text: str
    hits: list[Hit]
    response: LLMResponse | None
    cited: list[int] = field(default_factory=list)
    invalid_citations: list[int] = field(default_factory=list)


def format_context(hits: list[Hit]) -> str:
    blocks = [f"[{n}] {hit.citation}\n{hit.text}" for n, hit in enumerate(hits, start=1)]
    return wrap_untrusted("\n\n".join(blocks), source="documents")


def answer_question(
    client: LLMClient, prompts: PromptKit, question: str, hits: list[Hit]
) -> RAGAnswer:
    if not hits:
        return RAGAnswer("No encontré documentos relacionados con la pregunta.", [], None)
    prompt = prompts.get(PROMPT_NAME)
    response = client.generate(
        prompt.render(context=format_context(hits), question=question),
        log_extra={"prompt_name": prompt.name, "prompt_version": prompt.version},
        **prompt.model_params,
    )
    numbers = sorted({int(n) for n in _CITATION.findall(response.text)})
    return RAGAnswer(
        text=response.text,
        hits=hits,
        response=response,
        cited=[n for n in numbers if 1 <= n <= len(hits)],
        invalid_citations=[n for n in numbers if not 1 <= n <= len(hits)],
    )
