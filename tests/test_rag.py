from pydantic import BaseModel

from copiloto.llm import FakeChat
from copiloto.rag import (
    FakeRetriever,
    SugestaoModelo,
    abertura_categorica,
    build_user_prompt,
    cited_numbers,
    format_context,
    sugerir,
)
from copiloto.store import SearchResult

A = SearchResult("POL-CART-002", "Perda e roubo", "Segunda via", "Custa R$ 15.", 0.6)
B = SearchResult("POL-CART-006", "Tarifas", "Outras tarifas", "Saque: R$ 18.", 0.5)


def test_format_context_numbers_each_passage() -> None:
    assert format_context([A, B]) == (
        "[1] POL-CART-002 > Segunda via\nCusta R$ 15.\n\n"
        "[2] POL-CART-006 > Outras tarifas\nSaque: R$ 18."
    )


def test_format_context_says_when_nothing_was_found() -> None:
    assert format_context([]) == "(nenhum trecho encontrado)"


def test_user_prompt_puts_passages_before_the_message() -> None:
    prompt = build_user_prompt("Perdi o cartão", [A])

    assert prompt.index("<trechos>") < prompt.index("<mensagem_cliente>")
    assert prompt.endswith("<mensagem_cliente>\nPerdi o cartão\n</mensagem_cliente>")


def test_cited_numbers_ignores_numbers_outside_the_passages() -> None:
    assert cited_numbers("Custa R$ 15 [1], saque R$ 18 [2] e [7].", total=2) == {1, 2}
    assert cited_numbers("Sem citação.", total=2) == set()


def test_fake_retriever_respects_k() -> None:
    assert FakeRetriever([A, B]).retrieve("x", k=1) == [A]


SIM = SugestaoModelo(
    resposta_cliente="Sim, ainda é possível contestar [1].",
    confirmar_antes=["Confirmar a data da compra [1]."],
)
SEM_SIM = SugestaoModelo(
    resposta_cliente="A contestação vale até 90 dias da compra [1].",
    confirmar_antes=["Confirmar a data da compra [1]."],
)


def test_categorical_opening_counts_only_with_something_to_confirm() -> None:
    assert abertura_categorica(SIM) == "Sim"
    assert abertura_categorica(SIM.model_copy(update={"confirmar_antes": []})) is None
    assert abertura_categorica(SEM_SIM) is None
    # "Simulação" começa com "Sim", mas não é a palavra "sim".
    assert (
        abertura_categorica(SIM.model_copy(update={"resposta_cliente": "Simulação [1]."})) is None
    )
    assert (
        abertura_categorica(SIM.model_copy(update={"resposta_cliente": "Não, a tarifa..."}))
        == "Não"
    )


def test_sugerir_generates_again_once_when_it_opens_with_sim() -> None:
    chat = FakeChat(structured=[SIM, SEM_SIM])

    gerada = sugerir("faz 2 meses, dá pra contestar?", chat, FakeRetriever([A]))

    assert len(chat.calls) == 2
    assert "<revisao>" not in chat.calls[0][1]
    assert 'começava com "Sim"' in chat.calls[1][1]
    assert gerada.sugestao == SEM_SIM
    assert gerada.regenerada
    assert gerada.avisos == []


def test_sugerir_warns_when_the_model_insists() -> None:
    chat = FakeChat(structured=[SIM, SIM])

    gerada = sugerir("?", chat, FakeRetriever([A]))

    assert len(chat.calls) == 2  # só uma segunda tentativa
    assert gerada.abertura_categorica
    assert gerada.avisos


def test_sugerir_calls_once_when_the_opening_is_fine() -> None:
    chat = FakeChat(structured=SEM_SIM)

    gerada = sugerir("?", chat, FakeRetriever([A]))

    assert len(chat.calls) == 1
    assert not gerada.regenerada


def test_sugerir_keeps_the_first_suggestion_if_the_retry_fails() -> None:
    class Outra(BaseModel):
        x: int

    chat = FakeChat(structured=[SIM, Outra(x=1)])  # 2ª chamada: saída inválida

    gerada = sugerir("?", chat, FakeRetriever([A]))

    assert gerada.sugestao == SIM
    assert not gerada.regenerada
    assert gerada.avisos
