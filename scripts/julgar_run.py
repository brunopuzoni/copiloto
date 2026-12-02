"""Passa uma rodada já salva pelo LLM juiz, sem gerar as sugestões de novo.

Serve para calibrar o juiz: rodadas que a gente já leu e sabe onde estão os problemas
viram o teste do próprio juiz. Se ele não pega um erro que a gente viu, não dá para
confiar nele nos casos que a gente não leu.

Com --repeticoes N, julga cada caso N vezes e mostra onde o juiz discorda de si mesmo.
Esse é o ruído da métrica: uma diferença entre rodadas menor que ele não quer dizer nada.

Rodadas antigas não guardavam o texto dos trechos, só "DOC > seção". Nesse caso o texto
é remontado a partir de data/docs/ com o mesmo chunking da ingestão (se uma seção
virou dois chunks, os dois entram).

Uso: uv run python scripts/julgar_run.py data/eval/runs/ARQUIVO.json [--repeticoes 2]
     [--modelo claude-sonnet-5-5]
"""

import argparse
import json
from pathlib import Path
from typing import Any

from copiloto.chunking import chunk_by_section, load_documents
from copiloto.config import get_settings
from copiloto.juiz import Julgamento, criar_juiz, descrever_problemas, julgar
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
    parser.add_argument("--repeticoes", type=int, default=1)
    args = parser.parse_args()

    juiz = criar_juiz(settings, args.modelo)
    registros = json.loads(args.run.read_text(encoding="utf-8"))
    n = args.repeticoes
    print(f"juiz={args.modelo} rodada={args.run.name} repetições={n}\n")

    fieis_por_rep = [0] * n
    leves_por_rep = [0] * n
    instaveis: list[str] = []
    custo = 0.0
    for registro in registros:
        caso = registro["caso"]
        sugestao = SugestaoModelo(**registro["sugestao"])
        trechos = remontar_trechos(registro)
        julgamentos: list[Julgamento] = []
        for i in range(n):
            j = julgar(juiz, caso["pergunta"], trechos, sugestao, registro.get("fatos", ""))
            julgamentos.append(j)
            fieis_por_rep[i] += j.fiel
            leves_por_rep[i] += len(j.leves)
            custo += j.uso.cost_usd
        marcas = " ".join("fiel" if j.fiel else "X" for j in julgamentos)
        if len({j.fiel for j in julgamentos}) > 1:
            instaveis.append(caso["id"])
            marcas += "   <- o juiz discordou de si mesmo"
        print(f"{caso['id']:<28} {marcas}")
        for i, j in enumerate(julgamentos, start=1):
            for linha in descrever_problemas(j):
                print(f"    [{i}] {linha}")
            if not j.veredito.responde_a_pergunta:
                print(f"    [{i}] não responde à pergunta")

    total = len(registros)
    print(
        "\nfiel (nenhum grave) por repetição: " + ", ".join(f"{f}/{total}" for f in fieis_por_rep)
    )
    print("problemas leves por repetição:     " + ", ".join(str(x) for x in leves_por_rep))
    if n > 1:
        print(f"casos em que o juiz mudou de ideia: {len(instaveis)} {instaveis}")
    print(f"custo do juiz: US$ {custo:.6f}")


if __name__ == "__main__":
    main()
