"""Roda o golden set pelo mesmo fluxo do /sugestao, com o modelo de verdade.

Gasta tokens: com 42 casos, k=5, regras e tools sai por volta de US$ 0,02. Com --juiz, cada
sugestão também passa pelo LLM juiz (juiz.py), que confere a fidelidade aos trechos.
Cada rodada é salva em data/eval/runs/ (fora do git) para comparar com as anteriores.

Com --regras, o LLM extrai os dados do caso e as regras em código decidem prazos e
valores (ADR 0007). A data de referência é o "hoje" do caso no golden, ou HOJE_PADRAO.

Com --min-passou e --min-fiel, termina com código 1 se ficar abaixo do limiar: é o que
o job manual de eval no CI usa (.github/workflows/ci.yml). Caso com erro conta como falha.

Uso: uv run python scripts/eval_sugestao.py [--k 5] [--busca hibrida] [--reescrever]
                                           [--documentos 2] [--regras] [--juiz] [--verbose]
                                           [--min-passou 38] [--min-fiel 36]
"""

import argparse
import json
import os
import sys
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

from copiloto.config import get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.evals import ResultadoCaso, avaliar_caso, limiares_nao_atingidos, load_golden
from copiloto.juiz import Julgamento, build_juiz, descrever_problemas, julgar
from copiloto.llm import ChatProvider, LLMOutputError, build_chat
from copiloto.rag import PgRetriever, sugerir
from copiloto.sistemas import SistemasMock

EVAL_DIR = Path(__file__).resolve().parent.parent / "data" / "eval"
# Data fixa para as rodadas serem comparáveis entre dias diferentes.
HOJE_PADRAO = date(2026, 12, 1)


def marca(ok: bool) -> str:
    return "ok " if ok else "X  "


