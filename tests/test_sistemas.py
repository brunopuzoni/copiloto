from datetime import date

from copiloto.extracao import ExtracaoCaso, extrair
from copiloto.llm import FakeChat
from copiloto.regras import (
    CartaoNoSistema,
    ContestacaoNoSistema,
    Fatos,
    decidir,
    prazo_analise_contestacao,
)
from copiloto.sistemas import (
    ConsultaCartao,
    ConsultaContestacao,
    SistemasMock,
    aplicar_consultas,
)

HOJE = date(2026, 12, 1)
SISTEMAS = SistemasMock.carregar()


def test_mock_lookup_normalizes_the_protocol() -> None:
    r = SISTEMAS.consultar_contestacao(ConsultaContestacao(protocolo=" ct-2026-0412 "))
    assert r.encontrada
    assert r.contestacao is not None
    assert r.contestacao.data_abertura == date(2026, 11, 10)
    assert not SISTEMAS.consultar_contestacao(ConsultaContestacao(protocolo="X")).encontrada


def test_card_lookup() -> None:
    r = SISTEMAS.consultar_cartao(ConsultaCartao(final="7350"))
    assert r.cartao is not None
    assert r.cartao.motivo_bloqueio == "roubo"
    assert not SISTEMAS.consultar_cartao(ConsultaCartao(final="0000")).encontrado


def extrair_com(tools: list[tuple[str, dict[str, object]]], extracao: ExtracaoCaso) -> Fatos:
    chat = FakeChat(structured=extracao, tools_pedidas=tools)
    return extrair(chat, "?", HOJE, SISTEMAS.ferramentas()).fatos


def test_system_data_goes_to_the_facts_and_the_rules_decide() -> None:
    fatos = extrair_com(
        [("consultar_contestacao", {"protocolo": "CT-2026-0412"})],
        ExtracaoCaso(tipo_caso="compra_nao_reconhecida", assuntos=["status_contestacao"]),
    )
    assert fatos.contestacao == ContestacaoNoSistema(
        "CT-2026-0412", date(2026, 11, 10), False, "em_analise"
    )
    [d] = decidir(fatos, HOJE)
    assert d.resultado == "dentro_do_prazo_de_resposta"
    assert d.valores["vence_em"] == "10/12/2026"


def test_a_blocked_card_sets_the_reason_and_the_second_copy_rule_applies() -> None:
    # O cliente não disse o motivo; o sistema diz que foi roubo: 2ª via grátis.
    fatos = extrair_com(
        [("consultar_cartao", {"final": "7350"})], ExtracaoCaso(assuntos=["segunda_via"])
    )
    assert fatos.motivo_bloqueio == "roubo"
    assert [d.resultado for d in decidir(fatos, HOJE)] == ["bloqueado", "gratuita"]


def test_system_reason_wins_over_what_the_customer_said() -> None:
    fatos = extrair_com(
        [("consultar_cartao", {"final": "4821"})],
        ExtracaoCaso(motivo_bloqueio="roubo", assuntos=["segunda_via"]),
    )
    assert fatos.motivo_bloqueio == "perda"


def test_not_found_asks_the_customer_to_confirm() -> None:
    fatos = extrair_com(
        [("consultar_contestacao", {"protocolo": "CT-2026-9999"})],
        ExtracaoCaso(assuntos=["status_contestacao", "prazo_resposta_contestacao"]),
    )
    [d] = decidir(fatos, HOJE)  # sem a regra genérica de 30/60 dias
    assert d.falta_dado
    assert "CT-2026-9999 não foi encontrado" in d.motivo


def test_status_question_without_protocol_asks_for_it() -> None:
    fatos = extrair_com([], ExtracaoCaso(assuntos=["status_contestacao"]))
    [d] = decidir(fatos, HOJE)
    assert d.perguntar == "Qual o número do protocolo da contestação?"


def test_without_tools_it_does_not_ask_for_a_protocol_the_customer_may_have_given() -> None:
    # Rodada sem tools de 2026-12-02: o cliente deu o CT-2026-9999 e a sugestão pediu o
    # protocolo, porque o fato dizia que faltava.
    fatos = extrair(
        FakeChat(structured=ExtracaoCaso(assuntos=["status_contestacao"])), "?", HOJE
    ).fatos
    assert decidir(fatos, HOJE) == []


def test_response_deadline_of_an_open_contestation() -> None:
    def status(abertura: date, exterior: bool) -> str:
        c = ContestacaoNoSistema("P", abertura, exterior, "em_analise")
        return prazo_analise_contestacao(c, HOJE).resultado

    assert status(date(2026, 11, 1), False) == "dentro_do_prazo_de_resposta"  # dia 30
    assert status(date(2026, 10, 31), False) == "prazo_de_resposta_vencido"  # dia 31
    assert status(date(2026, 10, 2), True) == "dentro_do_prazo_de_resposta"  # dia 60
    assert status(date(2026, 9, 15), True) == "prazo_de_resposta_vencido"


def test_card_not_found_and_active_card() -> None:
    assert (
        extrair_com([("consultar_cartao", {"final": "0000"})], ExtracaoCaso()).cartao_nao_encontrado
        == "0000"
    )
    ativo = CartaoNoSistema("1199", False, None, None)
    [d] = decidir(Fatos(cartao=ativo), HOJE)
    assert d.resultado == "ativo"


def test_invalid_tool_input_is_an_error_for_the_model_not_a_fact() -> None:
    chat = FakeChat(
        structured=ExtracaoCaso(), tools_pedidas=[("consultar_cartao", {"final": "48"})]
    )
    extraida = extrair(chat, "?", HOJE, SISTEMAS.ferramentas())
    assert extraida.chamadas == []
    assert chat.tool_results[0][1] is True
    assert aplicar_consultas(Fatos(), extraida.chamadas) == Fatos()
