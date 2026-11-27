"""Busca os trechos mais parecidos com a pergunta, direto no pgvector.

Uso: uv run python scripts/search.py "sua pergunta" [k]
"""

import sys

from copiloto.config import get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.store import connect, search


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit('uso: uv run python scripts/search.py "sua pergunta" [k]')
    pergunta = sys.argv[1]
    k = int(sys.argv[2]) if len(sys.argv) > 2 else 3

    settings = get_settings()
    provider = get_fastembed_provider(settings.embed_model)
    with connect(settings.database_url) as conn:
        resultados = search(conn, provider.embed_query(pergunta), settings.embed_model, k)

    print(f'"{pergunta}" (top {k})\n')
    for r in resultados:
        print(f"{r.score:.2f}  {r.doc_id} > {r.section}")
        print(f"      {r.content[:120]}...\n")


if __name__ == "__main__":
    main()
