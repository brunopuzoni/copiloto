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

-- Busca por palavras (full-text). tsvector é o texto já quebrado em lexemas: a
-- configuração 'portuguese' tira stopwords ("do", "a") e reduz cada palavra ao radical
-- ("roubaram" e "roubo" viram "roub"). Coluna GENERATED: o Postgres calcula sozinho a
-- cada INSERT, e o ALTER também preenche as linhas que já existem.
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS content_tsv tsvector
    GENERATED ALWAYS AS (
        to_tsvector('portuguese', title || ' ' || section || ' ' || content)
    ) STORED;

-- GIN: índice invertido (lexema -> linhas que o contêm), o tipo certo para tsvector.
CREATE INDEX IF NOT EXISTS chunks_content_tsv_gin ON chunks USING gin (content_tsv);
"""

# Pergunta em linguagem natural vira tsquery com OU entre os radicais. O padrão do
# plainto_tsquery é E, e aí "tem como não pagar a anuidade do cartão gold" só acharia
# trechos com todas essas palavras. Com OU, quem tem mais palavras ganha no ranking.
_TSQUERY = "replace(plainto_tsquery('portuguese', %(q)s)::text, '&', '|')::tsquery"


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


def search_text(
    conn: psycopg.Connection, query: str, embed_model: str, k: int = 3
) -> list[SearchResult]:
    """Os k chunks com mais palavras da pergunta, pelo full-text do Postgres.

    ts_rank_cd pontua pela frequência e proximidade dos termos. A nota não é comparável
    com a similaridade de cosseno: as duas buscas só se juntam pela posição (RRF).
    """
    rows = conn.execute(
        f"""
        WITH q AS (SELECT {_TSQUERY} AS tsq)
        SELECT doc_id, title, section, content, ts_rank_cd(content_tsv, q.tsq) AS score
        FROM chunks, q
        WHERE embed_model = %(model)s AND content_tsv @@ q.tsq
        ORDER BY score DESC, id
        LIMIT %(k)s
        """,
        {"q": query, "model": embed_model, "k": k},
    ).fetchall()
    return [SearchResult(r[0], r[1], r[2], r[3], float(r[4])) for r in rows]


def search_hybrid(
    conn: psycopg.Connection,
    query: str,
    query_vector: Vectors,
    embed_model: str,
    k: int = 3,
    candidates: int = 20,
    rrf_k: int = 60,
    text_weight: float = 1.0,
) -> list[SearchResult]:
    """Junta a busca por significado (vetor) e a por palavras (full-text) com RRF.

    Reciprocal Rank Fusion: cada busca traz seus `candidates` melhores, e cada trecho
    ganha 1 / (rrf_k + posição) em cada lista em que aparece. Soma e ordena. Só a
    posição importa, então não é preciso normalizar notas de escalas diferentes. Um
    trecho que aparece bem nas duas listas sobe; um que só uma busca acha ainda entra.
    rrf_k = 60 é o valor do artigo original; quanto maior, menos peso para o 1º lugar.

    text_weight multiplica a contribuição da lista de palavras (a vetorial pesa 1). Com
    0, o resultado é igual ao da busca vetorial; com 1, as duas listas valem o mesmo.
    """
    rows = conn.execute(
        f"""
        WITH q AS (SELECT {_TSQUERY} AS tsq),
        vetorial AS (
            SELECT id, row_number() OVER (ORDER BY embedding <=> %(v)s) AS rank, 1.0 AS weight
            FROM chunks
            WHERE embed_model = %(model)s
            ORDER BY embedding <=> %(v)s
            LIMIT %(n)s
        ),
        textual AS (
            SELECT id, row_number() OVER (ORDER BY ts_rank_cd(content_tsv, q.tsq) DESC, id)
                AS rank, %(text_weight)s AS weight
            FROM chunks, q
            WHERE embed_model = %(model)s AND content_tsv @@ q.tsq
            ORDER BY rank
            LIMIT %(n)s
        ),
        fusao AS (
            SELECT id, sum(weight / (%(rrf_k)s + rank)) AS score
            FROM (SELECT * FROM vetorial UNION ALL SELECT * FROM textual) AS listas
            GROUP BY id
        )
        SELECT c.doc_id, c.title, c.section, c.content, f.score
        FROM fusao f JOIN chunks c USING (id)
        ORDER BY f.score DESC, c.id
        LIMIT %(k)s
        """,
        {
            "q": query,
            "v": query_vector[0],
            "model": embed_model,
            "n": candidates,
            "rrf_k": rrf_k,
            "text_weight": text_weight,
            "k": k,
        },
    ).fetchall()
    return [SearchResult(r[0], r[1], r[2], r[3], float(r[4])) for r in rows]


def get_documents(
    conn: psycopg.Connection,
    doc_ids: Sequence[str],
    embed_model: str,
    scores: dict[str, float] | None = None,
) -> list[SearchResult]:
    """Todos os chunks dos documentos pedidos: na ordem de doc_ids e, dentro de cada um,
    na ordem do texto (chunk_index). O score de cada chunk é o do documento em `scores`
    (o melhor trecho dele na busca), ou 0.
    """
    rows = conn.execute(
        """
        SELECT doc_id, title, section, content
        FROM chunks
        WHERE embed_model = %(model)s AND doc_id = ANY(%(ids)s)
        ORDER BY array_position(%(ids)s, doc_id), chunk_index
        """,
        {"model": embed_model, "ids": list(doc_ids)},
    ).fetchall()
    scores = scores or {}
    return [SearchResult(r[0], r[1], r[2], r[3], scores.get(r[0], 0.0)) for r in rows]
