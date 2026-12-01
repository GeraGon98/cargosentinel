"""Preguntas de varios saltos: recall@5 y MRR de las citas por modo.

`graph` usa solo el grafo; `hybrid+graph` fusiona con RRF la búsqueda híbrida y el grafo.
Requiere la ingesta de documentos y `cli.build_graph` sobre la misma base.

    uv run python evals/run_multihop.py
    uv run python evals/run_multihop.py --modes hybrid graph hybrid+graph \
        --report evals/reports/multihop.md --detail
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from run_retrieval import load_golden

from cargosentinel.core.config import get_settings
from cargosentinel.knowledge.embeddings import make_embedder
from cargosentinel.knowledge.graph_search import GraphIndex
from cargosentinel.knowledge.hybrid import rrf
from cargosentinel.knowledge.metrics import RetrievalScores, score_runs
from cargosentinel.knowledge.retrieval import DocumentRetriever
from cargosentinel.repositories.db import make_engine, make_session_factory

EVALS_DIR = Path(__file__).resolve().parent
DEFAULT_GOLDEN = EVALS_DIR / "multihop" / "golden_v1.jsonl"
MODES = ("hybrid", "graph", "hybrid+graph")
DEPTH = 10


def retrieve(mode: str, question: str, retriever: DocumentRetriever, index: GraphIndex):
    if mode == "graph":
        return index.chunk_hits(index.resolve(question), question, DEPTH)
    hybrid = retriever.search(question, k=DEPTH, mode="hybrid")
    if mode == "hybrid":
        return hybrid
    graph = index.chunk_hits(index.resolve(question), question, DEPTH)
    return rrf([hybrid, graph], limit=DEPTH)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark de preguntas de varios saltos.")
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    parser.add_argument("--embedder", choices=["gemini", "ollama", "fake"])
    parser.add_argument("--report", type=Path)
    parser.add_argument("--detail", action="store_true")
    args = parser.parse_args(argv)

    settings = get_settings()
    if args.embedder:
        settings = settings.model_copy(update={"embed_provider": args.embedder})
    if not settings.graph_path.exists():
        print(f"No existe {settings.graph_path}; corre cli.build_graph.", file=sys.stderr)
        return 1
    index = GraphIndex.load(settings.graph_path)
    embedder = make_embedder(settings)
    retriever = DocumentRetriever(
        make_session_factory(make_engine(settings.database_url)), embedder
    )
    cases = load_golden(args.golden)

    results: dict[str, RetrievalScores] = {}
    for mode in args.modes:
        runs = []
        for case in cases:
            retrieved = [hit.citation for hit in retrieve(mode, case["question"], retriever, index)]
            relevant = set(case["relevant"])
            runs.append((retrieved, relevant))
            if args.detail and not relevant & set(retrieved[:5]):
                print(f"[{mode}] {case['id']} {case['question']}\n  top {retrieved[:3]}")
        results[mode] = score_runs(runs)

    lines = [
        f"# Varios saltos: `{args.golden.name}`",
        "",
        f"Embedder `{embedder.model}`",
        "",
        "| Modo | Casos | Hit@5 | Recall@5 | MRR |",
        "|---|---|---|---|---|",
    ]
    for mode, s in results.items():
        lines.append(
            f"| {mode} | {s.cases} | {s.hit_at_5:.3f} | {s.recall_at_5:.3f} | {s.mrr:.3f} |"
        )
    table = "\n".join(lines) + "\n"
    print(table)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(table, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
