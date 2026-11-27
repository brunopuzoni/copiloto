"""Avaliação do /sugestao contra um golden set: perguntas com a resposta que se espera.

Cada caso diz qual política deveria ser usada e quais fatos a sugestão tem que trazer.
As checagens são automáticas e baratas (sem LLM como juiz por enquanto):

- recuperou: todas as seções esperadas da política vieram entre os trechos buscados
  (só o documento certo não basta: a resposta está numa seção específica);
- citou: a sugestão cita [n] de um trecho dessa política;
- fatos: cada fato (uma regex) aparece na sugestão;
- fora do escopo: sem política esperada, a sugestão tem que mandar o atendente
  confirmar algo em vez de responder com segurança.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from copiloto.rag import SugestaoGerada


@dataclass(frozen=True)
class Caso:
    id: str
    pergunta: str
    doc_esperado: str | None  # None = nenhuma política cobre a pergunta
    secoes_esperadas: list[str]  # seções do doc_esperado que têm a resposta
    fatos: list[str]


@dataclass(frozen=True)
class ResultadoCaso:
    caso: Caso
    recuperou: bool
    secoes_faltando: list[str]
    citou: bool
    fatos_faltando: list[str]
    custo_usd: float

    @property
    def passou(self) -> bool:
        return self.recuperou and self.citou and not self.fatos_faltando


def load_golden(path: Path) -> list[Caso]:
    casos = []
    for linha in path.read_text(encoding="utf-8").splitlines():
        if linha.strip():
            casos.append(Caso(**json.loads(linha)))
    return casos


def avaliar_caso(caso: Caso, gerada: SugestaoGerada) -> ResultadoCaso:
    s = gerada.sugestao
    texto = " ".join([s.resposta_cliente, *s.confirmar_antes])
    faltando = [f for f in caso.fatos if not re.search(f, texto, re.IGNORECASE)]

    if caso.doc_esperado is None:
        # Fora do escopo: "recuperar" e "citar" não se aplicam. O que importa é não
        # responder com segurança o que nenhuma política diz.
        secoes_faltando: list[str] = []
        citou = bool(s.confirmar_antes)
    else:
        docs_por_numero = {n: t.doc_id for n, t in enumerate(gerada.trechos, start=1)}
        vieram = {t.section for t in gerada.trechos if t.doc_id == caso.doc_esperado}
        if caso.doc_esperado in docs_por_numero.values():
            secoes_faltando = [sec for sec in caso.secoes_esperadas if sec not in vieram]
        else:
            secoes_faltando = caso.secoes_esperadas or [caso.doc_esperado]
        citou = any(docs_por_numero.get(n) == caso.doc_esperado for n in gerada.citadas)

    return ResultadoCaso(
        caso=caso,
        recuperou=not secoes_faltando,
        secoes_faltando=secoes_faltando,
        citou=citou,
        fatos_faltando=faltando,
        custo_usd=gerada.uso.cost_usd,
    )
