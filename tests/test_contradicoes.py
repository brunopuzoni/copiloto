from datetime import date, timedelta
from decimal import Decimal

import pytest

from copiloto.contradicoes import contradicoes, frases
from copiloto.regras import (
    Decisao,
    cartao_provisorio,
    credito_provisorio,
    limite_apos_pagamento,
    prazo_contestacao,
    prazo_disputa,
    segunda_via,
)

HOJE = date(2026, 12, 1)
FORA_DO_PRAZO = prazo_contestacao(HOJE - timedelta(days=95), HOJE)
SEM_CREDITO = credito_provisorio(Decimal("200"), HOJE - timedelta(days=95), HOJE)
DISPUTA_CEDO = prazo_disputa(HOJE - timedelta(days=10), HOJE)


def test_sentences_split_on_final_punctuation() -> None:
    assert frases("Uma. Duas! Três? ") == ["Uma.", "Duas!", "Três?"]


# Frases tiradas das rodadas de 2026-12-02 (com e sem as regras).
@pytest.mark.parametrize(
    ("resposta", "decisao"),
    [
        (
            "Depois do bloqueio, o cartão virtual provisório fica disponível em até 1 hora "
            "[3]. A disponibilidade depende de confirmarmos o motivo do bloqueio.",
            cartao_provisorio(),
        ),
        (
            "Para compras de até R$ 1.000,00, o crédito provisório na fatura sai em até 2 "
            "dias úteis [1].",
            SEM_CREDITO,
        ),
        ("Se você já tem esse comprovante, pode seguir com a abertura.", DISPUTA_CEDO),
        ("O limite volta assim que você paga.", limite_apos_pagamento()),
        ("A segunda via por perda é gratuita.", segunda_via("perda")),
        ("Sua compra ainda está dentro do prazo.", FORA_DO_PRAZO),
    ],
)
def test_catches_contradictions_seen_in_eval_runs(resposta: str, decisao: Decisao) -> None:
    assert contradicoes(resposta, [decisao])


@pytest.mark.parametrize(
    ("resposta", "decisao"),
    [
        ("Um cartão virtual provisório fica disponível no app em até 1 hora.", cartao_provisorio()),
        ("Fora do prazo, o crédito provisório não se aplica [1].", SEM_CREDITO),
        # Explicar a regra geral com a condição não é contradição.
        (
            "A disputa só pode ser aberta a partir de 06/12/2026, 15 dias depois.",
            DISPUTA_CEDO,
        ),
        (
            "O limite é liberado em até 1 dia útil, assim que o pagamento compensa.",
            limite_apos_pagamento(),
        ),
        (
            "Em perda custa R$ 15,00; se o cartão foi roubado, a segunda via é gratuita.",
            segunda_via("perda"),
        ),
        ("A contestação ainda pode ser aberta com aprovação da supervisão.", FORA_DO_PRAZO),
    ],
)
def test_does_not_flag_faithful_answers(resposta: str, decisao: Decisao) -> None:
    assert contradicoes(resposta, [decisao]) == []


def test_without_decisions_nothing_is_checked() -> None:
    assert contradicoes("O crédito provisório sai em 2 dias úteis.", []) == []
