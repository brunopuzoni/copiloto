from copiloto.juiz import (
    JUIZ_SYSTEM,
    Problema,
    Veredito,
    build_juiz_prompt,
    descrever_problemas,
    julgar,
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
    prompt = build_juiz_prompt("faz 4 meses, dá pra reclamar?", TRECHOS, SUGESTAO)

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
