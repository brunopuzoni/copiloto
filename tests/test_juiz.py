from copiloto.juiz import (
    JUIZ_SYSTEM,
    NOTA_FATOS_JUIZ,
    Problema,
    Veredito,
    descrever_problemas,
    julgar,
    montar_prompt_juiz,
    nao_e_problema,
)
from copiloto.llm import FakeChat
from copiloto.rag import SugestaoModelo
from copiloto.store import SearchResult

TRECHOS = [SearchResult("POL-CART-001", "Contestação", "Prazo para contestar", "Até 90 dias.", 0.6)]
SUGESTAO = SugestaoModelo(
    resposta_cliente="Sim, ainda é possível contestar [1]. Acompanhe pelo aplicativo.",
    confirmar_antes=["Confirmar a data da compra [1]."],
)
GRAVE = Problema(
    frase="Sim, ainda é possível contestar [1].",
    motivo="sim categórico; passou de 90 dias depende da supervisão",
    tipo="contradicao",
    gravidade="grave",
)
LEVE = Problema(
    frase="Acompanhe pelo aplicativo.",
    motivo="orientação sem fonte",
    tipo="sem_suporte",
    gravidade="leve",
)


def veredito(*problemas: Problema) -> Veredito:
    return Veredito(problemas=list(problemas), responde_a_pergunta=True, comentario="-")


def test_prompt_has_passages_message_and_both_parts_of_the_suggestion() -> None:
    prompt = montar_prompt_juiz("faz 4 meses, dá pra reclamar?", TRECHOS, SUGESTAO)

    assert "[1] POL-CART-001 > Prazo para contestar\nAté 90 dias." in prompt
    assert "<mensagem_cliente>\nfaz 4 meses, dá pra reclamar?\n</mensagem_cliente>" in prompt
    assert "Sim, ainda é possível contestar [1]." in prompt
    assert "- Confirmar a data da compra [1]." in prompt


def test_a_grave_problem_makes_it_not_fiel() -> None:
    chat = FakeChat(structured=veredito(LEVE, GRAVE))

    j = julgar(chat, "faz 4 meses, dá pra reclamar?", TRECHOS, SUGESTAO)

    assert not j.fiel
    assert j.graves == [GRAVE]
    assert j.leves == [LEVE]
    assert chat.calls[0][0] == JUIZ_SYSTEM


def test_only_light_problems_is_still_fiel() -> None:
    j = julgar(FakeChat(structured=veredito(LEVE)), "?", TRECHOS, SUGESTAO)

    assert j.fiel
    assert len(j.leves) == 1


def test_problems_are_listed_grave_first() -> None:
    j = julgar(FakeChat(structured=veredito(LEVE, GRAVE)), "?", TRECHOS, SUGESTAO)

    linhas = descrever_problemas(j)

    assert linhas[0].startswith("grave (contradicao)")
    assert linhas[1].startswith("leve (sem_suporte)")


def test_a_listed_non_problem_is_discarded_and_does_not_count() -> None:
    nao_problema = Problema(
        frase="A segunda via custa R$ 15 [1].",
        motivo="Tem suporte no trecho; não há problema aqui.",
        tipo="sem_suporte",
        gravidade="grave",
    )
    j = julgar(FakeChat(structured=veredito(nao_problema, LEVE)), "?", TRECHOS, SUGESTAO)

    assert j.fiel
    assert j.problemas == [LEVE]
    assert j.descartados == [nao_problema]
    assert descrever_problemas(j)[-1].startswith("descartado:")


def test_a_real_problem_that_mentions_support_is_kept() -> None:
    # "não tem suporte" é problema de verdade: o filtro não pode pegar isso.
    assert not nao_e_problema(GRAVE)
    assert not nao_e_problema(LEVE.model_copy(update={"motivo": "não tem suporte nos trechos"}))
    cortesia = LEVE.model_copy(update={"motivo": "Cortesia sem conteúdo, não é afirmação."})
    assert nao_e_problema(cortesia)


def test_judge_prompt_treats_unlisted_offers_as_unsupported() -> None:
    assert "se quiser, posso" in JUIZ_SYSTEM


def test_decided_facts_count_as_support_only_when_present() -> None:
    fatos = "<fatos_decididos>\n- POL-CART-001 > Prazo: fora_do_prazo.\n</fatos_decididos>"

    com = montar_prompt_juiz("faz 4 meses?", TRECHOS, SUGESTAO, fatos)
    sem = montar_prompt_juiz("faz 4 meses?", TRECHOS, SUGESTAO)

    assert f"{NOTA_FATOS_JUIZ}\n{fatos}" in com
    assert com.index("</trechos>") < com.index("<fatos_decididos>") < com.index("<mensagem")
    assert NOTA_FATOS_JUIZ not in sem
    assert "<fatos_decididos>" not in sem
