"""Passa uma rodada já salva pelo LLM juiz, sem gerar as sugestões de novo.

Serve para calibrar o juiz: rodadas que a gente já leu e sabe onde estão os problemas
viram o teste do próprio juiz. Se ele não pega um erro que a gente viu, não dá para
confiar nele nos casos que a gente não leu.

Rodadas antigas não guardavam o texto dos trechos, só "DOC > seção". Nesse caso o texto
é remontado a partir de data/docs/ com o mesmo chunking da ingestão (se uma seção
virou dois chunks, os dois entram).

Uso: uv run python scripts/julgar_run.py data/eval/runs/ARQUIVO.json [--modelo claude-sonnet-5-5]
"""

import argparse
import json
from pathlib import Path
from typing import Any

from copiloto.chunking import chunk_by_section, load_documents
from copiloto.config import get_settings
from copiloto.juiz import build_juiz, julgar
from copiloto.rag import SugestaoModelo
from copiloto.store import SearchResult

DOCS_DIR = Path(__file__).resolve().parent.parent / "data" / "docs"


def remontar_trechos(registro: dict[str, Any]) -> list[SearchResult]:
    rotulos: list[str] = registro["trechos"]
    textos: list[str] | None = registro.get("trechos_texto")
    if textos is not None:
        return [
            SearchResult(rotulo.split(" > ", 1)[0], "", rotulo.split(" > ", 1)[1], texto, 0.0)
            for rotulo, texto in zip(rotulos, textos, strict=True)
        ]
    por_secao: dict[tuple[str, str], list[str]] = {}
    titulos: dict[str, str] = {}
    for doc in load_documents(DOCS_DIR):
        titulos[doc.doc_id] = doc.title
        for chunk in chunk_by_section(doc):
            por_secao.setdefault((chunk.doc_id, chunk.section), []).append(chunk.text)
    trechos = []
    for rotulo in rotulos:
        doc_id, secao = rotulo.split(" > ", 1)
        texto = "\n".join(por_secao[(doc_id, secao)])
        trechos.append(SearchResult(doc_id, titulos[doc_id], secao, texto, 0.0))
    return trechos


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("--modelo", default=settings.juiz_model)
    args = parser.parse_args()

    juiz = build_juiz(settings, args.modelo)
    registros = json.loads(args.run.read_text(encoding="utf-8"))
    print(f"juiz={args.modelo} rodada={args.run.name}\n")

    fieis = 0
    custo = 0.0
    for registro in registros:
        caso = registro["caso"]
        sugestao = SugestaoModelo(**registro["sugestao"])
        j = julgar(juiz, caso["pergunta"], remontar_trechos(registro), sugestao)
        fieis += j.fiel
        custo += j.uso.cost_usd
        print(f"{caso['id']:<28} {'fiel' if j.fiel else 'X'}")
        for item in j.veredito.afirmacoes_sem_suporte:
            print(f"    sem suporte: {item}")
        for item in j.veredito.contradicoes:
            print(f"    contradição: {item}")
        if not j.veredito.responde_a_pergunta:
            print("    não responde à pergunta")

    print(f"\nfiel: {fieis}/{len(registros)}")
    print(f"custo do juiz: US$ {custo:.6f}")


if __name__ == "__main__":
    main()
