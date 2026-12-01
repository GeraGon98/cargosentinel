"""Persistencia de la bitácora de auditoría. Hace `flush`; quien abre la sesión confirma."""

from __future__ import annotations

from sqlalchemy.orm import Session

from cargosentinel.repositories.models import AuditLog
from cargosentinel.security.contracts import SecurityEvent


def insert_security_event(session: Session, event: SecurityEvent) -> AuditLog:
    row = AuditLog(
        category="security",
        event_type=event.event_type,
        action=event.action,
        outcome=event.outcome,
        actor=event.actor,
        origin=event.origin,
        request_id=event.request_id,
        details=event.model_dump(mode="json")["details"],
        occurred_at=event.occurred_at,
    )
    session.add(row)
    session.flush()
    return row
