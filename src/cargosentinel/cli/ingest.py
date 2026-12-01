"""Ingesta de señales externas reales (NWS, USGS) y vínculo con embarques activos.

Uso:
    uv run python -m cargosentinel.cli.ingest
    uv run python -m cargosentinel.cli.ingest --source usgs --min-magnitude 5
    uv run python -m cargosentinel.cli.ingest --source nws --radius-km 150 --seed
"""

from __future__ import annotations

import argparse
import sys

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError, ProgrammingError

from cargosentinel.cli.demo import BOLD, GRAY, RESET, configure_output_encoding, fail, header
from cargosentinel.core.config import get_settings
from cargosentinel.ingestion.base import build_http_client
from cargosentinel.ingestion.sources import ALL_SOURCES, fetch_sources
from cargosentinel.ingestion.usgs import DEFAULT_MIN_MAGNITUDE
from cargosentinel.repositories.db import make_engine, make_session_factory
from cargosentinel.repositories.seed import seed_demo_data
from cargosentinel.repositories.shipments import list_active_destinations, list_active_shipments
from cargosentinel.security.gateway import build_database_gateway
from cargosentinel.services.event_matching import DEFAULT_RADIUS_KM
from cargosentinel.services.ingestion import ingest_events


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CargoSentinel: ingesta de fuentes externas.")
    parser.add_argument("--source", choices=[*ALL_SOURCES, "all"], default="all")
    parser.add_argument("--radius-km", type=float, default=DEFAULT_RADIUS_KM)
    parser.add_argument("--min-magnitude", type=float, default=DEFAULT_MIN_MAGNITUDE)
    parser.add_argument(
        "--seed", action="store_true", help="Siembra la operación sintética antes de ingerir."
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    configure_output_encoding()
    args = parse_args(argv)
    sources = ALL_SOURCES if args.source == "all" else (args.source,)
    try:
        settings = get_settings()
    except ValidationError:
        return fail("configuración inválida. Revisa tu .env.")

    session_factory = make_session_factory(make_engine(settings.database_url))
    try:
        with session_factory.begin() as session:
            if args.seed:
                seed_demo_data(session)
            us_locations = list_active_destinations(session, country_code="US")
            shipments = list_active_shipments(session)

        with build_http_client() as client:
            report = fetch_sources(
                client, sources, us_locations=us_locations, min_magnitude=args.min_magnitude
            )

        gateway = build_database_gateway(session_factory)
        with session_factory.begin() as session:
            summary = ingest_events(
                session, report.items, shipments, radius_km=args.radius_km, gateway=gateway
            )
    except OperationalError:
        return fail("no pude conectar a PostgreSQL. ¿Corriste `docker compose up -d`?")
    except ProgrammingError:
        return fail("faltan tablas. Corre `uv run alembic upgrade head`.")

    for source, error in report.errors.items():
        print(f"Aviso: la fuente {source} falló: {error}", file=sys.stderr)
    if summary.blocked:
        print(
            f"Aviso: {len(summary.blocked)} eventos bloqueados por el firewall (ver audit_log).",
            file=sys.stderr,
        )

    header(f"Eventos ingeridos ({', '.join(sources)})")
    print(
        f"{summary.events_ingested} eventos · {summary.links_created} vínculos · "
        f"radio {args.radius_km:.0f} km"
    )
    linked = [result for result in summary.results if result.matches]
    if not linked:
        print("Ningún evento afecta a embarques activos.")
    for result in linked:
        event = result.event
        print(f"\n{BOLD}{event.title}{RESET} [{event.category} · {event.severity}]")
        print(f"{GRAY}{event.source}:{event.source_event_id}{RESET}")
        for match in result.matches:
            print(f"- {match.shipment.reference} · confianza {match.confidence_score}")
    return 1 if report.errors and not report.items else 0


if __name__ == "__main__":
    sys.exit(main())
