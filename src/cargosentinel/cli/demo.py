"""Demo de punta a punta: evento externo -> embarques afectados -> RiskAlert validado.

Uso:
    uv run python -m cargosentinel.cli.demo
    uv run python -m cargosentinel.cli.demo --dry-run          # sin LLM: muestra el prompt
    uv run python -m cargosentinel.cli.demo --radius-km 50
    uv run python -m cargosentinel.cli.demo --seed 7 --shipments 60
    uv run python -m cargosentinel.cli.demo --prompt-version 1
    uv run python -m cargosentinel.cli.demo --source usgs --dry-run   # eventos reales
"""

from __future__ import annotations

import argparse
import sys

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError, ProgrammingError

from cargosentinel.contracts.structured_output import StructuredOutputError
from cargosentinel.core.config import get_settings
from cargosentinel.core.errors import AllProvidersFailedError, LLMConfigurationError, ProviderError
from cargosentinel.core.llm_client import build_llm_client
from cargosentinel.core.prompts import PromptKit
from cargosentinel.ingestion.base import FetchedEvent, build_http_client
from cargosentinel.ingestion.sources import ALL_SOURCES, fetch_sources
from cargosentinel.repositories.db import make_engine, make_session_factory
from cargosentinel.repositories.seed import seed_demo_data
from cargosentinel.repositories.shipments import list_active_destinations, list_active_shipments
from cargosentinel.repositories.synthetic import (
    ANCHOR_SHIPMENTS,
    DEFAULT_SEED,
    DEFAULT_SHIPMENTS,
)
from cargosentinel.services.event_matching import DEFAULT_RADIUS_KM
from cargosentinel.services.ingestion import ingest_events
from cargosentinel.services.risk_assessment import (
    PROMPT_NAME,
    RiskAssessmentError,
    assess_risk,
    render_risk_prompt,
)

GRAY = "\033[90m"
BOLD = "\033[1m"
RESET = "\033[0m"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CargoSentinel: demo de evaluación de riesgo.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="No llama al LLM: imprime el prompt que se enviaría.",
    )
    parser.add_argument(
        "--radius-km",
        type=float,
        default=DEFAULT_RADIUS_KM,
        help=f"Radio del join por ubicación (por defecto {DEFAULT_RADIUS_KM:.0f} km).",
    )
    parser.add_argument("--prompt-version", type=int, metavar="N", help="Versión del prompt.")
    parser.add_argument(
        "--seed", type=int, default=DEFAULT_SEED, help="Semilla del generador sintético."
    )
    parser.add_argument(
        "--shipments",
        type=int,
        default=DEFAULT_SHIPMENTS,
        help=f"Embarques sintéticos (mínimo {ANCHOR_SHIPMENTS}).",
    )
    parser.add_argument(
        "--source",
        choices=["synthetic", *ALL_SOURCES],
        default="synthetic",
        help="Origen del evento: el huracán sintético o una fuente pública real.",
    )
    return parser.parse_args(argv)


def fail(message: str) -> int:
    sys.stdout.flush()
    print(f"Error: {message}", file=sys.stderr)
    return 1


def header(title: str) -> None:
    print(f"\n{BOLD}== {title} =={RESET}")


def configure_output_encoding() -> None:
    """Evita que consolas Windows configuradas como CP1252 fallen al imprimir respuestas."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    configure_output_encoding()
    args = parse_args(argv)
    if args.shipments < ANCHOR_SHIPMENTS:
        return fail(f"--shipments debe ser al menos {ANCHOR_SHIPMENTS}.")
    try:
        settings = get_settings()
    except ValidationError as e:
        details = "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors())
        return fail(f"configuración inválida ({details}). Revisa tu .env.")

    session_factory = make_session_factory(make_engine(settings.database_url))
    try:
        with session_factory.begin() as session:
            demo = seed_demo_data(session, seed=args.seed, shipments=args.shipments)
            us_locations = list_active_destinations(session, country_code="US")
            shipments = list_active_shipments(session)

        if args.source == "synthetic":
            items = [FetchedEvent(event=demo, raw_payload=demo.model_dump(mode="json"))]
        else:
            with build_http_client() as http:
                report = fetch_sources(http, [args.source], us_locations=us_locations)
            if args.source in report.errors:
                return fail(f"la fuente {args.source} falló. {report.errors[args.source]}")
            items = report.items

        with session_factory.begin() as session:
            summary = ingest_events(session, items, shipments, radius_km=args.radius_km)
    except OperationalError:
        return fail("no pude conectar a PostgreSQL. ¿Corriste `docker compose up -d`?")
    except ProgrammingError:
        return fail("faltan tablas. Corre `uv run alembic upgrade head`.")

    header(f"Eventos externos ({args.source}): {summary.events_ingested}")
    linked = [result for result in summary.results if result.matches]
    if not linked:
        print(f"Ningún embarque activo dentro del radio de {args.radius_km:.0f} km.")
        return 0
    for result in linked:
        event = result.event
        print(f"{event.title} [{event.category} · {event.severity}]")
        where = f"({event.latitude}, {event.longitude})"
        print(f"{GRAY}{event.source}:{event.source_event_id} · {where}{RESET}")

    header(f"Embarques vinculados (radio {args.radius_km:.0f} km)")
    pairs = [(result.event, match) for result in linked for match in result.matches]
    for _, match in pairs:
        reference, score = match.shipment.reference, match.confidence_score
        print(f"- {reference} · confianza {score} · {match.rationale}")

    prompts = PromptKit()
    if args.dry_run:
        prompt = prompts.get(PROMPT_NAME, args.prompt_version)
        for event, match in pairs:
            header(f"Prompt {prompt.name} v{prompt.version} para {match.shipment.reference}")
            for message in render_risk_prompt(prompt, event, match):
                print(f"{GRAY}[{message['role']}]{RESET}\n{message['content']}\n")
        return 0

    try:
        client = build_llm_client(settings)
    except LLMConfigurationError as e:
        return fail(f"{e} También puedes usar --dry-run.")

    for event, match in pairs:
        header(f"RiskAlert para {match.shipment.reference}")
        try:
            result, prompt = assess_risk(
                client, event, match, prompts=prompts, prompt_version=args.prompt_version
            )
        except (AllProvidersFailedError, ProviderError) as e:
            return fail(f"el proveedor no respondió. {e}")
        except StructuredOutputError as e:
            return fail(f"el modelo no devolvió un RiskAlert válido. {e}")
        except RiskAssessmentError as e:
            return fail(str(e))
        response = result.response
        print(result.value.model_dump_json(indent=2))
        print(
            f"{GRAY}{response.provider} · {response.model} · "
            f"{prompt.name} v{prompt.version} · intentos {result.attempts} · "
            f"{response.tokens_in}/{response.tokens_out} tokens · "
            f"{response.latency_ms:.0f} ms{RESET}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
