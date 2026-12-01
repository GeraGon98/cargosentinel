"""Memoria de corto plazo: la conversación de una sesión, guardada en el servidor.

Sin `session_id`, el historial lo manda el cliente (y puede falsificarlo). Con `session_id`,
los turnos viven en `chat_turns` y el cliente ya no decide qué recuerda el modelo. Cuando
el historial rebasa su presupuesto, el LLM resume los turnos viejos junto con el resumen
anterior (resumen recursivo); los últimos `RECENT_TURNS` siempre van completos. Los turnos
resumidos salen del prompt, no de la base.

Una sesión pertenece al actor que la creó: otro actor recibe `SessionAccessError`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cargosentinel.core.errors import AllProvidersFailedError
from cargosentinel.core.llm_client import LLMClient
from cargosentinel.core.prompts import PromptKit
from cargosentinel.repositories.models import ChatSession, ChatTurn
from cargosentinel.security.context import wrap_untrusted

logger = logging.getLogger(__name__)

SESSION_ID_PATTERN = r"^[A-Za-z0-9_-]{8,64}$"
_SESSION_ID = re.compile(SESSION_ID_PATTERN)
PROMPT_NAME = "session_summary"
HISTORY_BUDGET_TOKENS = 700
RECENT_TURNS = 4
SUMMARY_PREFIX = "[Resumen de la conversación previa]"

Role = Literal["user", "assistant"]


class SessionAccessError(PermissionError):
    """La sesión existe, pero es de otro actor."""


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


@dataclass
class Turn:
    role: Role
    content: str


@dataclass
class SessionState:
    id: str
    actor: str
    summary: str = ""
    summarized: int = 0
    consolidated: int = 0
    turns: list[Turn] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not _SESSION_ID.match(self.id):
            raise ValueError("session_id inválido: usa de 8 a 64 letras, números, - o _.")

    @property
    def unsummarized(self) -> list[Turn]:
        return self.turns[self.summarized :]


class SessionStore(Protocol):
    def load(self, session_id: str, actor: str) -> SessionState: ...

    def append(self, state: SessionState, turns: list[Turn]) -> None: ...

    def save_summary(self, state: SessionState) -> None: ...

    def mark_consolidated(self, state: SessionState, count: int) -> None: ...


class InMemorySessionStore:
    def __init__(self) -> None:
        self.sessions: dict[str, SessionState] = {}

    def load(self, session_id: str, actor: str) -> SessionState:
        state = self.sessions.setdefault(session_id, SessionState(session_id, actor))
        if state.actor != actor:
            raise SessionAccessError(session_id)
        return state

    def append(self, state: SessionState, turns: list[Turn]) -> None:
        state.turns.extend(turns)
        self.sessions[state.id] = state

    def save_summary(self, state: SessionState) -> None:
        self.sessions[state.id] = state

    def mark_consolidated(self, state: SessionState, count: int) -> None:
        state.consolidated = count


class DatabaseSessionStore:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self.session_factory = session_factory

    def load(self, session_id: str, actor: str) -> SessionState:
        with self.session_factory() as db:
            row = db.get(ChatSession, session_id)
            if row is None:
                return SessionState(session_id, actor)
            if row.actor != actor:
                raise SessionAccessError(session_id)
            turns = db.scalars(
                select(ChatTurn).where(ChatTurn.session_id == session_id).order_by(ChatTurn.ordinal)
            ).all()
            return SessionState(
                id=row.id,
                actor=row.actor,
                summary=row.summary,
                summarized=row.summarized_turns,
                consolidated=row.consolidated_turns,
                turns=[Turn(t.role, t.content) for t in turns],
            )

    def append(self, state: SessionState, turns: list[Turn]) -> None:
        with self.session_factory() as db, db.begin():
            row = db.get(ChatSession, state.id, with_for_update=True)
            if row is None:
                row = ChatSession(id=state.id, actor=state.actor, summary="")
                db.add(row)
                db.flush()
            elif row.actor != state.actor:
                raise SessionAccessError(state.id)
            start = db.scalar(
                select(func.count()).select_from(ChatTurn).where(ChatTurn.session_id == state.id)
            )
            db.add_all(
                ChatTurn(session_id=state.id, ordinal=start + i, role=t.role, content=t.content)
                for i, t in enumerate(turns)
            )
            row.updated_at = func.now()
        state.turns.extend(turns)

    def save_summary(self, state: SessionState) -> None:
        with self.session_factory() as db, db.begin():
            row = db.get(ChatSession, state.id)
            if row is None:
                return
            row.summary = state.summary
            row.summarized_turns = state.summarized
            row.updated_at = func.now()

    def mark_consolidated(self, state: SessionState, count: int) -> None:
        with self.session_factory() as db, db.begin():
            row = db.get(ChatSession, state.id)
            if row is not None:
                row.consolidated_turns = count
        state.consolidated = count


def _transcript(turns: list[Turn]) -> str:
    return "\n".join(f"{turn.role}: {turn.content}" for turn in turns)


def summarize(client: LLMClient, prompts: PromptKit, previous: str, turns: list[Turn]) -> str:
    prompt = prompts.get(PROMPT_NAME)
    response = client.generate(
        prompt.render(
            previous_summary=previous or "(sin resumen previo)",
            turns=wrap_untrusted(_transcript(turns), source="chat_turns"),
        ),
        log_extra={"prompt_name": prompt.name, "prompt_version": prompt.version},
        **prompt.model_params,
    )
    return response.text.strip()


def compact(
    client: LLMClient,
    prompts: PromptKit,
    store: SessionStore,
    state: SessionState,
    *,
    budget_tokens: int = HISTORY_BUDGET_TOKENS,
    recent: int = RECENT_TURNS,
) -> bool:
    """Resume los turnos viejos si el historial rebasa el presupuesto. Si el modelo falla, se
    conserva el historial completo y se reintenta en el siguiente turno."""
    pending = state.unsummarized[:-recent] if recent else state.unsummarized
    used = estimate_tokens(state.summary) + sum(
        estimate_tokens(t.content) for t in state.unsummarized
    )
    if not pending or used <= budget_tokens:
        return False
    try:
        state.summary = summarize(client, prompts, state.summary, pending)
    except AllProvidersFailedError:
        logger.warning("No se pudo resumir la sesión %s", state.id, exc_info=True)
        return False
    state.summarized += len(pending)
    store.save_summary(state)
    return True


def history_messages(state: SessionState) -> list[dict[str, str]]:
    messages = []
    if state.summary:
        messages.append({"role": "assistant", "content": f"{SUMMARY_PREFIX} {state.summary}"})
    messages.extend({"role": t.role, "content": t.content} for t in state.unsummarized)
    return messages
