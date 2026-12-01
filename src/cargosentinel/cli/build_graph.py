"""Construye el grafo de la operación desde PostgreSQL y lo guarda en `var/graph.json`.

Corre después de sembrar la operación y de la ingesta de documentos:
    uv run python -m cargosentinel.cli.build_graph
    uv run python -m cargosentinel.cli.build_graph --output var/graph.json
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError, ProgrammingError

from cargosentinel.cli.demo import GRAY, RESET, configure_output_encoding, fail, header
from cargosentinel.core.config import get_settings
from cargosentinel.knowledge.graph_build import build_graph, save_graph
from cargosentinel.repositories.db import make_engine, make_session_factory


def main(argv: list[str] | None = None) -> int:
    configure_output_encoding()
    parser = argparse.ArgumentParser(description="CargoSentinel: grafo de la operación.")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        settings = get_settings()
    except ValidationError:
        return fail("configuración inválida. Revisa tu .env.")
    output = args.output or settings.graph_path

    session_factory = make_session_factory(make_engine(settings.database_url))
    try:
        with session_factory() as session:
            graph = build_graph(session)
    except OperationalError:
        return fail("no pude conectar a PostgreSQL. ¿Corriste `docker compose up -d`?")
    except ProgrammingError:
        return fail("faltan tablas. Corre `uv run alembic upgrade head`.")
    save_graph(graph, output)

    kinds = Counter(kind for _, kind in graph.nodes(data="kind"))
    relations = Counter(relation for *_, relation in graph.edges(data="relation"))
    header(f"Grafo guardado en {output}")
    print(f"{graph.number_of_nodes()} nodos · {graph.number_of_edges()} aristas")
    print(f"{GRAY}nodos: {dict(sorted(kinds.items()))}{RESET}")
    print(f"{GRAY}aristas: {dict(sorted(relations.items()))}{RESET}")
    if not kinds.get("chunk"):
        print("Aviso: sin chunks; corre antes `cargosentinel.cli.ingest_docs`.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