def mostrar_julgamento(j: Julgamento) -> None:
    for linha in descrever_problemas(j):
        print(f"    {linha}")
    print(f"    juiz: {j.veredito.comentario}")


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument("--k", type=int, default=settings.rag_k, help="trechos por pergunta")
    parser.add_argument(
        "--busca", choices=["vetorial", "hibrida"], default=settings.rag_busca, help="tipo de busca"
    )
    parser.add_argument("--peso-texto", type=float, default=settings.rag_peso_texto)
    parser.add_argument(
        "--documentos",
        type=int,
        default=settings.rag_documentos,
        help="manda as N políticas inteiras dos trechos achados (0 = só os trechos)",
    )
    parser.add_argument(
        "--reescrever",
        action=argparse.BooleanOptionalAction,
        default=settings.rag_reescrever,
        help="reescreve a pergunta nos termos das políticas antes da busca",
    )
    parser.add_argument(
        "--regras",
        action=argparse.BooleanOptionalAction,
        default=settings.rag_regras,
        help="extrai os dados do caso e decide prazos e valores em código",
    )
    parser.add_argument(
        "--ferramentas",
        action=argparse.BooleanOptionalAction,
        default=settings.rag_ferramentas,
        help="com --regras, a extração consulta os sistemas mock via tool calling",
    )
    parser.add_argument("--juiz", action="store_true", help="julga a fidelidade com um LLM")
    parser.add_argument("--juiz-modelo", default=settings.juiz_model)
    parser.add_argument("--verbose", action="store_true", help="mostra os casos que falharam")
    parser.add_argument("--min-passou", type=int, help="falha (código 1) abaixo disto")
    parser.add_argument("--min-fiel", type=int, help="falha (código 1) abaixo disto; exige --juiz")
    args = parser.parse_args()

    chat = build_chat(settings)
    juiz: ChatProvider | None = build_juiz(settings, args.juiz_modelo) if args.juiz else None
    retriever = PgRetriever(
        embedder=get_fastembed_provider(settings.embed_model),
        database_url=settings.database_url,
        embed_model=settings.embed_model,
        busca=args.busca,
        peso_texto=args.peso_texto,
        documentos=args.documentos,
    )

    ferramentas = SistemasMock.carregar().ferramentas() if args.ferramentas else []
    casos = load_golden(EVAL_DIR / "golden.jsonl")
    resultados: list[ResultadoCaso] = []
    julgamentos: list[Julgamento] = []
    registros: list[dict[str, object]] = []
    print(f"k={args.k} busca={args.busca} peso_texto={args.peso_texto:g}", end="")
    print(" reescrita" if args.reescrever else "", end="")
    print(f" documentos={args.documentos}" if args.documentos else "", end="")
    print(" regras" if args.regras else "", end="")
    print(" ferramentas" if args.regras and args.ferramentas else "", end="")
    print(f" juiz={args.juiz_modelo}" if juiz else "")
    print(f"{'caso':<28} recup citou fatos" + (" fiel" if juiz else ""))
    for caso in casos:
        try:
            hoje = date.fromisoformat(caso.hoje) if caso.hoje else HOJE_PADRAO
            gerada = sugerir(
                caso.pergunta,
                chat,
                retriever,
                args.k,
                args.reescrever,
                regras=args.regras,
                hoje=hoje,
                ferramentas=ferramentas,
                limiar_fora_do_escopo=settings.rag_limiar_fora_do_escopo if args.regras else None,
            )
            julgamento = (
                julgar(juiz, gerada.mensagem, gerada.trechos, gerada.sugestao, gerada.fatos)
                if juiz
                else None
            )
        except LLMOutputError as exc:
            print(f"{caso.id:<28} erro: {exc}")
            continue
        r = avaliar_caso(caso, gerada)
        resultados.append(r)
        trechos = [f"{t.doc_id} > {t.section}" for t in gerada.trechos]
        registro: dict[str, object] = {
            **asdict(r),
            "trechos": trechos,
            "trechos_texto": [t.content for t in gerada.trechos],
            "sugestao": gerada.sugestao.model_dump(),
            "consulta": gerada.consulta,
            "regenerada": gerada.regenerada,
            "cache_read_tokens": gerada.uso.cache_read_tokens,
            "input_tokens": gerada.uso.input_tokens,
            "abertura_categorica": gerada.abertura_categorica,
            "contradicoes": gerada.contradicoes,
            "extracao": gerada.extracao.model_dump(mode="json") if gerada.extracao else None,
            "decisoes": [asdict(d) for d in gerada.decisoes],
            "fatos": gerada.fatos,
            "fora_do_escopo": gerada.fora_do_escopo,
            "pii": gerada.pii,
            "chamadas": [
                {
                    "nome": c.nome,
                    "entrada": c.entrada.model_dump(),
                    "resultado": c.resultado.model_dump(mode="json"),
                }
                for c in gerada.chamadas
            ],
        }
        linha = (
            f"{caso.id:<28} {marca(r.recuperou)}   {marca(r.citou)}   {marca(not r.fatos_faltando)}"
        )
        if julgamento:
            julgamentos.append(julgamento)
            registro["juiz"] = {
                **julgamento.veredito.model_dump(),
                "fiel": julgamento.fiel,
                "descartados": len(julgamento.descartados),
                "custo_usd": julgamento.uso.cost_usd,
            }
            linha += f"  {marca(julgamento.fiel)} {len(julgamento.leves)} leve(s)"
        if gerada.fora_do_escopo:
            linha += "  (fora do escopo: resposta padrão)"
        if gerada.regenerada:
            linha += "  (gerada de novo)"
            if gerada.abertura_categorica or gerada.contradicoes:
                linha += " [insistiu]"
        registros.append(registro)
        print(linha)
        tem_problema = bool(julgamento and julgamento.problemas)
        if args.verbose and (not r.passou or tem_problema):
            print(f"    resposta: {gerada.sugestao.resposta_cliente}")
            print(f"    confirmar: {gerada.sugestao.confirmar_antes}")
            print(f"    trechos: {trechos}")
            for c in gerada.chamadas:
                print(f"    tool: {c.nome}({c.entrada.model_dump()})")
            for d in gerada.decisoes:
                print(f"    regra: {d.politica} > {d.regra}: {d.resultado}")
            if r.secoes_faltando:
                print(f"    seções faltando: {r.secoes_faltando}")
            if r.fatos_faltando:
                print(f"    fatos faltando: {r.fatos_faltando}")
            if julgamento and julgamento.problemas:
                mostrar_julgamento(julgamento)

    total = len(casos)
    custo = sum(r.custo_usd for r in resultados)
    print(f"\npassou: {sum(r.passou for r in resultados)}/{total}")
    print(f"  recuperou: {sum(r.recuperou for r in resultados)}/{total}")
    print(f"  citou:     {sum(r.citou for r in resultados)}/{total}")
    print(f"  fatos:     {sum(not r.fatos_faltando for r in resultados)}/{total}")
    regeneradas = sum(bool(reg["regenerada"]) for reg in registros)
    extracoes = sum(reg["extracao"] is not None for reg in registros)
    chamadas = len(resultados) + regeneradas + extracoes
    print(f"custo do copiloto: US$ {custo:.6f} ({chamadas} chamadas, {extracoes} extrações)")
    print(f"geradas de novo (sim/não ou contradição): {regeneradas}")
    insistiram = sum(bool(reg["contradicoes"]) for reg in registros)
    print(f"contradições com os fatos que sobraram: {insistiram}")
    lidos = sum(int(str(reg["cache_read_tokens"])) for reg in registros)
    entrada = sum(int(str(reg["input_tokens"])) for reg in registros)
    print(f"tokens de entrada do copiloto: {entrada} sem cache + {lidos} lidos do cache")
    if julgamentos:
        custo_juiz = sum(j.uso.cost_usd for j in julgamentos)
        print(f"fiel (juiz, nenhum grave): {sum(j.fiel for j in julgamentos)}/{len(julgamentos)}")
        print(f"problemas leves: {sum(len(j.leves) for j in julgamentos)}")
        print(f"custo do juiz: US$ {custo_juiz:.6f}")

    sufixo = f"-peso{args.peso_texto:g}" if args.busca == "hibrida" else ""
    sufixo += "-reesc" if args.reescrever else ""
    sufixo += f"-docs{args.documentos}" if args.documentos else ""
    sufixo += "-regras" if args.regras else ""
    sufixo += "-tools" if args.regras and args.ferramentas else ""
    sufixo += "-juiz" if juiz else ""
    runs = EVAL_DIR / "runs"
    runs.mkdir(exist_ok=True)
    out = runs / f"{datetime.now():%Y%m%d-%H%M%S}-k{args.k}-{args.busca}{sufixo}.json"
    out.write_text(json.dumps(registros, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"resultado salvo em {out.relative_to(EVAL_DIR.parent.parent)}")

    passou = sum(r.passou for r in resultados)
    fiel = sum(j.fiel for j in julgamentos)
    falhas = limiares_nao_atingidos(passou, fiel, args.min_passou, args.min_fiel, bool(juiz))
    resumo = os.environ.get("GITHUB_STEP_SUMMARY")
    if resumo:
        with open(resumo, "a", encoding="utf-8") as f:
            f.write(f"## Eval do /sugestao\n\n- passou: {passou}/{total}\n")
            if juiz:
                f.write(f"- fiel: {fiel}/{total}\n")
            f.write(f"- custo: US$ {custo + sum(j.uso.cost_usd for j in julgamentos):.4f}\n")
            for falha in falhas:
                f.write(f"- **abaixo do limiar**: {falha}\n")
    if falhas:
        for falha in falhas:
            print(f"abaixo do limiar: {falha}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
