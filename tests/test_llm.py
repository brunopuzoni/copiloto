from types import SimpleNamespace
from typing import Any, cast

import anthropic
import pytest
from anthropic.types import TextBlock
from pydantic import BaseModel, SecretStr

from copiloto.config import Settings
from copiloto.llm import AnthropicChat, FakeChat, LLMOutputError, build_chat, estimate_cost


def test_estimate_cost_haiku() -> None:
    # 1M de entrada (US$ 0,10) + 1M de saída (US$ 0,50)
    cost = estimate_cost("claude-haiku-5-5", input_tokens=1_000_000, output_tokens=1_000_000)

    assert cost == pytest.approx(0.60)


def test_estimate_cost_unknown_model_is_zero() -> None:
    assert estimate_cost("modelo-inexistente", input_tokens=10, output_tokens=10) == 0.0


class StubMessages:
    """Imita client.messages: guarda os argumentos e devolve uma resposta pronta."""

    def __init__(self, response: Any) -> None:
        self.response = response
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.response

    parse = create


def make_response() -> SimpleNamespace:
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            TextBlock(type="text", text="Olá, "),
            TextBlock(type="text", text="tudo certo."),
        ],
        usage=SimpleNamespace(
            input_tokens=1_500,
            output_tokens=300,
            cache_read_input_tokens=None,
            cache_creation_input_tokens=None,
        ),
        stop_reason="end_turn",
    )


def test_anthropic_chat_sends_cheap_params_and_reads_text() -> None:
    messages = StubMessages(make_response())
    client = cast(anthropic.Anthropic, SimpleNamespace(messages=messages))
    # Valores explícitos para o teste não depender do que estiver no seu .env.
    settings = Settings(
        anthropic_api_key=SecretStr("x"),
        llm_model="claude-haiku-5-5",
        llm_max_tokens=512,
        llm_effort="low",
    )
    chat = AnthropicChat(client, settings)

    result = chat.complete(system="Você é um copiloto.", user="Oi")

    assert messages.kwargs["model"] == "claude-haiku-5-5"
    assert messages.kwargs["max_tokens"] == 512
    assert messages.kwargs["output_config"] == {"effort": "low"}
    assert result.text == "Olá, tudo certo."
    assert result.cost_usd == pytest.approx(0.0003)


class Saida(BaseModel):
    resposta: str


def make_chat(response: Any) -> tuple[AnthropicChat, StubMessages]:
    messages = StubMessages(response)
    client = cast(anthropic.Anthropic, SimpleNamespace(messages=messages))
    settings = Settings(anthropic_api_key=SecretStr("x"), llm_model="claude-haiku-5-5")
    return AnthropicChat(client, settings), messages


def test_complete_structured_sends_schema_type_and_returns_parsed() -> None:
    response = make_response()
    response.parsed_output = Saida(resposta="ok")
    chat, messages = make_chat(response)

    result = chat.complete_structured(system="s", user="u", output=Saida)

    assert messages.kwargs["output_format"] is Saida
    assert result.output == Saida(resposta="ok")
    assert result.usage.output_tokens == 300


def test_complete_structured_without_parsed_output_raises() -> None:
    response = make_response()
    response.stop_reason = "max_tokens"
    response.parsed_output = None
    chat, _ = make_chat(response)

    with pytest.raises(LLMOutputError, match="max_tokens"):
        chat.complete_structured(system="s", user="u", output=Saida)


def test_complete_structured_with_truncated_json_raises_llm_output_error() -> None:
    chat, messages = make_chat(make_response())

    def parse_cortado(**kwargs: Any) -> Any:
        return Saida.model_validate_json('{"resposta": "cortad')

    messages.parse = parse_cortado  # type: ignore[method-assign]

    with pytest.raises(LLMOutputError, match="JSON inválido"):
        chat.complete_structured(system="s", user="u", output=Saida)


def test_fake_chat_records_calls() -> None:
    chat = FakeChat("ok")

    result = chat.complete(system="s", user="u")

    assert result.text == "ok"
    assert chat.calls == [("s", "u")]


def test_build_chat_without_key_fails() -> None:
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        build_chat(Settings(anthropic_api_key=SecretStr("")))
