"""Benchmark de recuperación sobre un golden set de citas `documento#sección`.

Requiere la base con la ingesta hecha (`cli.ingest_docs`) con el mismo embedder. Los modos
con `+rerank` o `+rewrite` llaman al LLM.

    uv run python evals/run_retrieval.py
    uv run python evals/run_retrieval.py --golden evals/retrieval/golden_v2.jsonl \
        --modes vector lexical hybrid hybrid+rerank --report evals/reports/retrieval.md
    uv run python evals/run_retrieval.py --modes hybrid --detail
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from cargosentinel.core.config import get_settings
from cargosentinel.core.llm_client import build_llm_client
from cargosentinel.core.prompts import PromptKit
from cargosentinel.knowledge.embeddings import make_embedder
from cargosentinel.knowledge.metrics import RetrievalScores, score_runs
from cargosentinel.knowledge.rerank import LLMReranker
from cargosentinel.knowledge.retrieval import SEARCH_MODES, DocumentRetriever
from cargosentinel.knowledge.rewrite import QueryRewriter
from cargosentinel.repositories.db import make_engine, make_session_factory

EVALS_DIR = Path(__file__).resolve().parent
DEFAULT_GOLDEN = EVALS_DIR / "retrieval" / "golden_v1.jsonl"
DEPTH = 10


def load_golden(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def parse_mode(spec: str) -> tuple[str, bool, bool]:
    base, *flags = spec.split("+")
    if base not in SEARCH_MODES or not set(flags) <= {"rerank", "rewrite"}:
        raise argparse.ArgumentTypeError(f"modo inválido: {spec}")
    return base, "rerank" in flags, "rewrite" in flags


def run_mode(retriever: DocumentRetriever, cases: list[dict], spec: str):
    mode, rerank, rewrite = parse_mode(spec)
    runs, misses = [], []
    for case in cases:
        hits = retriever.search(
            case["question"], k=DEPTH, mode=mode, rerank=rerank, rewrite=rewrite
        )
        retrieved = [hit.citation for hit in hits]
        relevant = set(case["relevant"])
        runs.append((retrieved, relevant))
        if not relevant & set(retrieved[:5]):
            misses.append((case, retrieved[:3]))
    return score_runs(runs), misses


def markdown_table(results: dict[str, RetrievalScores], golden: Path, embed_model: str) -> str:
    lines = [
        f"# Recuperación: `{golden.name}`",
        "",
        f"Embedder `{embed_model}` · {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
        "",
        "| Modo | Casos | Hit@1 | Hit@5 | Recall@5 | MRR | nDCG@10 |",
        "|---|---|---|---|---|---|---|",
    ]
    for spec, s in results.items():
        lines.append(
            f"| {spec} | {s.cases} | {s.hit_at_1:.3f} | {s.hit_at_5:.3f} | "
            f"{s.recall_at_5:.3f} | {s.mrr:.3f} | {s.ndcg_at_10:.3f} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark de recuperación de documentos.")
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument("--modes", nargs="+", default=["vector", "lexical", "hybrid"])
    parser.add_argument("--embedder", choices=["gemini", "ollama", "fake"])
    parser.add_argument("--report", type=Path, help="Escribe la tabla en Markdown")
    parser.add_argument("--json", type=Path, help="Escribe las métricas en JSON")
    parser.add_argument("--detail", action="store_true", help="Muestra los fallos en top-5")
    args = parser.parse_args(argv)
    for spec in args.modes:
        parse_mode(spec)

    settings = get_settings()
    if args.embedder:
        settings = settings.model_copy(update={"embed_provider": args.embedder})
    needs_llm = any("+" in spec for spec in args.modes)
    client = build_llm_client(settings) if needs_llm else None
    prompts = PromptKit()
    embedder = make_embedder(settings)
    retriever = DocumentRetriever(
        make_session_factory(make_engine(settings.database_url)),
        embedder,
        reranker=LLMReranker(client, prompts) if client else None,
        rewriter=QueryRewriter(client, prompts) if client else None,
    )
    cases = load_golden(args.golden)

    results: dict[str, RetrievalScores] = {}
    for spec in args.modes:
        results[spec], misses = run_mode(retriever, cases, spec)
        if args.detail:
            print(f"\n## {spec}: {len(misses)} fallos en top-5")
            for case, top in misses:
                print(
                    f"- {case['id']} {case['question']}\n  esperado {case['relevant']}\n  top {top}"
                )

    table = markdown_table(results, args.golden, embedder.model)
    print(table)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(table, encoding="utf-8")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        payload = {spec: asdict(scores) for spec, scores in results.items()}
        args.json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
