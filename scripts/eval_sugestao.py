"""Roda o golden set pelo mesmo fluxo do /sugestao, com o modelo de verdade.

Gasta tokens: com 14 casos sai por volta de US$ 0,004.

Uso: uv run python scripts/eval_sugestao.py [--verbose] [--out resultado.json]
"""

import json
import sys
from dataclasses import asdict
from pathlib import Path

from copiloto.config import get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.evals import ResultadoCaso, avaliar_caso, load_golden
from copiloto.llm import LLMOutputError, build_chat
from copiloto.rag import PgRetriever, sugerir

GOLDEN = Path(__file__).resolve().parent.parent / "data" / "eval" / "golden.jsonl"


def marca(ok: bool) -> str:
    return "ok " if ok else "X  "


def main() -> None:
    verbose = "--verbose" in sys.argv
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else None

    settings = get_settings()
    chat = build_chat(settings)
    retriever = PgRetriever(
        embedder=get_fastembed_provider(settings.embed_model),
        database_url=settings.database_url,
        embed_model=settings.embed_model,
    )

    casos = load_golden(GOLDEN)
    resultados: list[ResultadoCaso] = []
    registros: list[dict[str, object]] = []
    print(f"{'caso':<28} recup citou fatos")
    for caso in casos:
        try:
            gerada = sugerir(caso.pergunta, chat, retriever)
        except LLMOutputError as exc:
            print(f"{caso.id:<28} erro: {exc}")
            continue
        r = avaliar_caso(caso, gerada)
        resultados.append(r)
        registros.append({**asdict(r), "sugestao": gerada.sugestao.model_dump()})
        fatos = marca(not r.fatos_faltando)
        print(f"{caso.id:<28} {marca(r.recuperou)}   {marca(r.citou)}   {fatos}")
        if verbose and not r.passou:
            print(f"    resposta: {gerada.sugestao.resposta_cliente}")
            print(f"    confirmar: {gerada.sugestao.confirmar_antes}")
            print(f"    trechos: {[t.doc_id + ' > ' + t.section for t in gerada.trechos]}")
            if r.fatos_faltando:
                print(f"    fatos faltando: {r.fatos_faltando}")

    total = len(casos)
    passou = sum(r.passou for r in resultados)
    custo = sum(r.custo_usd for r in resultados)
    print(f"\npassou: {passou}/{total}")
    print(f"  recuperou: {sum(r.recuperou for r in resultados)}/{total}")
    print(f"  citou:     {sum(r.citou for r in resultados)}/{total}")
    print(f"  fatos:     {sum(not r.fatos_faltando for r in resultados)}/{total}")
    print(f"custo: US$ {custo:.6f}")

    if out:
        out.write_text(json.dumps(registros, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"resultado salvo em {out}")


if __name__ == "__main__":
    main()
