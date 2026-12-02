from datetime import date
from decimal import Decimal

import pytest

from copiloto.extracao import (
    ExtracaoCaso,
    QuandoFoi,
    extrair,
    montar_prompt_extracao,
    para_fatos,
    resolver_data,
    subtrair_meses,
)
from copiloto.llm import FakeChat
from copiloto.prompts import EXTRACAO_SYSTEM

HOJE = date(2026, 12, 1)


@pytest.mark.parametrize(
    ("quando", "esperado"),
    [
        (QuandoFoi(quantidade=1, unidade="dias"), date(2026, 11, 30)),  # "ontem"
        (QuandoFoi(quantidade=2, unidade="semanas"), date(2026, 11, 17)),
        (QuandoFoi(quantidade=3, unidade="meses"), date(2026, 9, 1)),
        (QuandoFoi(quantidade=12, unidade="meses"), date(2025, 12, 1)),
        (QuandoFoi(quantidade=1, unidade="anos"), date(2025, 12, 1)),
        (QuandoFoi(data=date(2026, 9, 3)), date(2026, 9, 3)),
        # Vago ou incompleto: fica sem data, e a regra pergunta ao cliente.
        (QuandoFoi(), None),
        (QuandoFoi(quantidade=3), None),
        (None, None),
    ],
)
def test_relative_dates_are_resolved_in_code(quando: QuandoFoi | None, esperado: date) -> None:
    assert resolver_data(quando, HOJE) == esperado


def test_subtracting_months_clamps_to_the_last_day() -> None:
    assert subtrair_meses(date(2026, 5, 31), 3) == date(2026, 2, 28)
    assert subtrair_meses(date(2028, 5, 31), 3) == date(2028, 2, 29)  # bissexto
    assert subtrair_meses(date(2026, 1, 15), 1) == date(2025, 12, 15)


def test_to_facts_converts_types() -> None:
    e = ExtracaoCaso(
        assuntos=["credito_provisorio"],
        data_compra=QuandoFoi(quantidade=4, unidade="meses"),
        valor=1000.1,
        reconhece_compra=False,
    )
    f = para_fatos(e, HOJE)
    # Sem tipo, mas o cliente disse que não reconhece: é contestação.
    assert f.tipo_caso == "compra_nao_reconhecida"
    assert f.assuntos == frozenset({"credito_provisorio"})
    assert f.data_compra == date(2026, 8, 1)
    assert f.valor == Decimal("1000.10")


def test_extrair_sends_today_in_the_user_prompt_and_returns_facts() -> None:
    saida = ExtracaoCaso(
        tipo_caso="compra_nao_reconhecida", data_compra=QuandoFoi(quantidade=1, unidade="dias")
    )
    chat = FakeChat(structured=saida)

    extraida = extrair(chat, "fizeram uma compra ontem que não fui eu", HOJE)

    assert chat.calls == [
        (EXTRACAO_SYSTEM, montar_prompt_extracao("fizeram uma compra ontem que não fui eu", HOJE))
    ]
    assert "<hoje>2026-12-01</hoje>" in chat.calls[0][1]
    assert extraida.extracao == saida
    assert extraida.fatos.data_compra == date(2026, 11, 30)


def test_all_fields_are_optional() -> None:
    # O modelo pode devolver {} quando a mensagem não diz nada útil.
    f = para_fatos(ExtracaoCaso.model_validate({}), HOJE)
    assert f.tipo_caso is None
    assert f.assuntos == frozenset()
