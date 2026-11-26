from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from copiloto.llm import FakeChat
from copiloto.main import app, get_chat
from copiloto.prompts import SUGESTAO_SYSTEM


@pytest.fixture
def fake_chat() -> Iterator[FakeChat]:
    # Troca o ChatProvider real pelo fake só durante o teste: nenhuma chamada à API.
    fake = FakeChat("Sugestão de resposta.")
    app.dependency_overrides[get_chat] = lambda: fake
    yield fake
    app.dependency_overrides.clear()


def test_sugestao_returns_text_and_usage(fake_chat: FakeChat) -> None:
    client = TestClient(app)

    response = client.post("/sugestao", json={"mensagem_cliente": "Não reconheço uma compra"})

    assert response.status_code == 200
    body = response.json()
    assert body["sugestao"] == "Sugestão de resposta."
    assert body["uso"] == {"input_tokens": 0, "output_tokens": 0, "custo_usd": 0.0}
    assert fake_chat.calls == [(SUGESTAO_SYSTEM, "Não reconheço uma compra")]


def test_sugestao_rejects_empty_message(fake_chat: FakeChat) -> None:
    client = TestClient(app)

    response = client.post("/sugestao", json={"mensagem_cliente": ""})

    assert response.status_code == 422
    assert fake_chat.calls == []
