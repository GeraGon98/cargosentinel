"""Cliente MCP externo: valida el server de CargoSentinel usando solo el SDK oficial.

    uv run python scripts/mcp_smoke_client.py
    uv run python scripts/mcp_smoke_client.py --command python --arg=-m \
        --arg=cargosentinel.mcp_layer.server

No importa `cargosentinel`: habla con el server como lo haría Cursor o Claude Desktop.
Sale con código 1 ante cualquier discrepancia.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import anyio
from mcp import Client, StdioServerParameters, stdio_client
from mcp.types import CallToolResult, TextContent

EXPECTED_TOOLS = {"get_shipments_at_risk", "generate_delay_report", "propose_reroute"}


class SmokeError(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeError(message)


def payload(result: CallToolResult) -> dict:
    if isinstance(result.structured_content, dict):
        return result.structured_content
    text = "".join(block.text for block in result.content if isinstance(block, TextContent))
    return json.loads(text[text.find("{") :]) if "{" in text else {"error": text}


async def smoke(params: StdioServerParameters, cwd: Path) -> None:
    async with Client(stdio_client(params)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        check(EXPECTED_TOOLS <= set(tools), f"Faltan tools: {EXPECTED_TOOLS - set(tools)}")
        print(f"tools/list: {len(tools)} tools")

        at_risk = payload(await client.call_tool("get_shipments_at_risk", {"min_severity": "high"}))
        check("error" not in at_risk, f"get_shipments_at_risk falló: {at_risk}")
        check(at_risk["count"] >= 1, "get_shipments_at_risk no regresó envíos en riesgo")
        print(f"get_shipments_at_risk: {at_risk['count']} envíos")

        report = payload(await client.call_tool("generate_delay_report", {"group_by": "carrier"}))
        check("error" not in report, f"generate_delay_report falló: {report}")
        report_path = Path(report["path"])
        report_path = report_path if report_path.is_absolute() else cwd / report_path
        check(report_path.is_file(), f"El reporte no existe: {report_path}")
        print(f"generate_delay_report: {report['rows']} filas en {report['path']}")

        reroute = payload(
            await client.call_tool(
                "propose_reroute",
                {
                    "shipment_reference": "SHP-0001",
                    "new_destination_code": "USLGB",
                    "reason": "Prueba de humo del cliente MCP externo",
                },
            )
        )
        check(reroute.get("status") == "pending_approval", f"propose_reroute: {reroute}")
        print(f"propose_reroute: pending_approval ({reroute.get('approval_id')})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--command", default="uv")
    parser.add_argument("--arg", action="append", dest="args")
    parser.add_argument("--cwd", type=Path, default=Path.cwd())
    opts = parser.parse_args()
    args = opts.args if opts.args is not None else ["run", "cargosentinel-mcp"]
    params = StdioServerParameters(
        command=opts.command, args=args, env=dict(os.environ), cwd=str(opts.cwd)
    )
    try:
        anyio.run(smoke, params, opts.cwd)
    except (SmokeError, KeyError, json.JSONDecodeError) as e:
        print(f"FALLO: {e}", file=sys.stderr)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
