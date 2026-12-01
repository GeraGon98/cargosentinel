"""Búsqueda sobre el grafo operativo: PageRank personalizado desde las entidades de la pregunta.

Resuelve las preguntas de varios saltos que la búsqueda de texto no ve. En "¿qué penalización
aplica al transportista de SHP-0001?", el texto no nombra a Oceanic Lines; el grafo sí llega:
SHP-0001 -> ruta -> OCN -> chunk del contrato. El puntaje de cada chunk es su PageRank
desde las semillas, multiplicado por cuántos términos de la pregunta contiene, para preferir
entre los chunks cercanos el que habla de lo que se pregunta.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import networkx as nx

from cargosentinel.knowledge.graph_build import alias_patterns, load_graph, mentions
from cargosentinel.knowledge.lexical import lexical_query
from cargosentinel.knowledge.store import Hit

ALPHA = 0.85
STEM_CHARS = 5
MAX_RELATED = 8
STRUCTURAL_KINDS = ("shipment", "order", "customer", "product", "carrier", "location", "event")


@dataclass(frozen=True)
class GraphAnswer:
    seeds: list[str]
    hits: list[Hit]
    related: dict[str, list[str]]
    paths: list[list[str]]


def personalized_pagerank(
    graph: nx.Graph, seeds: list[str], *, alpha: float = ALPHA, max_iter: int = 100
) -> dict[str, float]:
    """Iteración de potencia sin scipy: el grafo tiene cientos de nodos, no millones."""
    restart = {nid: 1 / len(seeds) for nid in seeds}
    rank = dict(restart)
    for _ in range(max_iter):
        nxt: dict[str, float] = defaultdict(float)
        dangling = 0.0
        for nid, value in rank.items():
            degree = graph.degree(nid)
            if degree == 0:
                dangling += value
                continue
            share = alpha * value / degree
            for neighbor in graph.neighbors(nid):
                nxt[neighbor] += share
        for nid, weight in restart.items():
            nxt[nid] += (1 - alpha + alpha * dangling) * weight
        delta = sum(abs(nxt[n] - rank.get(n, 0.0)) for n in nxt)
        rank = dict(nxt)
        if delta < 1e-9:
            break
    return rank


def _stems(question: str) -> list[str]:
    return [term[:STEM_CHARS] for term in lexical_query(question).split(" or ") if term]


class GraphIndex:
    def __init__(self, graph: nx.Graph) -> None:
        self.graph = graph
        self.patterns = alias_patterns(graph)

    @classmethod
    def load(cls, path: Path | str) -> GraphIndex:
        return cls(load_graph(path))

    def label(self, nid: str) -> str:
        return self.graph.nodes[nid]["label"]

    def resolve(self, text: str) -> list[str]:
        """Entidades nombradas en el texto. Si una más específica contiene a otra (el nombre
        de un puerto dentro de una ruta), se quedan ambas: PageRank reparte el peso."""
        return sorted(mentions(text, self.patterns))

    def chunk_hits(self, seeds: list[str], question: str, k: int) -> list[Hit]:
        if not seeds:
            return []
        rank = personalized_pagerank(self.graph, seeds)
        stems = _stems(question)
        scored = []
        for nid, data in self.graph.nodes(data=True):
            if data["kind"] != "chunk":
                continue
            text = f"{data['section']} {data['text']}".lower()
            overlap = sum(1 for stem in stems if stem in text)
            scored.append((rank.get(nid, 0.0) * (1 + overlap), nid))
        scored.sort(reverse=True)
        return [self._hit(nid, score) for score, nid in scored[:k] if score > 0]

    def _hit(self, nid: str, score: float) -> Hit:
        data = self.graph.nodes[nid]
        return Hit(
            chunk_id=data["chunk_id"],
            document=data["document"],
            title=data["title"],
            doc_type=data["doc_type"],
            section=data["section"],
            text=data["text"],
            score=round(score * 1000, 4),
        )

    def neighbors(self, seeds: list[str], hops: int) -> dict[str, list[str]]:
        """Entidades a `hops` saltos sin pasar por documentos: la propagación del riesgo."""
        structural = self.graph.subgraph(
            n for n, d in self.graph.nodes(data=True) if d["kind"] != "chunk"
        )
        found: dict[str, dict[str, int]] = defaultdict(dict)
        for seed in seeds:
            if seed not in structural:
                continue
            lengths = nx.single_source_shortest_path_length(structural, seed, cutoff=hops)
            for nid, distance in lengths.items():
                kind = structural.nodes[nid]["kind"]
                if nid != seed and kind in STRUCTURAL_KINDS:
                    previous = found[kind].get(nid, distance)
                    found[kind][nid] = min(previous, distance)
        return {
            kind: [self.label(n) for n in sorted(nodes, key=lambda n: (nodes[n], n))][:MAX_RELATED]
            for kind, nodes in found.items()
        }

    def path(self, source: str, target: str) -> list[str]:
        try:
            return [self.label(n) for n in nx.shortest_path(self.graph, source, target)]
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return []

    def answer(
        self, question: str, *, entity: str | None = None, hops: int = 2, k: int = 4
    ) -> GraphAnswer:
        text = f"{entity}\n{question}" if entity else question
        seeds = self.resolve(text)
        hits = self.chunk_hits(seeds, question, k)
        chunk_nodes = {
            data["chunk_id"]: nid
            for nid, data in self.graph.nodes(data=True)
            if data["kind"] == "chunk"
        }
        paths = []
        for hit in hits[:3]:
            candidates = [self.path(seed, chunk_nodes[hit.chunk_id]) for seed in seeds]
            best = min((p for p in candidates if p), key=len, default=[])
            if best:
                paths.append(best)
        return GraphAnswer(
            seeds=[self.label(s) for s in seeds],
            hits=hits,
            related=self.neighbors(seeds, hops),
            paths=paths,
        )
