"""Bitácora de eventos de seguridad.

`SecurityAuditor.record` nunca lanza: si la base falla, el evento cae al log para que un
problema de auditoría no tumbe la petición ni oculte el bloqueo. Los `details` se
redactan antes de persistir; nunca se guardan prompts ni respuestas completas.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, Protocol

from sqlalchemy.orm import Session

from cargosentinel.security.contracts import SecurityEvent, SecurityEventType, SecurityOutcome
from cargosentinel.security.output_guardrail import redact_value

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RequestContext:
    request_id: str | None = None
    actor: str = "system"
    origin: str = "internal"


_CONTEXT: ContextVar[RequestContext] = ContextVar("security_request_context")


def current_context() -> RequestContext:
    return _CONTEXT.get(RequestContext())


@contextmanager
def bind_context(**changes: Any) -> Iterator[RequestContext]:
    context = replace(current_context(), **changes)
    token = _CONTEXT.set(context)
    try:
        yield context
    finally:
        _CONTEXT.reset(token)


class AuditSink(Protocol):
    def write(self, event: SecurityEvent) -> None: ...


class LoggingAuditSink:
    def write(self, event: SecurityEvent) -> None:
        logger.warning("security_event %s", event.model_dump_json())


class InMemoryAuditSink:
    def __init__(self) -> None:
        self.events: list[SecurityEvent] = []

    def write(self, event: SecurityEvent) -> None:
        self.events.append(event)


class DatabaseAuditSink:
    """Escribe cada evento en su propia transacción: el bloqueo queda registrado aunque la
    operación de negocio que lo disparó haga rollback."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    def write(self, event: SecurityEvent) -> None:
        from cargosentinel.repositories.audit import insert_security_event

        with self._session_factory() as session, session.begin():
            insert_security_event(session, event)


class SecurityAuditor:
    def __init__(self, sink: AuditSink | None = None, fallback: AuditSink | None = None) -> None:
        self.sink = sink or LoggingAuditSink()
        self.fallback = fallback or LoggingAuditSink()

    def record(
        self,
        event_type: SecurityEventType,
        outcome: SecurityOutcome,
        *,
        action: str,
        origin: str | None = None,
        actor: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> SecurityEvent:
        context = current_context()
        event = SecurityEvent(
            event_type=event_type,
            action=action[:128],
            outcome=outcome,
            actor=(actor or context.actor)[:128],
            origin=(origin or context.origin)[:128],
            request_id=context.request_id,
            details=redact_value(details or {}),
        )
        try:
            self.sink.write(event)
        except Exception:
            logger.exception("No se pudo persistir el evento de seguridad")
            self.fallback.write(event)
        return event
