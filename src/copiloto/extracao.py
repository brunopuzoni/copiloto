"""O LLM extrai: lê a mensagem do cliente e devolve os dados do caso, sem decidir nada.

A saída é um modelo pydantic (`ExtracaoCaso`) validado pelo próprio SDK, como na
sugestão. Depois, `para_fatos` converte para os tipos que as regras usam (`date`,
`Decimal`) e resolve as datas relativas em código: o modelo diz "há 3 meses" como
{quantidade: 3, unidade: "meses"} e a conta é feita aqui, a partir de `hoje`. Aritmética
de datas é onde LLM erra calado; em código, ela tem teste.
"""

import calendar
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from copiloto.llm import ChamadaFerramenta, ChatProvider, ChatResult, Ferramenta
from copiloto.prompts import EXTRACAO_SYSTEM
from copiloto.regras import Assunto, Fatos, MotivoBloqueio, TipoCaso
from copiloto.sistemas import aplicar_consultas


class QuandoFoi(BaseModel):
    """Uma data como o cliente falou: o dia exato ou quanto tempo faz."""

    data: date | None = Field(
        default=None, description="Data exata (AAAA-MM-DD), só se o cliente disse o dia."
    )
    quantidade: int | None = Field(
        default=None, description='Quanto tempo faz: 3 em "há 3 meses", 1 em "ontem".'
    )
    unidade: Literal["dias", "semanas", "meses", "anos"] | None = None


class ExtracaoCaso(BaseModel):
    """O que o modelo tem que devolver. Tudo opcional: null = a mensagem não diz."""

    tipo_caso: TipoCaso | None = None
    assuntos: list[Assunto] = Field(default_factory=list)
    data_compra: QuandoFoi | None = None
    data_prevista_entrega: QuandoFoi | None = None
    data_recusa_limite: QuandoFoi | None = None
    valor: float | None = Field(default=None, description="Valor da compra em reais.")
    reconhece_compra: bool | None = None
    cartao_com_cliente: bool | None = None
    compartilhou_senha: bool | None = None
    motivo_bloqueio: MotivoBloqueio | None = None
    exterior: bool | None = Field(
        default=None, description="A compra foi em estabelecimento no exterior?"
    )
    horas_antes_do_bloqueio: int | None = None
    compra_depois_do_bloqueio: bool | None = None
    comprovante_contato_loja: bool | None = None


def subtrair_meses(d: date, meses: int) -> date:
    """31/05 menos 3 meses = 28/02 (ou 29/02): o dia é limitado ao último do mês."""
    total = d.year * 12 + (d.month - 1) - meses
    ano, mes = divmod(total, 12)
    mes += 1
    ultimo_dia = calendar.monthrange(ano, mes)[1]
    return date(ano, mes, min(d.day, ultimo_dia))


def resolver_data(q: QuandoFoi | None, hoje: date) -> date | None:
    """Data absoluta a partir do que o modelo extraiu; None se não deu para saber."""
    if q is None:
        return None
    if q.data is not None:
        return q.data
    if q.quantidade is None or q.unidade is None or q.quantidade < 0:
        return None
    match q.unidade:
        case "dias":
            return hoje - timedelta(days=q.quantidade)
        case "semanas":
            return hoje - timedelta(weeks=q.quantidade)
        case "meses":
            return subtrair_meses(hoje, q.quantidade)
        case "anos":
            return subtrair_meses(hoje, 12 * q.quantidade)


def para_fatos(e: ExtracaoCaso, hoje: date) -> Fatos:
    tipo = e.tipo_caso
    if tipo is None and e.reconhece_compra is False:
        tipo = "compra_nao_reconhecida"
    return Fatos(
        tipo_caso=tipo,
        assuntos=frozenset(e.assuntos),
        data_compra=resolver_data(e.data_compra, hoje),
        data_prevista_entrega=resolver_data(e.data_prevista_entrega, hoje),
        data_recusa_limite=resolver_data(e.data_recusa_limite, hoje),
        # Decimal(str(...)): Decimal(0.1) guardaria o erro de arredondamento do float.
        valor=None if e.valor is None else Decimal(str(e.valor)).quantize(Decimal("0.01")),
        cartao_com_cliente=e.cartao_com_cliente,
        compartilhou_senha=e.compartilhou_senha,
        motivo_bloqueio=e.motivo_bloqueio,
        exterior=e.exterior,
        horas_antes_do_bloqueio=e.horas_antes_do_bloqueio,
        compra_depois_do_bloqueio=e.compra_depois_do_bloqueio,
        comprovante_contato_loja=e.comprovante_contato_loja,
    )


def build_extracao_prompt(mensagem_cliente: str, hoje: date) -> str:
    # A data vai no conteúdo do usuário, não no system: o system fica igual em toda
    # chamada e pode ir para o cache.
    return (
        f"<hoje>{hoje.isoformat()}</hoje>\n\n"
        f"<mensagem_cliente>\n{mensagem_cliente}\n</mensagem_cliente>"
    )


@dataclass(frozen=True)
class Extraida:
    extracao: ExtracaoCaso  # o que o modelo devolveu, para log e eval
    fatos: Fatos  # já convertido, com as datas resolvidas e o que os sistemas disseram
    uso: ChatResult
    chamadas: list[ChamadaFerramenta] = field(default_factory=list)  # tools executadas


def extrair(
    chat: ChatProvider,
    mensagem_cliente: str,
    hoje: date,
    ferramentas: Sequence[Ferramenta] = (),
) -> Extraida:
    """Com `ferramentas`, a extração vira um loop de tool use: se a mensagem traz um
    protocolo ou o final do cartão, o modelo consulta o sistema antes de responder. O
    resultado estruturado de cada consulta vai direto para os Fatos (aplicar_consultas),
    sem passar pela reescrita do modelo.
    """
    user = build_extracao_prompt(mensagem_cliente, hoje)
    if ferramentas:
        result = chat.complete_structured_with_tools(
            system=EXTRACAO_SYSTEM, user=user, output=ExtracaoCaso, ferramentas=ferramentas
        )
    else:
        result = chat.complete_structured(system=EXTRACAO_SYSTEM, user=user, output=ExtracaoCaso)
    fatos = aplicar_consultas(para_fatos(result.output, hoje), result.chamadas)
    if ferramentas:
        fatos = replace(fatos, consultou_sistemas=True)
    return Extraida(result.output, fatos, result.usage, result.chamadas)
