"""Avalia só a busca, sem chamar o LLM: grátis e em segundos.

Para cada caso do golden set, confere se as seções esperadas vieram nos k trechos.
Compara a busca vetorial com a híbrida em vários pesos do texto no RRF.

Uso: uv run python scripts/eval_busca.py [--k 5] [--pesos 0.25,0.5,1]
"""

import argparse
from pathlib import Path

from copiloto.config import get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.evals import load_golden, secoes_faltando
from copiloto.store import SearchResult, connect, search, search_hybrid

GOLDEN = Path(__file__).resolve().parent.parent / "data" / "eval" / "golden.jsonl"


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument("--k", type=int, default=settings.rag_k)
    parser.add_argument(
        "--pesos", default="0.25,0.5,0.75,1", help="pesos do texto, separados por vírgula"
    )
    args = parser.parse_args()
    pesos = [float(p) for p in args.pesos.split(",")]

    provider = get_fastembed_provider(settings.embed_model)
    casos = [c for c in load_golden(GOLDEN) if c.doc_esperado is not None]
    nomes = ["vetorial"] + [f"hib {p:g}" for p in pesos]
    acertos = dict.fromkeys(nomes, 0)

    print(f"k={args.k}, {len(casos)} casos com política esperada (fora do escopo não entram)\n")
    print(f"{'caso':<28}" + "".join(f"{n:>10}" for n in nomes))
    with connect(settings.database_url) as conn:
        for caso in casos:
            vetor = provider.embed_query(caso.pergunta)
            buscas: dict[str, list[SearchResult]] = {
                "vetorial": search(conn, vetor, settings.embed_model, args.k)
            }
            for p in pesos:
                buscas[f"hib {p:g}"] = search_hybrid(
                    conn, caso.pergunta, vetor, settings.embed_model, args.k, peso_texto=p
                )
            linha = f"{caso.id:<28}"
            for nome in nomes:
                ok = not secoes_faltando(caso, buscas[nome])
                acertos[nome] += ok
                linha += f"{'ok' if ok else 'X':>10}"
            print(linha)

    print(f"\n{'recuperou':<28}" + "".join(f"{f'{acertos[n]}/{len(casos)}':>10}" for n in nomes))


if __name__ == "__main__":
    main()
