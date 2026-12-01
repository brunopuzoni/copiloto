"""Roda o golden set pelo mesmo fluxo do /sugestao, com o modelo de verdade.

Gasta tokens: com 14 casos e k=3 sai por volta de US$ 0,004.
Cada rodada é salva em data/eval/runs/ (fora do git) para comparar com as anteriores.

Uso: uv run python scripts/eval_sugestao.py [--k 5] [--busca hibrida] [--verbose]
"""

import argparse
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from copiloto.config import get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.evals import ResultadoCaso, avaliar_caso, load_golden
from copiloto.llm import LLMOutputError, build_chat
from copiloto.rag import PgRetriever, sugerir

EVAL_DIR = Path(__file__).resolve().parent.parent / "data" / "eval"


def marca(ok: bool) -> str:
    return "ok " if ok else "X  "


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument("--k", type=int, default=settings.rag_k, help="trechos por pergunta")
    parser.add_argument(
        "--busca", choices=["vetorial", "hibrida"], default=settings.rag_busca, help="tipo de busca"
    )
    parser.add_argument("--peso-texto", type=float, default=settings.rag_peso_texto)
    parser.add_argument("--verbose", action="store_true", help="mostra os casos que falharam")
    args = parser.parse_args()

    chat = build_chat(settings)
    retriever = PgRetriever(
        embedder=get_fastembed_provider(settings.embed_model),
        database_url=settings.database_url,
        embed_model=settings.embed_model,
        busca=args.busca,
        peso_texto=args.peso_texto,
    )

    casos = load_golden(EVAL_DIR / "golden.jsonl")
    resultados: list[ResultadoCaso] = []
    registros: list[dict[str, object]] = []
    print(f"k={args.k} busca={args.busca} peso_texto={args.peso_texto:g}")
    print(f"{'caso':<28} recup citou fatos")
    for caso in casos:
        try:
            gerada = sugerir(caso.pergunta, chat, retriever, args.k)
        except LLMOutputError as exc:
            print(f"{caso.id:<28} erro: {exc}")
            continue
        r = avaliar_caso(caso, gerada)
        resultados.append(r)
        trechos = [f"{t.doc_id} > {t.section}" for t in gerada.trechos]
        registros.append(
            {**asdict(r), "trechos": trechos, "sugestao": gerada.sugestao.model_dump()}
        )
        fatos = marca(not r.fatos_faltando)
        print(f"{caso.id:<28} {marca(r.recuperou)}   {marca(r.citou)}   {fatos}")
        if args.verbose and not r.passou:
            print(f"    resposta: {gerada.sugestao.resposta_cliente}")
            print(f"    confirmar: {gerada.sugestao.confirmar_antes}")
            print(f"    trechos: {trechos}")
            if r.secoes_faltando:
                print(f"    seções faltando: {r.secoes_faltando}")
            if r.fatos_faltando:
                print(f"    fatos faltando: {r.fatos_faltando}")

    total = len(casos)
    custo = sum(r.custo_usd for r in resultados)
    print(f"\npassou: {sum(r.passou for r in resultados)}/{total}")
    print(f"  recuperou: {sum(r.recuperou for r in resultados)}/{total}")
    print(f"  citou:     {sum(r.citou for r in resultados)}/{total}")
    print(f"  fatos:     {sum(not r.fatos_faltando for r in resultados)}/{total}")
    print(f"custo: US$ {custo:.6f} ({len(resultados)} chamadas)")

    sufixo = f"-peso{args.peso_texto:g}" if args.busca == "hibrida" else ""
    runs = EVAL_DIR / "runs"
    runs.mkdir(exist_ok=True)
    out = runs / f"{datetime.now():%Y%m%d-%H%M%S}-k{args.k}-{args.busca}{sufixo}.json"
    out.write_text(json.dumps(registros, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"resultado salvo em {out.relative_to(EVAL_DIR.parent.parent)}")


if __name__ == "__main__":
    main()
