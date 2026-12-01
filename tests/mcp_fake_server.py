"""Server MCP con tools falsas, para probar `MCPToolset` por stdio sin base de datos.

python -m tests.mcp_fake_server
"""

from __future__ import annotations

from cargosentinel.contracts.tools import ToolSpec
from cargosentinel.mcp_layer.server import build_server
from cargosentinel.security.audit import InMemoryAuditSink, SecurityAuditor
from cargosentinel.security.gateway import SecurityGateway
from cargosentinel.tools.operations import NoArgs, SearchShipmentsArgs
from cargosentinel.tools.shipments import GetShipmentArgs


def _get_shipment(args: GetShipmentArgs) -> dict:
    if args.reference == "SHP-9999":
        return {"error": f"No existe el embarque {args.reference}"}
    return {"reference": args.reference, "status": "in_transit"}


SPECS = [
    ToolSpec("get_shipment", "Detalle de un embarque.", GetShipmentArgs, _get_shipment),
    ToolSpec(
        "search_shipments",
        "Busca embarques.",
        SearchShipmentsArgs,
        lambda args: {"count": 0, "filters": args.model_dump(mode="json")},
    ),
    ToolSpec("get_operations_overview", "Foto general.", NoArgs, lambda _: {"orders": 3}),
]


if __name__ == "__main__":
    build_server(SPECS, SecurityGateway(SecurityAuditor(InMemoryAuditSink()))).run()
