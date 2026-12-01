"""Validación AST de SQL generado por el modelo (Text-to-SQL): solo lecturas acotadas.

Se analiza el árbol con sqlglot, no con regex: `WITH d AS (DELETE ... RETURNING *) SELECT`
o `SELECT ... INTO` parecen lecturas en texto y no lo son. Esta capa no sustituye los
permisos de la base: el SQL validado debe correr con un rol de solo lectura y dentro de
una transacción `READ ONLY` (ver `repositories.readonly_sql`).
"""

from __future__ import annotations

from collections.abc import Iterable

import sqlglot
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError

DIALECT = "postgres"
DEFAULT_MAX_ROWS = 200
MAX_SQL_CHARS = 5_000

OPERATIONAL_TABLES = frozenset(
    {
        "locations",
        "carriers",
        "customers",
        "products",
        "routes",
        "orders",
        "order_items",
        "shipments",
        "shipment_allocations",
        "external_events",
        "event_shipment_links",
    }
)

_FORBIDDEN_NODE_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Create",
    "Drop",
    "Alter",
    "AlterTable",
    "TruncateTable",
    "Command",
    "Into",
    "Lock",
    "Set",
    "Copy",
    "Grant",
    "Revoke",
    "Transaction",
    "Commit",
    "Rollback",
)
_FORBIDDEN_NODES = tuple(getattr(exp, name) for name in _FORBIDDEN_NODE_NAMES if hasattr(exp, name))
_FORBIDDEN_FUNCTIONS = frozenset(
    {
        "pg_sleep",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "pg_reload_conf",
        "lo_import",
        "lo_export",
        "dblink",
        "dblink_exec",
        "set_config",
        "current_setting",
        "query_to_xml",
    }
)
_FORBIDDEN_SCHEMAS = frozenset({"pg_catalog", "information_schema"})
_READ_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)


class SQLGuardError(ValueError):
    def __init__(self, rule: str, message: str) -> None:
        super().__init__(message)
        self.rule = rule


def _function_name(node: exp.Func) -> str:
    return (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()


def validate_read_only_sql(
    sql: str,
    *,
    allowed_tables: Iterable[str] = OPERATIONAL_TABLES,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> str:
    """Devuelve el SQL canónico con `LIMIT` garantizado o lanza `SQLGuardError`."""
    if len(sql) > MAX_SQL_CHARS:
        raise SQLGuardError("sql_too_large", f"La consulta supera {MAX_SQL_CHARS} caracteres.")
    if "--" in sql or "/*" in sql:
        raise SQLGuardError("sql_comment", "No se permiten comentarios en la consulta.")
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except (ParseError, TokenError) as error:
        raise SQLGuardError("sql_parse_error", "La consulta no es SQL válido.") from error
    if len(statements) != 1:
        raise SQLGuardError("sql_multiple_statements", "Se permite exactamente una sentencia.")

    statement = statements[0]
    if not isinstance(statement, _READ_ROOTS):
        raise SQLGuardError("sql_not_select", "Solo se permiten consultas SELECT.")
    forbidden = next(statement.find_all(*_FORBIDDEN_NODES), None)
    if forbidden is not None:
        raise SQLGuardError(
            "sql_forbidden_operation",
            f"Operación no permitida: {type(forbidden).__name__.upper()}.",
        )
    for function in statement.find_all(exp.Func):
        if _function_name(function) in _FORBIDDEN_FUNCTIONS:
            raise SQLGuardError(
                "sql_forbidden_function", f"Función no permitida: {_function_name(function)}."
            )

    allowed = {table.lower() for table in allowed_tables}
    cte_names = {cte.alias_or_name.lower() for cte in statement.find_all(exp.CTE)}
    for table in statement.find_all(exp.Table):
        name, schema = table.name.lower(), table.db.lower()
        if not name:
            continue
        if schema in _FORBIDDEN_SCHEMAS or name.startswith("pg_"):
            raise SQLGuardError("sql_system_catalog", "No se permite consultar catálogos.")
        if name not in allowed and name not in cte_names:
            raise SQLGuardError("sql_table_not_allowed", f"Tabla no permitida: {name}.")

    if isinstance(statement, exp.Select):
        limit = statement.args.get("limit")
        value = limit.expression if limit is not None else None
        if not (isinstance(value, exp.Literal) and value.is_int and int(value.this) <= max_rows):
            statement = statement.limit(max_rows)
    else:
        statement = exp.select("*").from_(statement.subquery("q")).limit(max_rows)
    return statement.sql(dialect=DIALECT)


class ReadOnlySQLQuery(BaseModel):
    """Salida estructurada del agente Text-to-SQL; solo se construye si el SQL es seguro."""

    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=1, max_length=MAX_SQL_CHARS)
    rationale: str = Field(default="", max_length=500)

    @field_validator("sql")
    @classmethod
    def _read_only(cls, value: str) -> str:
        try:
            return validate_read_only_sql(value)
        except SQLGuardError as error:
            raise ValueError(f"{error.rule}: {error}") from error
