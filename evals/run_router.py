"""Eval del ensamble: ¿el router elige la ruta y la fuente correctas, y el agente usa la tool
esperada?

La ruta y el knowledge_hint solo llaman al LLM. Con `--tools` se corre además el tool loop de
`operations_chat` con las tools reales (requiere la base, la ingesta y el grafo); un caso
acierta si el agente invoca al menos una de las tools esperadas.

    uv run python evals/run_router.py
    uv run python evals/run_router.py --tools --report evals/reports/router.md
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from run_retrieval import load_golden

from cargosentinel.contracts.tool_loop import MaxIterationsError, run_tool_loop
from cargosentinel.core.config import get_settings
from cargosentinel.core.llm_client import build_llm_client
from cargosentinel.core.prompts import PromptKit
from cargosentinel.repositories.db import make_engine, make_session_factory
from cargosentinel.security.gateway import SecurityGateway
from cargosentinel.services.chat_router import route_message
from cargosentinel.tools import build_read_only_tools

EVALS_DIR = Path(__file__).resolve().parent
DEFAULT_GOLDEN = EVALS_DIR / "router" / "golden_v1.jsonl"


def ratio(hits: int, total: int) -> str:
    return f"{hits}/{total} ({hits / total:.0%})" if total else "n/a"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Eval del router y del uso de tools.")
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument("--tools", action="store_true", help="Corre también el tool loop")
    parser.add_argument("--report", type=Path, help="Escribe el resultado en Markdown")
    args = parser.parse_args(argv)

    settings = get_settings()
    client = build_llm_client(settings)
    prompts = PromptKit()
    cases = load_golden(args.golden)
    tools = build_read_only_tools(make_session_factory(make_engine(settings.database_url)))
    gateway = SecurityGateway()
    operations = prompts.get("operations_chat")

    route_ok = hint_ok = hint_total = tool_ok = tool_total = 0
    confusion: Counter[tuple[str, str]] = Counter()
    failures: list[str] = []
    for case in cases:
        decision = route_message(client, prompts, case["message"], []).decision
        confusion[(case["route"], decision.route)] += 1
        if decision.route == case["route"]:
            route_ok += 1
        else:
            failures.append(f"- {case['id']} ruta {decision.route} ≠ {case['route']}")
            continue
        if "hint" in case:
            hint_total += 1
            if decision.knowledge_hint == case["hint"]:
                hint_ok += 1
            else:
                failures.append(f"- {case['id']} hint {decision.knowledge_hint} ≠ {case['hint']}")
        if not (args.tools and case.get("tools")):
            continue
        tool_total += 1
        system, user = operations.render(
            message=case["message"],
            now=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
            knowledge_hint=decision.knowledge_hint,
        )
        try:
            result = run_tool_loop(
                client, [system, user], tools, gateway=gateway, **operations.model_params
            )
            used = [call.name for call in result.invocations]
        except MaxIterationsError:
            used = []
        if set(used) & set(case["tools"]):
            tool_ok += 1
        else:
            failures.append(f"- {case['id']} tools {used or 'ninguna'} ∌ {case['tools']}")

    routes = ["operations", "general", "off_topic"]
    lines = [
        f"# Router: `{args.golden.name}`",
        "",
        f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC · {len(cases)} casos",
        "",
        "| Métrica | Resultado |",
        "|---|---|",
        f"| Ruta | {ratio(route_ok, len(cases))} |",
        f"| knowledge_hint | {ratio(hint_ok, hint_total)} |",
        f"| Tool esperada | {ratio(tool_ok, tool_total) if args.tools else 'sin --tools'} |",
        "",
        "Matriz de confusión (fila esperada, columna obtenida):",
        "",
        "| | " + " | ".join(routes) + " |",
        "|---" * (len(routes) + 1) + "|",
        *(
            f"| {expected} | "
            + " | ".join(str(confusion[(expected, got)]) for got in routes)
            + " |"
            for expected in routes
        ),
    ]
    if failures:
        lines += ["", "Fallos:", "", *failures]
    report = "\n".join(lines) + "\n"
    print(report)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
