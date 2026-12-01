"""Ejecución de SQL ya validado por `security.sql_guardrail`, con defensa en profundidad.

La transacción `READ ONLY` y el `statement_timeout` aplican aunque el validador tuviera
un hueco. En producción, además, la sesión debe usar un rol PostgreSQL sin privilegios
de escritura (`GRANT SELECT` sobre las tablas operativas y nada más).
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

DEFAULT_TIMEOUT_MS = 5_000


def execute_read_only(
    session: Session, validated_sql: str, *, timeout_ms: int = DEFAULT_TIMEOUT_MS
) -> list[dict]:
    with session.begin():
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
        rows = session.connection().exec_driver_sql(validated_sql).mappings().all()
    return [dict(row) for row in rows]
