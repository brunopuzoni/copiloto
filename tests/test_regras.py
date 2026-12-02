from datetime import date, timedelta
from decimal import Decimal

import pytest

from copiloto.regras import (
    FALTA_DADO,
    Fatos,
    credito_provisorio,
    decidir,
    novo_pedido_limite,
    prazo_contestacao,
    prazo_disputa,
    prazo_resposta_contestacao,
    reais,
    responsabilidade_compras,
    segunda_via,
)

HOJE = date(2026, 12, 1)


def dias_atras(n: int) -> date:
    return HOJE - timedelta(days=n)


def test_reais_uses_the_brazilian_format() -> None:
    assert reais(Decimal("1234.5")) == "R$ 1.234,50"
    assert reais(Decimal("15")) == "R$ 15,00"


# POL-CART-001


@pytest.mark.parametrize(
    ("dias", "resultado"),
    [
        (0, "dentro_do_prazo"),
        (89, "dentro_do_prazo"),
        (90, "dentro_do_prazo"),
        (91, "fora_do_prazo"),
        (95, "fora_do_prazo"),
    ],
)
def test_contestation_deadline_is_90_calendar_days_inclusive(dias: int, resultado: str) -> None:
    d = prazo_contestacao(dias_atras(dias), HOJE)
    assert d.resultado == resultado
    assert d.valores["dias_desde_a_compra"] == str(dias)


def test_out_of_deadline_needs_supervision() -> None:
    assert "supervisão" in prazo_contestacao(dias_atras(91), HOJE).motivo


@pytest.mark.parametrize("data_compra", [None, HOJE + timedelta(days=1)])
def test_unknown_or_future_purchase_date_asks_instead_of_guessing(
    data_compra: date | None,
) -> None:
    d = prazo_contestacao(data_compra, HOJE)
    assert d.falta_dado
    assert d.perguntar == "Qual a data da compra contestada?"
    assert "90 dias" in d.motivo  # a regra vai junto, para o modelo poder explicá-la


@pytest.mark.parametrize(
    ("valor", "resultado"),
    [
        ("0.01", "credito_provisorio"),
        ("1000.00", "credito_provisorio"),
        ("1000.01", "depende_da_analise"),
        ("1200", "depende_da_analise"),
    ],
)
def test_provisional_credit_up_to_1000_reais(valor: str, resultado: str) -> None:
    d = credito_provisorio(Decimal(valor), dias_atras(10), HOJE)
    assert d.resultado == resultado
    prazo = "2 dias úteis" if resultado == "credito_provisorio" else "5 dias úteis"
    assert prazo in d.motivo


def test_no_provisional_credit_out_of_deadline_even_for_small_values() -> None:
    d = credito_provisorio(Decimal("50"), dias_atras(91), HOJE)
    assert d.resultado == "sem_credito_provisorio"


def test_provisional_credit_without_value_asks_for_it() -> None:
    d = credito_provisorio(None, None, HOJE)
    assert d.resultado == FALTA_DADO
    assert d.perguntar == "Qual o valor da compra contestada?"


def test_response_deadline_abroad() -> None:
    assert prazo_resposta_contestacao(True).resultado == "ate_60_dias"
    assert prazo_resposta_contestacao(False).resultado == "ate_30_dias"
    assert prazo_resposta_contestacao(None).falta_dado


# POL-CART-002


@pytest.mark.parametrize(
    ("horas", "senha", "resultado"),
    [
        (24, False, "contestavel"),
        (72, False, "contestavel"),
        (73, False, "caso_a_caso"),
        (48, True, "fora_da_regra_72h"),
        (48, None, FALTA_DADO),
        (None, False, FALTA_DADO),
    ],
)
def test_purchases_before_the_block(horas: int | None, senha: bool | None, resultado: str) -> None:
    assert responsabilidade_compras(horas, None, senha).resultado == resultado


def test_purchases_after_the_block_are_on_the_bank() -> None:
    assert responsabilidade_compras(None, True, None).resultado == "responsabilidade_do_banco"
    assert responsabilidade_compras(-2, None, None).resultado == "responsabilidade_do_banco"


def test_second_copy_costs_15_only_when_lost() -> None:
    assert segunda_via("perda").valores["custo"] == "R$ 15,00"
    for motivo in ("roubo", "furto", "clonagem"):
        assert segunda_via(motivo).resultado == "gratuita"
    assert segunda_via(None).falta_dado


# POL-CART-003


@pytest.mark.parametrize(
    ("dias", "resultado"),
    [
        (10, "ainda_nao"),
        (14, "ainda_nao"),
        (15, "dentro_do_prazo"),
        (120, "dentro_do_prazo"),
        (121, "fora_do_prazo"),
    ],
)
def test_dispute_window_is_15_to_120_days_after_expected_delivery(
    dias: int, resultado: str
) -> None:
    assert prazo_disputa(dias_atras(dias), HOJE).resultado == resultado


def test_dispute_too_early_says_when_it_opens() -> None:
    d = prazo_disputa(date(2026, 11, 21), HOJE)
    assert d.valores["abre_em"] == "06/12/2026"
    assert "06/12/2026" in d.motivo


# POL-CART-005


def test_new_limit_request_only_90_days_after_refusal() -> None:
    assert novo_pedido_limite(dias_atras(89), HOJE).resultado == "ainda_nao"
    assert novo_pedido_limite(dias_atras(90), HOJE).resultado == "pode_pedir"
    assert novo_pedido_limite(None, HOJE).falta_dado


# Roteamento


def test_routing_applies_rules_asked_or_triggered_by_data() -> None:
    # Não perguntou do prazo, mas deu a data e o valor de uma compra não reconhecida.
    fatos = Fatos(
        tipo_caso="compra_nao_reconhecida",
        assuntos=frozenset({"credito_provisorio"}),
        data_compra=dias_atras(30),
        valor=Decimal("1200"),
    )
    regras = [(d.politica, d.regra, d.resultado) for d in decidir(fatos, HOJE)]
    assert regras == [
        ("POL-CART-001", "Prazo para contestar", "dentro_do_prazo"),
        ("POL-CART-001", "Crédito provisório", "depende_da_analise"),
    ]


def test_routing_without_subject_or_data_decides_nothing() -> None:
    assert decidir(Fatos(tipo_caso="outro"), HOJE) == []


def test_routing_fixed_rules() -> None:
    fatos = Fatos(tipo_caso="limite", assuntos=frozenset({"limite_apos_pagamento"}))
    [d] = decidir(fatos, HOJE)
    assert "1 dia útil" in d.motivo


def test_routing_dispute_asks_for_the_store_receipt() -> None:
    fatos = Fatos(tipo_caso="produto_nao_entregue", assuntos=frozenset({"abrir_disputa"}))
    resultados = [(d.regra, d.resultado) for d in decidir(fatos, HOJE)]
    assert resultados == [("Prazos", FALTA_DADO), ("Contato prévio com a loja", FALTA_DADO)]


def test_routing_block_rules_triggered_by_data() -> None:
    # "Roubaram meu cartão e fizeram uma compra 2 dias antes de eu bloquear": o modelo
    # não marcou assunto, mas o momento da compra e o motivo bastam para ligar as regras.
    fatos = Fatos(
        tipo_caso="perda_roubo_clonagem",
        motivo_bloqueio="roubo",
        horas_antes_do_bloqueio=48,
        compartilhou_senha=False,
    )
    assert [d.resultado for d in decidir(fatos, HOJE)] == ["contestavel", "gratuita"]
