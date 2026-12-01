"""Pregunta a los documentos internos y responde con citas.

Uso:
    uv run python -m cargosentinel.cli.ask_docs "¿Cuántas horas de demora tolera una vacuna?"
    uv run python -m cargosentinel.cli.ask_docs "penalización de OCN" --mode lexical --no-llm
    uv run python -m cargosentinel.cli.ask_docs "¿qué hago si cierra Houston?" --rewrite --rerank
"""

from __future__ import annotations

import argparse
import sys

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError, ProgrammingError

from cargosentinel.cli.demo import BOLD, GRAY, RESET, configure_output_encoding, fail, header
from cargosentinel.core.config import get_settings
from cargosentinel.core.errors import AllProvidersFailedError, LLMConfigurationError, ProviderError
from cargosentinel.core.llm_client import build_llm_client
from cargosentinel.core.prompts import PromptKit
from cargosentinel.knowledge.chunking import DOC_TYPES
from cargosentinel.knowledge.embeddings import make_embedder
from cargosentinel.knowledge.rag import answer_question
from cargosentinel.knowledge.rerank import LLMReranker
from cargosentinel.knowledge.retrieval import SEARCH_MODES, DocumentRetriever
from cargosentinel.knowledge.rewrite import QueryRewriter
from cargosentinel.repositories.db import make_engine, make_session_factory


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CargoSentinel: preguntas a los documentos.")
    parser.add_argument("question")
    parser.add_argument("--mode", choices=SEARCH_MODES, default="hybrid")
    parser.add_argument("--k", type=int, default=4)
    parser.add_argument("--type", choices=DOC_TYPES, dest="doc_type")
    parser.add_argument("--rewrite", action="store_true", help="Reescribe la pregunta con el LLM.")
    parser.add_argument("--rerank", action="store_true", help="Re-ordena con el LLM.")
    parser.add_argument("--embedder", choices=["gemini", "ollama", "fake"])
    parser.add_argument("--no-llm", action="store_true", help="Solo muestra los fragmentos.")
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

    try:
        client = None if args.no_llm else build_llm_client(settings)
        prompts = PromptKit()
        retriever = DocumentRetriever(
            make_session_factory(make_engine(settings.database_url)),
            make_embedder(settings),
            reranker=LLMReranker(client, prompts) if client else None,
            rewriter=QueryRewriter(client, prompts) if client else None,
        )
        hits = retriever.search(
            args.question,
            k=args.k,
            mode=args.mode,
            doc_type=args.doc_type,
            rerank=args.rerank,
            rewrite=args.rewrite,
        )
        answer = None if client is None else answer_question(client, prompts, args.question, hits)
    except LLMConfigurationError as error:
        return fail(str(error))
    except (AllProvidersFailedError, ProviderError) as error:
        return fail(f"el proveedor falló: {error}")
    except OperationalError:
        return fail("no pude conectar a PostgreSQL. ¿Corriste `docker compose up -d`?")
    except ProgrammingError:
        return fail("faltan tablas. Corre `uv run alembic upgrade head` y la ingesta.")

    header(f"Fragmentos ({args.mode}{', rerank' if args.rerank else ''})")
    for n, hit in enumerate(hits, start=1):
        print(f"{BOLD}[{n}] {hit.citation}{RESET} {GRAY}score {hit.score}{RESET}")
    if answer is not None:
        header("Respuesta")
        print(answer.text)
        if answer.invalid_citations:
            print(f"Aviso: citas inexistentes {answer.invalid_citations}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
