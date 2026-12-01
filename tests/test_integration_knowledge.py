"""Ingesta, búsqueda vectorial/léxica/híbrida y memoria de largo plazo contra pgvector.

Usa `FakeEmbedder` (sin cuota) y corre dentro de una transacción que se revierte.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from cargosentinel.core.config import get_settings
from cargosentinel.knowledge.chunking import load_documents
from cargosentinel.knowledge.embeddings import FakeEmbedder
from cargosentinel.knowledge.ingest import ingest_documents
from cargosentinel.knowledge.retrieval import DocumentRetriever
from cargosentinel.memory.memories import MemoryStore
from cargosentinel.repositories.db import make_engine
from tests.conftest import NOW

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def engine():
    try:
        engine = make_engine(get_settings().database_url)
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
    except (OperationalError, ValueError) as e:
        pytest.skip(f"PostgreSQL no disponible: {e}")
    if not {"documents", "chunks", "memories"} <= tables:
        pytest.skip("Faltan las migraciones 0005/0006: corre `uv run alembic upgrade head`.")
    yield engine
    engine.dispose()


@pytest.fixture
def session_factory(engine):
    with engine.connect() as conn:
        transaction = conn.begin()
        yield lambda: Session(bind=conn, join_transaction_mode="create_savepoint")
        transaction.rollback()


@pytest.fixture
def ingested(session_factory):
    documents = load_documents(get_settings().docs_path)
    with session_factory() as session:
        summary = ingest_documents(session, documents, FakeEmbedder())
        session.commit()
    return documents, summary


def test_ingest_is_idempotent(session_factory, ingested):
    documents, first = ingested
    assert first.chunks > len(documents)
    with session_factory() as session:
        again = ingest_documents(session, documents, FakeEmbedder())
    assert sorted(again.unchanged) == sorted(d.code for d in documents)
    assert again.chunks == 0


@pytest.mark.parametrize("mode", ["vector", "lexical", "hybrid"])
def test_search_finds_the_cold_chain_policy(session_factory, ingested, mode):
    retriever = DocumentRetriever(session_factory, FakeEmbedder())
    hits = retriever.search("excursión de temperatura en carga refrigerada", k=5, mode=mode)
    assert any(hit.document == "policy/cold-chain" for hit in hits)


def test_lexical_search_matches_exact_codes(session_factory, ingested):
    retriever = DocumentRetriever(session_factory, FakeEmbedder())
    hits = retriever.search("USLGB", k=5, mode="lexical")
    assert hits and "USLGB" in hits[0].text


def test_doc_type_filter(session_factory, ingested):
    retriever = DocumentRetriever(session_factory, FakeEmbedder())
    hits = retriever.search("penalización por retraso", k=5, mode="hybrid", doc_type="contract")
    assert hits and {hit.doc_type for hit in hits} == {"contract"}


def test_memory_store_dedupes_scopes_and_expires(session_factory):
    clock = {"now": NOW}
    store = MemoryStore(session_factory, FakeEmbedder, clock=lambda: clock["now"])

    first, created = store.add("ana", "Ana prefiere reportes por naviera", "procedural")
    same, created_again = store.add("ana", "Ana prefiere reportes por naviera", "procedural")
    store.add("beto", "Beto revisa Houston", "episodic", ttl_days=1)

    assert created and not created_again and same == first
    assert [hit.text for hit in store.search("ana", "reportes naviera")] == [
        "Ana prefiere reportes por naviera"
    ]
    assert all("Beto" not in hit.text for hit in store.search("ana", "Houston"))
    clock["now"] = NOW + timedelta(days=2)
    assert store.list_active("beto") == []
    assert store.purge_expired() == 1
    assert store.forget("ana", first)
    assert store.list_active("ana") == []
