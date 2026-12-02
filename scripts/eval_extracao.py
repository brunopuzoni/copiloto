"""Mede a extração sozinha: cada mensagem de data/eval/extracao.jsonl tem os campos
esperados, e o script confere campo a campo o que sai de `extrair` (já convertido e com
as datas resolvidas, que é o que as regras recebem).

Um erro de extração vira um fato errado com cara de certo na sugestão (ADR 0007), por
isso a extração tem a própria régua. Gasta ~US$ 0,003 por rodada (16 chamadas curtas).

Uso: uv run python scripts/eval_extracao.py
"""

import json
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from copiloto.config import get_settings
from copiloto.evals import carregar_casos_extracao, comparar_extracao
from copiloto.extracao import extrair
from copiloto.llm import LLMOutputError, build_chat

EVAL_DIR = Path(__file__).resolve().parent.parent / "data" / "eval"
HOJE_PADRAO = date(2026, 12, 1)


def main() -> None:
    chat = build_chat(get_settings())
    casos = carregar_casos_extracao(EVAL_DIR / "extracao.jsonl")
    certos: Counter[str] = Counter()
    total: Counter[str] = Counter()
    casos_ok, custo = 0, 0.0
    registros = []
    for caso in casos:
        hoje = date.fromisoformat(caso.hoje) if caso.hoje else HOJE_PADRAO
        try:
            extraida = extrair(chat, caso.mensagem, hoje)
        except LLMOutputError as exc:
            print(f"{caso.id:<28} erro: {exc}")
            continue
        custo += extraida.uso.cost_usd
        acertos = comparar_extracao(caso.esperado, extraida.fatos)
        for campo, ok in acertos.items():
            total[campo] += 1
            certos[campo] += ok
        erros = [c for c, ok in acertos.items() if not ok]
        casos_ok += not erros
        print(f"{caso.id:<28} {'ok' if not erros else 'X '}", end="")
        for campo in erros:
            obtido = getattr(extraida.fatos, campo)
            print(f"  {campo}: esperado {caso.esperado[campo]!r}, veio {obtido!r}", end="")
        print()
        registros.append(
            {
                "caso": caso.id,
                "acertos": acertos,
                "extracao": extraida.extracao.model_dump(mode="json"),
            }
        )

    print(f"\ncasos sem erro: {casos_ok}/{len(casos)}")
    for campo in sorted(total):
        print(f"  {campo:<26} {certos[campo]}/{total[campo]}")
    print(f"campos: {sum(certos.values())}/{sum(total.values())}")
    print(f"custo: US$ {custo:.6f}")
    out = EVAL_DIR / "runs" / f"{datetime.now():%Y%m%d-%H%M%S}-extracao.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(registros, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"resultado salvo em {out.relative_to(EVAL_DIR.parent.parent)}")


if __name__ == "__main__":
    main()
