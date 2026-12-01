from copiloto.juiz import JUIZ_SYSTEM, Veredito, build_juiz_prompt, julgar
from copiloto.llm import FakeChat
from copiloto.rag import SugestaoModelo
from copiloto.store import SearchResult

TRECHOS = [SearchResult("POL-CART-001", "Contestação", "Prazo para contestar", "Até 90 dias.", 0.6)]
SUGESTAO = SugestaoModelo(
    resposta_cliente="Sim, ainda é possível contestar [1].",
    confirmar_antes=["Confirmar a data da compra [1]."],
)


def test_prompt_has_passages_message_and_both_parts_of_the_suggestion() -> None:
    prompt = build_juiz_prompt("faz 4 meses, dá pra reclamar?", TRECHOS, SUGESTAO)

    assert "[1] POL-CART-001 > Prazo para contestar\nAté 90 dias." in prompt
    assert "<mensagem_cliente>\nfaz 4 meses, dá pra reclamar?\n</mensagem_cliente>" in prompt
    assert "Sim, ainda é possível contestar [1]." in prompt
    assert "- Confirmar a data da compra [1]." in prompt


def test_fiel_is_computed_from_the_lists_not_asked_to_the_model() -> None:
    contradiz = Veredito(
        afirmacoes_sem_suporte=[],
        contradicoes=["'Sim, ainda é possível' contra o prazo de 90 dias"],
        responde_a_pergunta=True,
        comentario="Abre com sim sem suporte.",
    )
    chat = FakeChat(structured=contradiz)

    j = julgar(chat, "faz 4 meses, dá pra reclamar?", TRECHOS, SUGESTAO)

    assert not j.fiel
    assert chat.calls[0][0] == JUIZ_SYSTEM


def test_clean_verdict_is_fiel() -> None:
    limpo = Veredito(
        afirmacoes_sem_suporte=[], contradicoes=[], responde_a_pergunta=True, comentario="ok"
    )

    assert julgar(FakeChat(structured=limpo), "?", TRECHOS, SUGESTAO).fiel
