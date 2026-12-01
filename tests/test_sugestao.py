from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from copiloto.llm import FakeChat, LLMIndisponivelError, StructuredResult
from copiloto.main import app, get_chat, get_retriever
from copiloto.prompts import SUGESTAO_SYSTEM
from copiloto.rag import FakeRetriever, SugestaoModelo, build_user_prompt
from copiloto.store import SearchResult

TRECHOS = [
    SearchResult("POL-CART-002", "Perda e roubo", "Segunda via", "A segunda via custa R$ 15.", 0.6),
    SearchResult("POL-CART-006", "Tarifas", "Outras tarifas", "Saque: R$ 18.", 0.5),
    SearchResult("POL-CART-005", "Limite", "Limite online", "Padrão de R$ 2.000.", 0.4),
]

SAIDA = SugestaoModelo(
    resposta_cliente="A segunda via custa R$ 15 [1].",
    confirmar_antes=["Se foi roubo, a segunda via é grátis [2]."],
)


@pytest.fixture
def fake_chat() -> Iterator[FakeChat]:
    # Troca o ChatProvider e o Retriever reais por fakes só durante o teste:
    # nenhuma chamada à API, nenhum banco, nenhum modelo de embedding.
    fake = FakeChat(structured=SAIDA)
    app.dependency_overrides[get_chat] = lambda: fake
    app.dependency_overrides[get_retriever] = lambda: FakeRetriever(TRECHOS)
    yield fake
    app.dependency_overrides.clear()


def test_sugestao_returns_structured_answer_sources_and_usage(fake_chat: FakeChat) -> None:
    client = TestClient(app)

    response = client.post("/sugestao", json={"mensagem_cliente": "Perdi o cartão"})

    assert response.status_code == 200
    body = response.json()
    assert body["resposta_cliente"] == "A segunda via custa R$ 15 [1]."
    assert body["confirmar_antes"] == ["Se foi roubo, a segunda via é grátis [2]."]
    # Citação em confirmar_antes também conta; o trecho 3 não foi usado.
    assert [(f["numero"], f["doc_id"], f["citada"]) for f in body["fontes"]] == [
        (1, "POL-CART-002", True),
        (2, "POL-CART-006", True),
        (3, "POL-CART-005", False),
    ]
    assert body["avisos"] == []
    assert body["uso"] == {"input_tokens": 0, "output_tokens": 0, "custo_usd": 0.0}
    assert fake_chat.calls == [(SUGESTAO_SYSTEM, build_user_prompt("Perdi o cartão", TRECHOS))]


def test_sugestao_returns_502_when_model_gives_no_valid_output() -> None:
    app.dependency_overrides[get_chat] = lambda: FakeChat(structured=None)
    app.dependency_overrides[get_retriever] = lambda: FakeRetriever(TRECHOS)
    try:
        response = TestClient(app).post("/sugestao", json={"mensagem_cliente": "Oi"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 502


class ChatForaDoAr(FakeChat):
    def __init__(self, retentavel: bool) -> None:
        super().__init__()
        self.retentavel = retentavel

    def complete_structured[M: BaseModel](
        self, system: str, user: str, output: type[M]
    ) -> StructuredResult[M]:
        raise LLMIndisponivelError("fora do ar", retentavel=self.retentavel)


@pytest.mark.parametrize(("retentavel", "retry_after"), [(True, "30"), (False, None)])
def test_sugestao_returns_503_when_the_llm_is_unavailable(
    retentavel: bool, retry_after: str | None
) -> None:
    app.dependency_overrides[get_chat] = lambda: ChatForaDoAr(retentavel)
    app.dependency_overrides[get_retriever] = lambda: FakeRetriever(TRECHOS)
    try:
        response = TestClient(app).post("/sugestao", json={"mensagem_cliente": "Oi"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.headers.get("retry-after") == retry_after


def test_sugestao_rejects_empty_message(fake_chat: FakeChat) -> None:
    client = TestClient(app)

    response = client.post("/sugestao", json={"mensagem_cliente": ""})

    assert response.status_code == 422
    assert fake_chat.calls == []
