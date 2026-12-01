"""Servidor MCP de CargoSentinel: las herramientas read, generate y mutate, por stdio.

    uv run python -m cargosentinel.mcp_layer.server
    npx @modelcontextprotocol/inspector uv run python -m cargosentinel.mcp_layer.server

Cada tool delega en `execute_tool`, así que la validación de argumentos, la revisión de
inyección, los niveles de riesgo y la auditoría son los mismos que en el tool loop local.
Cada llamada queda en la bitácora con el actor de `CARGOSENTINEL_ACTOR` (una etiqueta de
trazabilidad, no una identidad verificada).

Nada de este módulo escribe en stdout: en stdio, stdout es el canal del protocolo.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
from collections.abc import Callable
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from cargosentinel.contracts.tools import ToolSpec, execute_tool
from cargosentinel.security.audit import bind_context
from cargosentinel.security.gateway import SecurityGateway

SERVER_NAME = "cargosentinel"
DEFAULT_ACTOR = "mcp-client"
ORIGIN = "mcp"


def annotations_for(spec: ToolSpec) -> ToolAnnotations:
    """Pistas para el cliente según el nivel de riesgo. La política real la aplica el server."""
    return ToolAnnotations(
        read_only_hint=spec.risk == "read",
        destructive_hint=spec.risk == "mutate",
        idempotent_hint=spec.risk == "read",
    )


def _signature(spec: ToolSpec) -> inspect.Signature:
    """Firma con los campos de `args_model` para que el SDK publique el mismo esquema."""
    parameters = [
        inspect.Parameter(
            name,
            inspect.Parameter.KEYWORD_ONLY,
            annotation=Annotated[field.annotation, field],
        )
        for name, field in spec.args_model.model_fields.items()
    ]
    return inspect.Signature(parameters, return_annotation=dict[str, Any])


def _make_handler(
    spec: ToolSpec, by_name: dict[str, ToolSpec], gateway: SecurityGateway, actor: str
) -> Callable[..., dict[str, Any]]:
    def handler(**arguments: Any) -> dict[str, Any]:
        with bind_context(actor=actor, origin=ORIGIN):
            result = execute_tool(
                spec.name,
                json.dumps(arguments, ensure_ascii=False, default=str),
                by_name,
                on_check=gateway.record_tool_check,
                on_result=gateway.record_tool_result,
            )
        if "error" in result:
            raise ToolError(json.dumps(result, ensure_ascii=False))
        return result

    handler.__name__ = spec.name
    handler.__doc__ = spec.description
    handler.__signature__ = _signature(spec)
    return handler


def build_server(
    tools: list[ToolSpec], gateway: SecurityGateway | None = None, *, actor: str = DEFAULT_ACTOR
) -> MCPServer:
    gateway = gateway or SecurityGateway()
    by_name = {spec.name: spec for spec in tools}
    server = MCPServer(SERVER_NAME)
    for spec in tools:
        server.add_tool(
            _make_handler(spec, by_name, gateway, actor),
            name=spec.name,
            description=spec.description,
            annotations=annotations_for(spec),
            structured_output=True,
        )
    return server


def main() -> None:
    from cargosentinel.core.config import get_settings
    from cargosentinel.repositories.db import make_engine, make_session_factory
    from cargosentinel.security.gateway import build_database_gateway
    from cargosentinel.tools import build_tools

    logging.basicConfig(level=logging.INFO)
    session_factory = make_session_factory(make_engine(get_settings().database_url))
    gateway = build_database_gateway(session_factory)
    actor = os.environ.get("CARGOSENTINEL_ACTOR") or DEFAULT_ACTOR
    build_server(build_tools(session_factory), gateway, actor=actor[:128]).run()


if __name__ == "__main__":
    main()
