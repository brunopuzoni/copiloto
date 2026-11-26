"""Camada de LLM: o resto do app depende só de `ChatProvider`, nunca do SDK direto.

Hoje a implementação real é a API da Anthropic (ADR 0003). Quando o Bedrock liberar,
entra um `BedrockChat` com a mesma interface e nada fora deste arquivo muda.
"""

import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import anthropic
from anthropic.types import TextBlock

from copiloto.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Price:
    """US$ por milhão de tokens (MTok)."""

    input: float
    output: float
    cache_read: float
    cache_write: float


# Conferido em https://platform.claude.com/docs/en/about-claude/pricing em 2026-11-26.
# Vale para prompts de até 100 mil tokens; acima disso o Haiku 5.5 custa 5x mais.
PRICES: dict[str, Price] = {
    "claude-haiku-5-5": Price(input=0.10, output=0.50, cache_read=0.01, cache_write=0.125),
}


@dataclass(frozen=True)
class ChatResult:
    text: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    stop_reason: str | None
    cost_usd: float


class ChatProvider(Protocol):
    def complete(self, system: str, user: str) -> ChatResult: ...


def estimate_cost(
    model: str,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float:
    """Custo em US$ de uma chamada. Modelo sem preço cadastrado devolve 0 e avisa no log."""
    price = PRICES.get(model)
    if price is None:
        logger.warning("Sem preço cadastrado para o modelo %s; custo registrado como 0", model)
        return 0.0
    total = (
        input_tokens * price.input
        + output_tokens * price.output
        + cache_read_tokens * price.cache_read
        + cache_write_tokens * price.cache_write
    )
    return total / 1_000_000


class AnthropicChat:
    def __init__(self, client: anthropic.Anthropic, settings: Settings) -> None:
        self._client = client
        self._model = settings.llm_model
        self._max_tokens = settings.llm_max_tokens
        self._effort = settings.llm_effort

    def complete(self, system: str, user: str) -> ChatResult:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=self._max_tokens,
            output_config={"effort": self._effort},
            system=system,
            messages=[{"role": "user", "content": user}],
        )

        # A resposta pode trazer blocos de "thinking" antes do texto: junta só os de texto.
        text = "".join(block.text for block in response.content if isinstance(block, TextBlock))

        usage = response.usage
        cache_read = usage.cache_read_input_tokens or 0
        cache_write = usage.cache_creation_input_tokens or 0
        cost = estimate_cost(
            self._model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
        )

        if response.stop_reason == "max_tokens":
            logger.warning("Resposta cortada no limite de %s tokens", self._max_tokens)
        elif response.stop_reason == "refusal":
            logger.warning("O modelo recusou a resposta")

        logger.info(
            "llm model=%s in=%d out=%d cache_read=%d cache_write=%d cost_usd=%.6f stop=%s",
            self._model,
            usage.input_tokens,
            usage.output_tokens,
            cache_read,
            cache_write,
            cost,
            response.stop_reason,
        )

        return ChatResult(
            text=text,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            stop_reason=response.stop_reason,
            cost_usd=cost,
        )


class FakeChat:
    """Para testes: não chama rede, não gasta token."""

    def __init__(self, text: str = "resposta fake") -> None:
        self.text = text
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> ChatResult:
        self.calls.append((system, user))
        return ChatResult(
            text=self.text,
            input_tokens=0,
            output_tokens=0,
            cache_read_tokens=0,
            cache_write_tokens=0,
            stop_reason="end_turn",
            cost_usd=0.0,
        )


@lru_cache
def get_anthropic_client(api_key: str) -> anthropic.Anthropic:
    # O pydantic-settings lê o .env mas não exporta para os.environ, então o SDK
    # não acharia ANTHROPIC_API_KEY sozinho: passamos a chave explicitamente.
    return anthropic.Anthropic(api_key=api_key)


def build_chat(settings: Settings) -> ChatProvider:
    api_key = settings.anthropic_api_key.get_secret_value()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY não definida no .env")
    return AnthropicChat(get_anthropic_client(api_key), settings)
