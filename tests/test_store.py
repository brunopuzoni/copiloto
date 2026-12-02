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
from copiloto.store import (
    connect,
    ensure_schema,
    get_documents,
    replace_document_chunks,
    search,
    search_hybrid,
    search_text,
)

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


def test_text_search_finds_the_table_by_its_words(conn: psycopg.Connection) -> None:
    ingest(conn, FakeEmbeddingProvider())

    # "anuidade" e "gold" só aparecem na tabela de anuidade: é o caso em que a busca
    # vetorial com o modelo real falhou e a busca por palavras acerta.
    results = search_text(conn, "tem como não pagar a anuidade do cartão gold?", MODEL, k=3)

    assert (results[0].doc_id, results[0].section) == ("POL-CART-006", "Anuidade")


def test_text_search_matches_word_variations(conn: psycopg.Connection) -> None:
    ingest(conn, FakeEmbeddingProvider())

    # "roubaram" e "roubo" viram o mesmo radical ("roub") na configuração portuguese.
    sections = {r.section for r in search_text(conn, "me roubaram", MODEL, k=10)}

    assert "Segunda via" in sections


def test_text_search_with_only_stopwords_returns_nothing(conn: psycopg.Connection) -> None:
    ingest(conn, FakeEmbeddingProvider())

    assert search_text(conn, "o que de para com", MODEL) == []


def test_hybrid_search_merges_both_lists_without_duplicates(conn: psycopg.Connection) -> None:
    provider = FakeEmbeddingProvider()
    ingest(conn, provider)
    pergunta = "tem como não pagar a anuidade do cartão gold?"

    results = search_hybrid(conn, pergunta, provider.embed_query(pergunta), MODEL, k=5)

    keys = [(r.doc_id, r.section, r.content) for r in results]
    assert len(keys) == len(set(keys)) == 5
    assert (results[0].doc_id, results[0].section) == ("POL-CART-006", "Anuidade")
    # RRF: notas pela posição, então o máximo é 2 / (60 + 1), 1º lugar nas duas listas.
    assert all(0 < r.score <= 2 / 61 for r in results)


def test_hybrid_search_with_zero_text_weight_matches_vector_search(
    conn: psycopg.Connection,
) -> None:
    provider = FakeEmbeddingProvider()
    ingest(conn, provider)
    pergunta = "quanto tempo demora o estorno de uma compra cancelada?"
    vetor = provider.embed_query(pergunta)

    hibrida = search_hybrid(conn, pergunta, vetor, MODEL, k=5, text_weight=0)
    vetorial = search(conn, vetor, MODEL, k=5)

    assert [(r.doc_id, r.section) for r in hibrida] == [(r.doc_id, r.section) for r in vetorial]


def test_get_documents_returns_whole_policies_in_the_requested_order(
    conn: psycopg.Connection,
) -> None:
    ingest(conn, FakeEmbeddingProvider())

    docs = get_documents(conn, ["POL-CART-003", "POL-CART-001"], MODEL, {"POL-CART-003": 0.7})

    secoes_003 = [d.section for d in docs if d.doc_id == "POL-CART-003"]
    n = len(secoes_003)
    assert [d.doc_id for d in docs[:n]] == ["POL-CART-003"] * n  # a primeira vem toda antes
    assert secoes_003[:3] == ["Quando se aplica", "Contato prévio com a loja", "Prazos"]
    assert {d.doc_id for d in docs} == {"POL-CART-003", "POL-CART-001"}
    assert docs[0].score == 0.7
    assert docs[-1].score == 0.0
