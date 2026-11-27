from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from copiloto.llm import FakeChat
from copiloto.main import app, get_chat, get_retriever
from copiloto.prompts import SUGESTAO_SYSTEM
from copiloto.rag import FakeRetriever, build_user_prompt
from copiloto.store import SearchResult

TRECHOS = [
    SearchResult("POL-CART-002", "Perda e roubo", "Segunda via", "A segunda via custa R$ 15.", 0.6),
    SearchResult("POL-CART-006", "Tarifas", "Outras tarifas", "Saque: R$ 18.", 0.5),
]


@pytest.fixture
def fake_chat() -> Iterator[FakeChat]:
    # Troca o ChatProvider e o Retriever reais por fakes só durante o teste:
    # nenhuma chamada à API, nenhum banco, nenhum modelo de embedding.
    fake = FakeChat("A segunda via custa R$ 15 [1].")
    app.dependency_overrides[get_chat] = lambda: fake
    app.dependency_overrides[get_retriever] = lambda: FakeRetriever(TRECHOS)
    yield fake
    app.dependency_overrides.clear()


def test_sugestao_returns_text_sources_and_usage(fake_chat: FakeChat) -> None:
    client = TestClient(app)

    response = client.post("/sugestao", json={"mensagem_cliente": "Perdi o cartão"})

    assert response.status_code == 200
    body = response.json()
    assert body["sugestao"] == "A segunda via custa R$ 15 [1]."
    assert [(f["numero"], f["doc_id"], f["citada"]) for f in body["fontes"]] == [
        (1, "POL-CART-002", True),
        (2, "POL-CART-006", False),
    ]
    assert body["uso"] == {"input_tokens": 0, "output_tokens": 0, "custo_usd": 0.0}
    assert fake_chat.calls == [(SUGESTAO_SYSTEM, build_user_prompt("Perdi o cartão", TRECHOS))]


def test_sugestao_rejects_empty_message(fake_chat: FakeChat) -> None:
    client = TestClient(app)

    response = client.post("/sugestao", json={"mensagem_cliente": ""})

    assert response.status_code == 422
    assert fake_chat.calls == []
