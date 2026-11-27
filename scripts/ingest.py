"""Lê data/docs/, faz o chunking por seção, gera os embeddings e grava no pgvector.

Pode rodar quantas vezes quiser: cada documento é substituído, nunca duplicado.
Antes: docker compose up -d
Uso: uv run python scripts/ingest.py
"""

import time
from pathlib import Path

from copiloto.chunking import chunk_by_section, load_documents
from copiloto.config import get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.store import connect, ensure_schema, replace_document_chunks

DOCS_DIR = Path(__file__).resolve().parent.parent / "data" / "docs"


def main() -> None:
    settings = get_settings()
    inicio = time.perf_counter()
    provider = get_fastembed_provider(settings.embed_model)

    with connect(settings.database_url) as conn:
        ensure_schema(conn, provider.dim)
        total = 0
        for doc in load_documents(DOCS_DIR):
            chunks = chunk_by_section(doc)
            vectors = provider.embed_documents([c.embedding_text() for c in chunks])
            total += replace_document_chunks(
                conn, doc.doc_id, chunks, vectors, settings.embed_model
            )
            print(f"  {doc.doc_id}: {len(chunks)} chunks ({doc.source})")

    print(f"\n{total} chunks gravados em {time.perf_counter() - inicio:.1f}s")


if __name__ == "__main__":
    main()
