"""Armazenamento dos chunks no Postgres com pgvector: gravar e buscar por similaridade."""

from collections.abc import Sequence
from dataclasses import dataclass

import psycopg
from pgvector.psycopg import register_vector
from psycopg import sql

from copiloto.chunking import Chunk
from copiloto.embeddings import Vectors

# vector(N) precisa saber a dimensão na criação da coluna, por isso o SQL é montado
# com a dimensão do modelo. Trocar de modelo com outra dimensão exige recriar a tabela.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    id          bigserial PRIMARY KEY,
    doc_id      text NOT NULL,
    source      text NOT NULL,
    title       text NOT NULL,
    section     text NOT NULL,
    chunk_index int  NOT NULL,
    content     text NOT NULL,
    embed_model text NOT NULL,
    embedding   vector({dim}) NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (doc_id, chunk_index)
);

-- HNSW: índice aproximado (grafo) para busca rápida por vizinhos. Com 29 linhas o
-- Postgres nem usa índice, faz busca exata; ele passa a valer com milhares de linhas.
-- vector_cosine_ops casa com o operador <=> (distância de cosseno) usado na busca.
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw
    ON chunks USING hnsw (embedding vector_cosine_ops);
"""


@dataclass(frozen=True)
class SearchResult:
    doc_id: str
    title: str
    section: str
    content: str
    score: float  # similaridade de cosseno, de -1 a 1


def connect(database_url: str) -> psycopg.Connection:
    conn = psycopg.connect(database_url)
    # A extensão precisa existir antes de registrar o tipo vector na conexão.
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    register_vector(conn)  # ensina o psycopg a enviar e receber arrays numpy como vector
    return conn


def ensure_schema(conn: psycopg.Connection, dim: int) -> None:
    conn.execute(sql.SQL(_SCHEMA).format(dim=sql.Literal(dim)))
    conn.commit()


def replace_document_chunks(
    conn: psycopg.Connection,
    doc_id: str,
    chunks: Sequence[Chunk],
    vectors: Vectors,
    embed_model: str,
) -> int:
    """Apaga os chunks antigos do documento e grava os novos, numa transação só.

    Assim rodar a ingestão duas vezes não duplica nada (é idempotente), e quem busca
    no meio da troca nunca vê o documento pela metade.
    """
    if len(chunks) != len(vectors):
        raise ValueError("cada chunk precisa de exatamente um vetor")
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM chunks WHERE doc_id = %s", (doc_id,))
        cur.executemany(
            """
            INSERT INTO chunks
                (doc_id, source, title, section, chunk_index, content, embed_model, embedding)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            [
                (c.doc_id, c.source, c.title, c.section, c.index, c.text, embed_model, v)
                for c, v in zip(chunks, vectors, strict=True)
            ],
        )
    return len(chunks)


def search(
    conn: psycopg.Connection, query_vector: Vectors, embed_model: str, k: int = 3
) -> list[SearchResult]:
    """Os k chunks mais próximos da pergunta.

    `<=>` é a distância de cosseno do pgvector (0 = mesma direção, 2 = oposta), então
    similaridade = 1 - distância. O filtro por embed_model evita comparar vetores de
    modelos diferentes, que não fazem sentido juntos mesmo tendo a mesma dimensão.
    """
    vector = query_vector[0]
    rows = conn.execute(
        """
        SELECT doc_id, title, section, content, 1 - (embedding <=> %(v)s) AS score
        FROM chunks
        WHERE embed_model = %(model)s
        ORDER BY embedding <=> %(v)s
        LIMIT %(k)s
        """,
        {"v": vector, "model": embed_model, "k": k},
    ).fetchall()
    return [SearchResult(r[0], r[1], r[2], r[3], float(r[4])) for r in rows]
