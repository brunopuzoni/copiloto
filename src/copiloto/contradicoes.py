"""Checagem em código: a resposta ao cliente contradiz um fato decidido pelas regras?

O prompt já diz para não contradizer os fatos, mas o modelo às vezes acrescenta uma
condição que o fato não tem ("o cartão virtual depende do motivo do bloqueio") ou repete
a regra geral onde o fato já decidiu o contrário ("crédito provisório em 2 dias úteis"
para uma compra fora do prazo). Aqui, cada resultado de regra tem padrões do que a
resposta não pode afirmar. A checagem é por frase: a frase precisa casar com o padrão e
não ter negação ("não", "sem"...) nem uma das exceções. É de propósito estreita: um
falso positivo custa uma chamada a mais; um falso negativo é o que já acontecia.

Só olha resposta_cliente: confirmar_antes fala com o atendente e pode discutir a regra.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from copiloto.regras import Decisao

_NEGACAO = re.compile(r"\b(não|nao|sem|nenhum|nenhuma|nem)\b", re.IGNORECASE)
_FIM_DE_FRASE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Checagem:
    descricao: str  # vai na nota de revisão e no aviso: o que a resposta afirmou
    padrao: re.Pattern[str]
    exceto: re.Pattern[str] | None = None  # frase que casa com isto não conta
    ignora_negacao: bool = False  # True: conta mesmo com "não" na frase


def _re(padrao: str) -> re.Pattern[str]:
    return re.compile(padrao, re.IGNORECASE)


_CREDITO = r"cr[ée]dito provis[óo]rio"

# (política, regra, resultado) -> o que a resposta não pode afirmar.
CHECAGENS: dict[tuple[str, str, str], list[Checagem]] = {
    ("POL-CART-001", "Prazo para contestar", "fora_do_prazo"): [
        Checagem(
            "disse que a compra ainda está no prazo, mas passou dos 90 dias",
            _re(r"dentro do prazo|ainda (d[áa]|é poss[íi]vel|pode)"),
            exceto=_re(r"supervis"),  # "ainda pode, com aprovação da supervisão" é certo
        ),
    ],
    ("POL-CART-001", "Prazo para contestar", "dentro_do_prazo"): [
        Checagem(
            "disse que o prazo passou, mas a compra está dentro dos 90 dias",
            _re(r"(fora|passou|ultrapass\w*|expirou|venceu)\W+(\w+\W+){0,3}prazo"),
            exceto=_re(r"\bse\b|depois d|ap[óo]s"),
        ),
    ],
    ("POL-CART-001", "Crédito provisório", "sem_credito_provisorio"): [
        Checagem(
            "prometeu crédito provisório, mas fora do prazo ele não se aplica",
            _re(_CREDITO),
        ),
    ],
    ("POL-CART-003", "Crédito provisório e resposta", "sem_credito_provisorio"): [
        Checagem(
            "prometeu crédito provisório, mas a disputa não tem crédito provisório",
            _re(_CREDITO),
        ),
    ],
    ("POL-CART-001", "Crédito provisório", "depende_da_analise"): [
        Checagem(
            "prometeu crédito provisório em 2 dias úteis, mas acima de R$ 1.000,00 ele "
            "depende da análise inicial",
            _re(rf"{_CREDITO}[^.]*2 dias [úu]teis|2 dias [úu]teis[^.]*{_CREDITO}"),
            exceto=_re(r"at[ée] R\$ ?1\.000|acima"),
        ),
    ],
    ("POL-CART-002", "Segunda via", "informar"): [
        Checagem(
            "pôs uma condição no cartão virtual provisório, que a política não condiciona",
            _re(
                r"(cart[ãa]o virtual|provis[óo]rio|disponib|dispon[íi]vel)[^.]*"
                r"\b(depende|dependendo|condicionad\w*|desde que|s[óo] se)\b"
            ),
        ),
    ],
    ("POL-CART-002", "Segunda via", "gratuita"): [
        Checagem(
            "cobrou a segunda via, mas pelo motivo do bloqueio ela é gratuita",
            _re(r"segunda via[^.]*(custa|R\$ ?15)|(custa|R\$ ?15)[^.]*segunda via"),
            exceto=_re(r"perda|perdid"),
        ),
    ],
    ("POL-CART-002", "Segunda via", "cobrada"): [
        Checagem(
            "disse que a segunda via é gratuita, mas por perda ela custa R$ 15,00",
            _re(
                r"segunda via[^.]*(gratuit|gr[áa]tis|sem custo)"
                r"|(gratuit|gr[áa]tis|sem custo)[^.]*segunda via"
            ),
            exceto=_re(r"roub|furt|clonag|n[ãa]o (é|e) (gratuit|gr[áa]tis)"),
            ignora_negacao=True,  # "sem custo" já tem "sem"
        ),
    ],
    ("POL-CART-002", "Bloqueio imediato", "nao_pode_desbloquear"): [
        Checagem(
            "disse que dá para desbloquear, mas o bloqueio é definitivo",
            _re(r"(pode|é poss[íi]vel|consegue|d[áa] para|d[áa] pra)\W+(\w+\W+){0,2}desbloque"),
        ),
    ],
    ("POL-CART-003", "Prazos", "ainda_nao"): [
        Checagem(
            "disse que a disputa já pode ser aberta, mas ainda não passaram 15 dias da "
            "data prevista de entrega",
            _re(
                r"\b(já|agora)\b[^.]{0,40}\b(pode|é poss[íi]vel|d[áa])\b"
                r"|pode seguir com a abertura"
            ),
            exceto=_re(r"a partir d"),
        ),
    ],
    ("POL-CART-005", "Pagamento antecipado", "informar"): [
        Checagem(
            "disse que o limite volta na hora, mas é em até 1 dia útil após a compensação",
            _re(
                r"limite[^.]*\b(na hora|imediatamente|assim que)\b"
                r"|\b(na hora|imediatamente|assim que)\b[^.]*limite"
            ),
            exceto=_re(r"1 dia [úu]til"),
        ),
    ],
}


def frases(texto: str) -> list[str]:
    return [f for f in _FIM_DE_FRASE.split(texto) if f.strip()]


def _contradiz(frase: str, c: Checagem) -> bool:
    if not c.padrao.search(frase):
        return False
    if c.exceto and c.exceto.search(frase):
        return False
    return c.ignora_negacao or not _NEGACAO.search(frase)


def contradicoes(resposta_cliente: str, decisoes: Sequence[Decisao]) -> list[str]:
    """Descrição de cada fato que a resposta contradiz (lista vazia se nenhum)."""
    achadas: list[str] = []
    for d in decisoes:
        for c in CHECAGENS.get((d.politica, d.regra, d.resultado), []):
            if any(_contradiz(f, c) for f in frases(resposta_cliente)):
                achadas.append(c.descricao)
    return achadas
