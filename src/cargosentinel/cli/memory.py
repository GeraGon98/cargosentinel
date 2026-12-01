"""Administra la memoria de largo plazo: ver, agregar, olvidar y caducar recuerdos.

Uso:
    uv run python -m cargosentinel.cli.memory list --actor ana.ops
    uv run python -m cargosentinel.cli.memory add --actor ana.ops --kind semantic \
        "Da seguimiento a los clientes del sector salud"
    uv run python -m cargosentinel.cli.memory forget --actor ana.ops <id>
    uv run python -m cargosentinel.cli.memory purge --actor ana.ops
    uv run python -m cargosentinel.cli.memory purge-expired
    uv run python -m cargosentinel.cli.memory consolidate --actor ana.ops --session <id>
"""

from __future__ import annotations

import argparse
import sys

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError, ProgrammingError

from cargosentinel.cli.demo import GRAY, RESET, configure_output_encoding, fail, header
from cargosentinel.contracts.structured_output import StructuredOutputError
from cargosentinel.core.config import get_settings
from cargosentinel.core.errors import AllProvidersFailedError, LLMConfigurationError, ProviderError
from cargosentinel.core.llm_client import build_llm_client
from cargosentinel.core.prompts import PromptKit
from cargosentinel.knowledge.embeddings import make_embedder
from cargosentinel.memory.consolidate import consolidate_session
from cargosentinel.memory.memories import MemoryStore
from cargosentinel.memory.session import DatabaseSessionStore, SessionAccessError
from cargosentinel.repositories.db import make_engine, make_session_factory
from cargosentinel.security.audit import bind_context
from cargosentinel.security.gateway import build_database_gateway


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CargoSentinel: memoria de largo plazo.")
    parser.add_argument("--embedder", choices=["gemini", "ollama", "fake"])
    commands = parser.add_subparsers(dest="command", required=True)

    listing = commands.add_parser("list", help="Recuerdos vigentes de un actor")
    listing.add_argument("--actor", required=True)

    add = commands.add_parser("add", help="Agrega un recuerdo a mano")
    add.add_argument("--actor", required=True)
    add.add_argument("--kind", choices=["semantic", "episodic", "procedural"], required=True)
    add.add_argument("--ttl-days", type=int)
    add.add_argument("text")

    forget = commands.add_parser("forget", help="Borra un recuerdo")
    forget.add_argument("--actor", required=True)
    forget.add_argument("memory_id")

    purge = commands.add_parser("purge", help="Borra todos los recuerdos de un actor")
    purge.add_argument("--actor", required=True)

    commands.add_parser("purge-expired", help="Borra los recuerdos caducados")

    consolidate = commands.add_parser("consolidate", help="Extrae recuerdos de una sesión")
    consolidate.add_argument("--actor", required=True)
    consolidate.add_argument("--session", required=True)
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
    session_factory = make_session_factory(make_engine(settings.database_url))
    store = MemoryStore(session_factory, lambda: make_embedder(settings))

    try:
        with bind_context(actor=getattr(args, "actor", "system"), origin="cli"):
            return _run(args, settings, session_factory, store)
    except (LLMConfigurationError, ValueError) as error:
        return fail(str(error))
    except (AllProvidersFailedError, ProviderError, StructuredOutputError) as error:
        return fail(f"el proveedor falló: {error}")
    except SessionAccessError:
        return fail("la sesión pertenece a otro actor.")
    except OperationalError:
        return fail("no pude conectar a PostgreSQL. ¿Corriste `docker compose up -d`?")
    except ProgrammingError:
        return fail("faltan tablas. Corre `uv run alembic upgrade head`.")


def _run(args, settings, session_factory, store: MemoryStore) -> int:
    if args.command == "list":
        rows = store.list_active(args.actor)
        header(f"Recuerdos de {args.actor} ({len(rows)})")
        for row in rows:
            expires = row.expires_at.date() if row.expires_at else "nunca"
            print(f"{row.id} [{row.kind}] {row.text} {GRAY}caduca {expires}{RESET}")
        return 0
    if args.command == "add":
        memory_id, created = store.add(args.actor, args.text, args.kind, ttl_days=args.ttl_days)
        print(f"{'Agregado' if created else 'Actualizado (ya existía uno parecido)'}: {memory_id}")
        return 0
    if args.command == "forget":
        if not store.forget(args.actor, args.memory_id):
            return fail("no existe ese recuerdo para ese actor.")
        print("Olvidado.")
        return 0
    if args.command == "purge":
        print(f"{store.purge(args.actor)} recuerdos borrados de {args.actor}.")
        return 0
    if args.command == "purge-expired":
        print(f"{store.purge_expired()} recuerdos caducados borrados.")
        return 0

    sessions = DatabaseSessionStore(session_factory)
    state = sessions.load(args.session, args.actor)
    summary = consolidate_session(
        build_llm_client(settings),
        PromptKit(),
        sessions,
        store,
        build_database_gateway(session_factory),
        state,
    )
    print(
        f"{len(summary.saved)} nuevos · {len(summary.updated)} actualizados · "
        f"{summary.rejected} rechazados por el firewall"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
