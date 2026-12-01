"""Indexa el corpus de documentos internos en pgvector y full-text search.

Uso:
    uv run python -m cargosentinel.cli.ingest_docs
    uv run python -m cargosentinel.cli.ingest_docs data/docs --embedder fake
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError, ProgrammingError

from cargosentinel.cli.demo import GRAY, RESET, configure_output_encoding, fail, header
from cargosentinel.core.config import get_settings
from cargosentinel.core.errors import LLMConfigurationError, ProviderError
from cargosentinel.knowledge.chunking import load_documents
from cargosentinel.knowledge.embeddings import make_embedder
from cargosentinel.knowledge.ingest import ingest_documents
from cargosentinel.repositories.db import make_engine, make_session_factory
from cargosentinel.security.gateway import build_database_gateway


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CargoSentinel: ingesta de documentos.")
    parser.add_argument("path", nargs="?", type=Path, help="Carpeta del corpus (data/docs)")
    parser.add_argument("--embedder", choices=["gemini", "ollama", "fake"])
    parser.add_argument(
        "--keep-missing", action="store_true", help="No borra documentos que ya no existen."
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    configure_output_encoding()
    args = parse_args(argv)
    try:
        settings = get_settings()
    except ValidationError:
        return fail("configuración inválida. Revisa tu .env.")
    if args.embedder:
        settings = settings.model_copy(update={"embed_provider": args.embedder})
    root = args.path or settings.docs_path
    if not root.is_dir():
        return fail(f"no existe la carpeta {root}.")

    try:
        embedder = make_embedder(settings)
        documents = load_documents(root)
        session_factory = make_session_factory(make_engine(settings.database_url))
        gateway = build_database_gateway(session_factory)
        with session_factory.begin() as session:
            summary = ingest_documents(
                session, documents, embedder, gateway=gateway, prune=not args.keep_missing
            )
    except (LLMConfigurationError, ValueError) as error:
        return fail(str(error))
    except ProviderError as error:
        return fail(f"el proveedor de embeddings falló: {error}")
    except OperationalError:
        return fail("no pude conectar a PostgreSQL. ¿Corriste `docker compose up -d`?")
    except ProgrammingError:
        return fail("faltan tablas. Corre `uv run alembic upgrade head`.")

    header(f"Documentos indexados ({embedder.model}, {embedder.dim} dims)")
    print(
        f"{len(summary.added)} nuevos · {len(summary.updated)} actualizados · "
        f"{len(summary.unchanged)} sin cambios · {len(summary.removed)} retirados · "
        f"{summary.chunks} chunks embebidos"
    )
    for code in summary.added + summary.updated:
        print(f"{GRAY}+ {code}{RESET}")
    for code in summary.removed:
        print(f"{GRAY}- {code}{RESET}")
    if summary.blocked:
        print(
            f"Aviso: {len(summary.blocked)} documentos bloqueados por el firewall "
            f"({', '.join(summary.blocked)}); ver audit_log.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
