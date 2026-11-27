"""Testes contra um Postgres de verdade. Pulam se o banco não estiver no ar.

Cada teste roda num schema próprio, criado e apagado na hora, para não mexer na
tabela que a ingestão usa.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

from copiloto.chunking import chunk_by_section, load_documents
from copiloto.config import Settings
from copiloto.embeddings import FakeEmbeddingProvider
from copiloto.store import connect, ensure_schema, replace_document_chunks, search

DOCS_DIR = Path(__file__).resolve().parent.parent / "data" / "docs"
MODEL = "fake"


@pytest.fixture
def conn() -> Iterator[psycopg.Connection]:
    try:
        connection = connect(Settings().database_url)
    except psycopg.OperationalError:
        pytest.skip("Postgres fora do ar (rode: docker compose up -d)")
    schema = f"test_{uuid.uuid4().hex[:8]}"
    connection.execute(f"CREATE SCHEMA {schema}")
    connection.execute(f"SET search_path TO {schema}, public")
    connection.commit()
    yield connection
    connection.rollback()
    connection.execute(f"DROP SCHEMA {schema} CASCADE")
    connection.commit()
    connection.close()


def ingest(conn: psycopg.Connection, provider: FakeEmbeddingProvider) -> int:
    ensure_schema(conn, provider.dim)
    total = 0
    for doc in load_documents(DOCS_DIR):
        chunks = chunk_by_section(doc)
        vectors = provider.embed_documents([c.embedding_text() for c in chunks])
        total += replace_document_chunks(conn, doc.doc_id, chunks, vectors, MODEL)
    return total


def count(conn: psycopg.Connection) -> int:
    row = conn.execute("SELECT count(*) FROM chunks").fetchone()
    assert row is not None
    return int(row[0])


def test_ingest_is_idempotent(conn: psycopg.Connection) -> None:
    provider = FakeEmbeddingProvider()

    first = ingest(conn, provider)
    ingest(conn, provider)

    assert first == 29
    assert count(conn) == 29


def test_search_returns_k_results_ordered_by_score(conn: psycopg.Connection) -> None:
    provider = FakeEmbeddingProvider()
    ingest(conn, provider)

    results = search(conn, provider.embed_query("anuidade do cartão gold"), MODEL, k=3)

    assert len(results) == 3
    assert results[0].doc_id == "POL-CART-006"
    assert [r.score for r in results] == sorted([r.score for r in results], reverse=True)


def test_search_ignores_other_models(conn: psycopg.Connection) -> None:
    provider = FakeEmbeddingProvider()
    ingest(conn, provider)

    results = search(conn, provider.embed_query("anuidade"), "outro-modelo", k=3)

    assert results == []
