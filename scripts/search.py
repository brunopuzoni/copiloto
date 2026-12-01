"""Mostra, para uma pergunta, o que cada busca traz: vetorial, por palavras e híbrida.

Uso: uv run python scripts/search.py "sua pergunta" [k]
"""

import sys

from copiloto.config import get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.store import SearchResult, connect, search, search_hybrid, search_text


def mostrar(nome: str, resultados: list[SearchResult]) -> None:
    print(f"\n{nome}")
    if not resultados:
        print("  (nada)")
    for r in resultados:
        print(f"  {r.score:.3f}  {r.doc_id} > {r.section}")


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit('uso: uv run python scripts/search.py "sua pergunta" [k]')
    pergunta = sys.argv[1]
    k = int(sys.argv[2]) if len(sys.argv) > 2 else 5

    settings = get_settings()
    provider = get_fastembed_provider(settings.embed_model)
    vetor = provider.embed_query(pergunta)
    with connect(settings.database_url) as conn:
        termos = conn.execute(
            "SELECT replace(plainto_tsquery('portuguese', %s)::text, '&', '|')", (pergunta,)
        ).fetchone()
        print(f'"{pergunta}" (top {k})')
        print(f"termos do full-text: {termos[0] if termos else ''}")
        mostrar("vetorial (cosseno)", search(conn, vetor, settings.embed_model, k))
        mostrar("palavras (ts_rank_cd)", search_text(conn, pergunta, settings.embed_model, k))
        mostrar("híbrida (RRF)", search_hybrid(conn, pergunta, vetor, settings.embed_model, k))


if __name__ == "__main__":
    main()
