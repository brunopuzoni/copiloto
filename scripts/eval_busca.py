"""Avalia só a busca, sem chamar o LLM: grátis e em segundos.

Para cada caso do golden set, confere se as seções esperadas vieram nos k trechos.
Compara a busca vetorial com a híbrida em vários pesos do texto no RRF.

Com --reescrever, compara também a busca com a pergunta reescrita pelo LLM (rag.py).
Aí deixa de ser grátis: uma chamada curta por caso, menos de US$ 0,001 no total.

Com --documentos N, compara também o parent document retrieval: os k trechos só
escolhem as N políticas, que vão inteiras. Acertar fica mais fácil, mas o contexto
cresce; por isso a última linha mostra quantas palavras cada busca manda ao modelo.

Uso: uv run python scripts/eval_busca.py [--k 5] [--pesos 0.25,0.5,1] [--reescrever]
                                        [--documentos 2]
"""

import argparse
from pathlib import Path

from copiloto.config import get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.evals import carregar_golden, secoes_faltando
from copiloto.llm import build_chat
from copiloto.rag import consulta_de_busca, documentos_mais_relevantes, reescrever_pergunta
from copiloto.store import SearchResult, connect, get_documents, search, search_hybrid

GOLDEN = Path(__file__).resolve().parent.parent / "data" / "eval" / "golden.jsonl"


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument("--k", type=int, default=settings.rag_k)
    parser.add_argument(
        "--pesos", default="0.25,0.5,0.75,1", help="pesos do texto, separados por vírgula"
    )
    parser.add_argument(
        "--reescrever", action="store_true", help="compara com a pergunta reescrita (usa o LLM)"
    )
    parser.add_argument(
        "--documentos", type=int, default=0, help="compara com as N políticas inteiras"
    )
    args = parser.parse_args()
    pesos = [float(p) for p in args.pesos.split(",")]

    provider = get_fastembed_provider(settings.embed_model)
    chat = build_chat(settings) if args.reescrever else None
    casos = [c for c in carregar_golden(GOLDEN) if c.doc_esperado is not None]
    nomes = ["vetorial"] + [f"hib {p:g}" for p in pesos]
    if chat:
        nomes += ["R vetorial"] + [f"R hib {p:g}" for p in pesos]
    if args.documentos:
        nomes += [f"D{args.documentos} {n}" for n in nomes]
    custo = 0.0
    reescritas: dict[str, str] = {}
    acertos = dict.fromkeys(nomes, 0)
    palavras = dict.fromkeys(nomes, 0)

    print(f"k={args.k}, {len(casos)} casos com política esperada (fora do escopo não entram)\n")
    print(f"{'caso':<30}" + "".join(f"{n:>13}" for n in nomes))
    with connect(settings.database_url) as conn:
        for caso in casos:
            vetor = provider.embed_query(caso.pergunta)
            buscas: dict[str, list[SearchResult]] = {
                "vetorial": search(conn, vetor, settings.embed_model, args.k)
            }
            for p in pesos:
                buscas[f"hib {p:g}"] = search_hybrid(
                    conn, caso.pergunta, vetor, settings.embed_model, args.k, text_weight=p
                )
            if chat:
                r = reescrever_pergunta(chat, caso.pergunta)
                custo += r.cost_usd
                reescritas[caso.id] = r.text.strip()
                consulta = consulta_de_busca(caso.pergunta, r.text)
                vetor_r = provider.embed_query(consulta)
                buscas["R vetorial"] = search(conn, vetor_r, settings.embed_model, args.k)
                for p in pesos:
                    buscas[f"R hib {p:g}"] = search_hybrid(
                        conn, consulta, vetor_r, settings.embed_model, args.k, text_weight=p
                    )
            if args.documentos:
                for nome in list(buscas):
                    ids, scores = documentos_mais_relevantes(buscas[nome], args.documentos)
                    buscas[f"D{args.documentos} {nome}"] = get_documents(
                        conn, ids, settings.embed_model, scores
                    )
            linha = f"{caso.id:<30}"
            for nome in nomes:
                ok = not secoes_faltando(caso, buscas[nome])
                acertos[nome] += ok
                palavras[nome] += sum(len(t.content.split()) for t in buscas[nome])
                linha += f"{'ok' if ok else 'X':>13}"
            print(linha)

    print(f"\n{'recuperou':<30}" + "".join(f"{f'{acertos[n]}/{len(casos)}':>13}" for n in nomes))
    media = {n: round(palavras[n] / len(casos)) for n in nomes}
    print(f"{'palavras por pergunta':<30}" + "".join(f"{media[n]:>13}" for n in nomes))
    if chat:
        print("\nR = pergunta original + reescrita. Reescritas:")
        for caso_id, texto in reescritas.items():
            print(f"  {caso_id}: {texto}")
        print(f"custo da reescrita: US$ {custo:.6f}")


if __name__ == "__main__":
    main()
