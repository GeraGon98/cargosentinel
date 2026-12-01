"""GraphRAG sobre un grafo armado a mano: resolución de entidades, PageRank, saltos y tool."""

from __future__ import annotations

import json
from contextlib import nullcontext

import networkx as nx
import pytest

from cargosentinel.contracts.tools import execute_tool
from cargosentinel.knowledge.embeddings import FakeEmbedder
from cargosentinel.knowledge.graph_build import alias_pattern, load_graph, save_graph
from cargosentinel.knowledge.graph_search import GraphIndex, personalized_pagerank
from cargosentinel.tools.knowledge import KnowledgeDeps, build_knowledge_tools


def add(graph: nx.Graph, kind: str, key: str, label: str, **attrs) -> str:
    nid = f"{kind}:{key}"
    graph.add_node(nid, kind=kind, key=key, label=label, **attrs)
    return nid


def chunk(graph: nx.Graph, key: str, document: str, section: str, text: str) -> str:
    return add(
        graph,
        "chunk",
        key,
        f"{document}#{section}",
        chunk_id=key,
        document=document,
        title=document,
        doc_type=document.split("/")[0],
        section=section,
        text=text,
    )


@pytest.fixture
def graph() -> nx.Graph:
    g = nx.Graph()
    houston = add(g, "location", "USHOU", "Port of Houston")
    shanghai = add(g, "location", "CNSHA", "Port of Shanghai")
    ocn = add(g, "carrier", "OCN", "Oceanic Lines")
    route = add(g, "route", "CNSHA-USHOU-OCN", "CNSHA → USHOU (OCN)")
    shipment = add(g, "shipment", "SHP-0001", "SHP-0001")
    customer = add(g, "customer", "CUS-001", "Hospital Central")
    g.add_edges_from(
        [(route, houston), (route, shanghai), (route, ocn), (shipment, route), (shipment, customer)]
    )
    penalty = chunk(g, "c1", "contract/oceanic-lines", "Penalizaciones", "Oceanic Lines paga 2%.")
    response = chunk(g, "c2", "contract/oceanic-lines", "Tiempo de respuesta", "OCN responde.")
    hurricane = chunk(g, "c3", "runbook/hurricane", "Houston", "Cierre del Port of Houston.")
    g.add_edges_from([(penalty, ocn), (response, ocn), (hurricane, houston)])
    return g


def test_alias_patterns_match_codes_exactly_and_names_by_prefix():
    assert alias_pattern("USHOU").search("llega a USHOU hoy")
    assert not alias_pattern("USHOU").search("USHOUX")
    assert alias_pattern("Vacunas").search("las vacunas refrigeradas")


def test_personalized_pagerank_concentrates_near_the_seeds(graph):
    rank = personalized_pagerank(graph, ["shipment:SHP-0001"])
    assert sum(rank.values()) == pytest.approx(1.0)
    assert rank["route:CNSHA-USHOU-OCN"] > rank["chunk:c1"] > 0


def test_multi_hop_question_reaches_the_carrier_contract(graph):
    index = GraphIndex(graph)

    answer = index.answer("¿Qué penalización aplica al transportista de SHP-0001?")

    assert answer.seeds == ["SHP-0001"]
    assert answer.hits[0].citation == "contract/oceanic-lines#Penalizaciones"
    assert answer.paths[0][0] == "SHP-0001" and answer.paths[0][-1].endswith("Penalizaciones")
    assert "Oceanic Lines" in answer.related["carrier"]
    assert "Hospital Central" in answer.related["customer"]


def test_neighbors_respect_hops(graph):
    index = GraphIndex(graph)
    assert "location" not in index.neighbors(["shipment:SHP-0001"], hops=1)
    assert "Port of Houston" in index.neighbors(["shipment:SHP-0001"], hops=2)["location"]


def test_graph_roundtrips_through_json(graph, tmp_path):
    path = tmp_path / "graph.json"
    save_graph(graph, path)
    loaded = load_graph(path)
    assert set(loaded.nodes) == set(graph.nodes)
    assert loaded.number_of_edges() == graph.number_of_edges()


def graph_tool(path):
    deps = KnowledgeDeps(embedder=FakeEmbedder, client=lambda: None, graph_path=lambda: path)
    tools = {spec.name: spec for spec in build_knowledge_tools(lambda: nullcontext(), deps)}
    return lambda args: execute_tool("query_network_graph", json.dumps(args), tools)


def test_graph_tool_returns_citable_results(graph, tmp_path):
    path = tmp_path / "graph.json"
    save_graph(graph, path)
    run = graph_tool(path)

    result = run({"question": "¿Qué penalización aplica al transportista?", "entity": "SHP-0001"})

    assert result["seeds"] == ["SHP-0001"]
    assert result["results"][0]["citation"] == "contract/oceanic-lines#Penalizaciones"
    assert result["paths"][0].startswith("SHP-0001 → ")
    assert run({"question": "¿Qué dice la política?"})["code"] == "not_found"
    assert run({"question": "x", "hops": 9})["code"] == "invalid_arguments"


def test_graph_tool_explains_a_missing_graph(tmp_path):
    result = graph_tool(tmp_path / "missing.json")({"question": "SHP-0001"})
    assert result["code"] == "internal"
    assert "build_graph" in result["error"]
