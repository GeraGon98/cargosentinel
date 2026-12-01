"""Consolidación: el LLM extrae de la sesión lo que vale la pena recordar del actor.

Cada recuerdo propuesto es texto generado a partir de mensajes no confiables, así que antes
de guardarse pasa por el input guardrail (un recuerdo no puede ser una instrucción
inyectada que se reactive en otra sesión) y por el DLP (no se guardan correos, teléfonos ni
credenciales; si hay una llave privada, se descarta).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from cargosentinel.contracts.structured_output import generate_structured
from cargosentinel.core.llm_client import LLMClient
from cargosentinel.core.prompts import PromptKit
from cargosentinel.memory.memories import MemoryKind, MemoryStore
from cargosentinel.memory.session import SessionState, SessionStore
from cargosentinel.security.context import wrap_untrusted
from cargosentinel.security.gateway import SecurityGateway

PROMPT_NAME = "memory_consolidation"
CONSOLIDATE_EVERY = 6


class ExtractedMemory(BaseModel):
    text: str = Field(min_length=5, max_length=300, description="Una oración en tercera persona")
    kind: MemoryKind
    ttl_days: int | None = Field(default=None, ge=1, le=365)


class Consolidation(BaseModel):
    memories: list[ExtractedMemory] = Field(max_length=5)


@dataclass
class ConsolidationSummary:
    saved: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    rejected: int = 0


def needs_consolidation(state: SessionState, every: int = CONSOLIDATE_EVERY) -> bool:
    return len(state.turns) - state.consolidated >= every


def consolidate_session(
    client: LLMClient,
    prompts: PromptKit,
    sessions: SessionStore,
    memories: MemoryStore,
    gateway: SecurityGateway,
    state: SessionState,
) -> ConsolidationSummary:
    summary = ConsolidationSummary()
    pending = state.turns[state.consolidated :]
    if not pending:
        return summary
    prompt = prompts.get(PROMPT_NAME)
    transcript = "\n".join(f"{turn.role}: {turn.content}" for turn in pending)
    result = generate_structured(
        client,
        prompt.render(turns=wrap_untrusted(transcript, source="chat_turns")),
        Consolidation,
        max_repairs=1,
        log_extra={"prompt_name": prompt.name, "prompt_version": prompt.version},
        **prompt.model_params,
    )
    for memory in result.value.memories:
        screened = gateway.screen_untrusted(
            [memory.text], action="memory_consolidation", origin="memory"
        )
        sanitized = gateway.sanitize_output(memory.text, action="memory_consolidation")
        if not screened.allowed or sanitized.blocked:
            summary.rejected += 1
            continue
        memory_id, created = memories.add(
            state.actor,
            sanitized.text,
            memory.kind,
            session_id=state.id,
            ttl_days=memory.ttl_days,
        )
        (summary.saved if created else summary.updated).append(memory_id)
    sessions.mark_consolidated(state, len(state.turns))
    return summary
