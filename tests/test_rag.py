from copiloto.rag import FakeRetriever, build_user_prompt, cited_numbers, format_context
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
