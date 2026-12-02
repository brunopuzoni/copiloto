"""Sistemas mock (contestações e cartões) e as tools que o modelo usa para consultá-los.

Os dados são fictícios e vêm de data/mock/. O resultado de cada tool é um modelo
pydantic: vai ao modelo como JSON, para ele entender o caso, e volta ao código intacto,
para `aplicar_consultas` levar aos `Fatos`. Quem decide prazo e custo em cima desse dado
são as regras, não o modelo.
"""

import json
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, Field

from copiloto.llm import ChamadaFerramenta, Ferramenta
from copiloto.regras import (
    CartaoNoSistema,
    ContestacaoNoSistema,
    Fatos,
    MotivoBloqueio,
    StatusContestacao,
)

MOCK_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "mock"


class ConsultaContestacao(BaseModel):
    protocolo: str = Field(description="Número do protocolo, como o cliente escreveu.")


class Contestacao(BaseModel):
    protocolo: str
    data_abertura: date
    data_compra: date
    valor: Decimal
    estabelecimento: str
    exterior: bool
    status: StatusContestacao


class ResultadoContestacao(BaseModel):
    encontrada: bool
    contestacao: Contestacao | None = None


class ConsultaCartao(BaseModel):
    final: str = Field(description="Os 4 últimos dígitos do cartão.", pattern=r"^\d{4}$")


class Cartao(BaseModel):
    final: str
    produto: str
    bloqueado: bool
    motivo_bloqueio: MotivoBloqueio | None
    data_bloqueio: date | None


class ResultadoCartao(BaseModel):
    encontrado: bool
    cartao: Cartao | None = None


def _normalizar_protocolo(protocolo: str) -> str:
    return protocolo.strip().upper()


@dataclass(frozen=True)
class SistemasMock:
    contestacoes: dict[str, Contestacao]
    cartoes: dict[str, Cartao]

    @classmethod
    def carregar(cls, pasta: Path = MOCK_DIR) -> "SistemasMock":
        def ler(nome: str) -> list[dict[str, object]]:
            dados: list[dict[str, object]] = json.loads((pasta / nome).read_text(encoding="utf-8"))
            return dados

        contestacoes = [Contestacao.model_validate(c) for c in ler("contestacoes.json")]
        cartoes = [Cartao.model_validate(c) for c in ler("cartoes.json")]
        return cls(
            contestacoes={_normalizar_protocolo(c.protocolo): c for c in contestacoes},
            cartoes={c.final: c for c in cartoes},
        )

    def consultar_contestacao(self, consulta: ConsultaContestacao) -> ResultadoContestacao:
        c = self.contestacoes.get(_normalizar_protocolo(consulta.protocolo))
        return ResultadoContestacao(encontrada=c is not None, contestacao=c)

    def consultar_cartao(self, consulta: ConsultaCartao) -> ResultadoCartao:
        c = self.cartoes.get(consulta.final)
        return ResultadoCartao(encontrado=c is not None, cartao=c)

    def ferramentas(self) -> list[Ferramenta]:
        return [
            Ferramenta(
                nome="consultar_contestacao",
                descricao=(
                    "Consulta uma contestação no sistema pelo número do protocolo. Use "
                    "quando a mensagem do cliente traz um número de protocolo de "
                    "contestação. Devolve status, data de abertura e se o "
                    "estabelecimento é no exterior. Não invente protocolo."
                ),
                entrada=ConsultaContestacao,
                executar=self.consultar_contestacao,
            ),
            Ferramenta(
                nome="consultar_cartao",
                descricao=(
                    "Consulta um cartão no sistema pelos 4 últimos dígitos. Use quando a "
                    "mensagem do cliente traz o final do cartão. Devolve se está "
                    "bloqueado, o motivo e a data do bloqueio. Não invente o final."
                ),
                entrada=ConsultaCartao,
                executar=self.consultar_cartao,
            ),
        ]


def aplicar_consultas(fatos: Fatos, chamadas: list[ChamadaFerramenta]) -> Fatos:
    """Leva o que os sistemas disseram para os Fatos. Dado do sistema vence o que o
    cliente disse: o motivo do bloqueio registrado vale mais que a lembrança dele.

    `replace` (de dataclasses) cria uma cópia com os campos trocados: Fatos é imutável.
    """
    for chamada in chamadas:
        resultado = chamada.resultado
        if isinstance(resultado, ResultadoContestacao) and isinstance(
            chamada.entrada, ConsultaContestacao
        ):
            c = resultado.contestacao
            if c is None:
                fatos = replace(fatos, protocolo_nao_encontrado=chamada.entrada.protocolo)
            else:
                fatos = replace(
                    fatos,
                    contestacao=ContestacaoNoSistema(
                        c.protocolo, c.data_abertura, c.exterior, c.status
                    ),
                )
        elif isinstance(resultado, ResultadoCartao) and isinstance(chamada.entrada, ConsultaCartao):
            k = resultado.cartao
            if k is None:
                fatos = replace(fatos, cartao_nao_encontrado=chamada.entrada.final)
                continue
            fatos = replace(
                fatos,
                cartao=CartaoNoSistema(k.final, k.bloqueado, k.motivo_bloqueio, k.data_bloqueio),
            )
            if k.bloqueado and k.motivo_bloqueio:
                fatos = replace(
                    fatos, motivo_bloqueio=k.motivo_bloqueio, tipo_caso="perda_roubo_clonagem"
                )
    return fatos
