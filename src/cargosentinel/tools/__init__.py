"""Handlers de herramientas reutilizables por MCP y workflows."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.orm import Session

from cargosentinel.contracts.tools import ToolSpec
from cargosentinel.tools.knowledge import KnowledgeDeps, build_knowledge_tools, default_deps
from cargosentinel.tools.memory import build_memory_tools
from cargosentinel.tools.operations import build_operations_tools
from cargosentinel.tools.risk_actions import build_risk_action_tools
from cargosentinel.tools.shipments import GetShipmentArgs, build_get_shipment_tool


def build_tools(
    session_factory: Callable[[], Session], knowledge: KnowledgeDeps | None = None
) -> list[ToolSpec]:
    """Todas las herramientas, con sus tres niveles de riesgo (read, generate, mutate)."""
    knowledge = knowledge or default_deps()
    return [
        build_get_shipment_tool(session_factory),
        *build_operations_tools(session_factory),
        *build_risk_action_tools(session_factory),
        *build_knowledge_tools(session_factory, knowledge),
        *build_memory_tools(session_factory, knowledge.embedder),
    ]


def build_read_only_tools(
    session_factory: Callable[[], Session], knowledge: KnowledgeDeps | None = None
) -> list[ToolSpec]:
    return [spec for spec in build_tools(session_factory, knowledge) if spec.risk == "read"]


__all__ = [
    "GetShipmentArgs",
    "KnowledgeDeps",
    "build_get_shipment_tool",
    "build_knowledge_tools",
    "build_memory_tools",
    "build_operations_tools",
    "build_read_only_tools",
    "build_risk_action_tools",
    "build_tools",
]
