"""Camada de LLM: o resto do app depende só de `ChatProvider`, nunca do SDK direto.

Hoje a implementação real é a API da Anthropic (ADR 0003). Quando o Bedrock liberar,
entra um `BedrockChat` com a mesma interface e nada fora deste arquivo muda.
"""

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Protocol

import anthropic
from anthropic.types import TextBlock, TextBlockParam, ToolParam, ToolUseBlock
from pydantic import BaseModel, ValidationError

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
# Haiku: vale para prompts de até 100 mil tokens; acima disso custa 5x mais.
PRICES: dict[str, Price] = {
    "claude-haiku-5-5": Price(input=0.10, output=0.50, cache_read=0.01, cache_write=0.125),
    # Opção de juiz mais forte (scripts de avaliação), 20x o preço do Haiku.
    "claude-sonnet-5-5": Price(input=2.00, output=10.00, cache_read=0.10, cache_write=2.50),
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


def sum_usage(a: ChatResult, b: ChatResult) -> ChatResult:
    """Uso de duas chamadas somado (quando uma sugestão precisa ser gerada de novo)."""
    return ChatResult(
        text=b.text,
        input_tokens=a.input_tokens + b.input_tokens,
        output_tokens=a.output_tokens + b.output_tokens,
        cache_read_tokens=a.cache_read_tokens + b.cache_read_tokens,
        cache_write_tokens=a.cache_write_tokens + b.cache_write_tokens,
        stop_reason=b.stop_reason,
        cost_usd=a.cost_usd + b.cost_usd,
    )


@dataclass(frozen=True)
class Tool:
    """Uma tool que o modelo pode chamar: o schema de entrada é um modelo pydantic, e
    `run` recebe a entrada já validada e devolve um resultado também pydantic.

    O resultado vai ao modelo como JSON e volta ao código, intacto, em
    `StructuredResult.tool_calls`: quem decide em cima dele são as regras, não o modelo.
    """

    name: str
    description: str
    input_model: type[BaseModel]
    run: Callable[[Any], BaseModel]


@dataclass(frozen=True)
class ToolCall:
    name: str
    input: BaseModel
    result: BaseModel


def run_tool(tools: Sequence[Tool], name: str, data: object) -> tuple[ToolCall | None, str, bool]:
    """Roda a tool pedida pelo modelo: (chamada, conteúdo para o modelo, é erro?).

    Tool desconhecida ou entrada inválida não derruba a requisição: o erro volta ao
    modelo como tool_result com is_error, e ele pode corrigir a chamada.
    """
    tool = next((t for t in tools if t.name == name), None)
    if tool is None:
        return None, f"tool desconhecida: {name}", True
    try:
        tool_input = tool.input_model.model_validate(data)
    except ValidationError as exc:
        return None, f"entrada inválida: {exc.errors()[0]['msg']}", True
    result = tool.run(tool_input)
    return ToolCall(name, tool_input, result), result.model_dump_json(), False


@dataclass(frozen=True)
class StructuredResult[M: BaseModel]:
    """Saída já validada contra o schema, mais o uso de tokens da chamada."""

    output: M
    usage: ChatResult
    tool_calls: list[ToolCall] = field(default_factory=list)  # tools executadas


class LLMOutputError(RuntimeError):
    """O modelo não devolveu uma saída que valide contra o schema (recusa, corte etc.)."""


class LLMUnavailableError(RuntimeError):
    """A API não atendeu: limite de uso, sobrecarga, rede, ou chave/créditos com problema.

    `retryable` diz se vale tentar de novo mais tarde (429, 5xx, rede) ou se precisa
    de alguém mexer na conta (chave inválida ou expirada, sem crédito). O SDK já tentou
    de novo 2 vezes, com espera, antes de chegar aqui.
    """

    def __init__(self, reason: str, *, retryable: bool) -> None:
        super().__init__(reason)
        self.retryable = retryable


def _translate_error(exc: anthropic.APIError) -> LLMUnavailableError | None:
    """Erro do SDK -> LLMUnavailableError, ou None se for erro nosso (400, 404...).

    A ordem importa: as classes mais específicas primeiro. OverloadedError (529) é
    subclasse de InternalServerError, e APITimeoutError de APIConnectionError.
    """
    if isinstance(exc, anthropic.RateLimitError):
        return LLMUnavailableError("limite de uso da API (429)", retryable=True)
    if isinstance(exc, anthropic.InternalServerError):
        return LLMUnavailableError(
            f"API sobrecarregada ou com erro ({exc.status_code})", retryable=True
        )
    if isinstance(exc, anthropic.APIConnectionError):
        return LLMUnavailableError("sem conexão com a API ou timeout", retryable=True)
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return LLMUnavailableError(
            "chave da API inválida, expirada ou sem permissão", retryable=False
        )
    if isinstance(exc, anthropic.APIStatusError) and exc.type == "billing_error":
        return LLMUnavailableError("conta sem crédito na API", retryable=False)
    return None


class ChatProvider(Protocol):
    def complete(self, system: str, user: str) -> ChatResult: ...

    def complete_structured[M: BaseModel](
        self, system: str, user: str, output: type[M]
    ) -> StructuredResult[M]: ...

    def complete_structured_with_tools[M: BaseModel](
        self,
        system: str,
        user: str,
        output: type[M],
        tools: Sequence[Tool],
        max_iterations: int = 4,
    ) -> StructuredResult[M]: ...


MAX_TOOL_ITERATIONS = 4


def _tool_param(t: Tool) -> ToolParam:
    return {
        "name": t.name,
        "description": t.description,
        "input_schema": t.input_model.model_json_schema(),
    }


def _block_to_history(block: Any) -> dict[str, Any]:
    """Bloco da resposta -> parâmetro para mandar de volta no histórico.

    Os blocos de thinking têm que voltar intactos (com a assinatura) quando há tool use.
    `parsed_output` é um campo só do SDK: a API recusaria.
    """
    data: dict[str, Any] = block.model_dump(exclude_none=True)
    data.pop("parsed_output", None)
    return data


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


def _cached_system(system: str) -> list[TextBlockParam]:
    """System prompt como bloco com cache_control: o prefixo até aqui (schema de saída e
    system) é igual em toda chamada, então vai para o cache por 5 minutos. A leitura do
    cache custa 10% do preço de entrada; a escrita, 125%.

    Abaixo do mínimo do modelo (512 tokens no Haiku 5.5) o cache é ignorado em silêncio,
    sem erro: é o caso do prompt curto da reescrita. Confira em cache_read_tokens.
    """
    return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]


class AnthropicChat:
    def __init__(self, client: anthropic.Anthropic, settings: Settings) -> None:
        self._client = client
        self._model = settings.llm_model
        self._max_tokens = settings.llm_max_tokens
        self._effort = settings.llm_effort

    def complete(self, system: str, user: str) -> ChatResult:
        try:
            response = self._client.messages.create(
                model=self._model,
                max_tokens=self._max_tokens,
                output_config={"effort": self._effort},
                system=_cached_system(system),
                messages=[{"role": "user", "content": user}],
            )
        except anthropic.APIError as exc:
            raise _translate_error(exc) or exc from exc
        return self._result(response)

    def complete_structured[M: BaseModel](
        self, system: str, user: str, output: type[M]
    ) -> StructuredResult[M]:
        response = self._parse(system, [{"role": "user", "content": user}], output)
        return self._structured(response)

    def complete_structured_with_tools[M: BaseModel](
        self,
        system: str,
        user: str,
        output: type[M],
        tools: Sequence[Tool],
        max_iterations: int = MAX_TOOL_ITERATIONS,
    ) -> StructuredResult[M]:
        """Loop de tool use: o modelo pede tools, o código executa e devolve os
        resultados, até o modelo responder com a saída estruturada.

        `max_iterations` limita o número de chamadas à API: um modelo que fica pedindo
        tools para sempre vira LLMOutputError, não uma conta sem fim.
        """
        tool_params = [_tool_param(t) for t in tools]
        messages: list[Any] = [{"role": "user", "content": user}]
        tool_calls: list[ToolCall] = []
        usage: ChatResult | None = None
        for _ in range(max_iterations):
            response = self._parse(system, messages, output, tool_params)
            call_usage = self._result(response)
            usage = sum_usage(usage, call_usage) if usage else call_usage
            if response.stop_reason != "tool_use":
                r = self._structured(response, usage)
                return StructuredResult(r.output, r.usage, tool_calls)
            messages.append(
                {
                    "role": "assistant",
                    "content": [_block_to_history(b) for b in response.content],
                }
            )
            results = []
            for block in response.content:
                if isinstance(block, ToolUseBlock):
                    call, content, is_error = run_tool(tools, block.name, block.input)
                    logger.info(
                        "tool %s(%s) is_error=%s", block.name, json.dumps(block.input), is_error
                    )
                    if call:
                        tool_calls.append(call)
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": content,
                            "is_error": is_error,
                        }
                    )
            messages.append({"role": "user", "content": results})
        raise LLMOutputError(f"o modelo passou de {max_iterations} chamadas sem terminar")

    def _parse(
        self,
        system: str,
        messages: list[Any],
        output: type[BaseModel],
        tools: list[ToolParam] | None = None,
    ) -> Any:
        # O SDK gera o JSON Schema a partir do modelo Pydantic, manda em
        # output_config.format e valida a resposta de volta no mesmo tipo.
        extra: dict[str, Any] = {"tools": tools} if tools else {}
        try:
            return self._client.messages.parse(
                model=self._model,
                max_tokens=self._max_tokens,
                output_config={"effort": self._effort},
                output_format=output,
                system=_cached_system(system),
                messages=messages,
                **extra,
            )
        except anthropic.APIError as exc:
            raise _translate_error(exc) or exc from exc
        except ValidationError as exc:
            # Resposta cortada no meio do JSON (em geral max_tokens: o raciocínio do
            # modelo também conta no limite). O SDK tenta validar e o pydantic falha
            # antes de devolver a resposta, então o stop_reason não chega aqui.
            raise LLMOutputError(
                f"JSON inválido na saída estruturada ({output.__name__}): {exc.errors()[0]['msg']}"
            ) from exc

    def _structured(self, response: Any, usage: ChatResult | None = None) -> StructuredResult[Any]:
        usage = usage or self._result(response)
        # O schema é garantido só quando a resposta termina normalmente. Recusa ou corte
        # por max_tokens deixam parsed_output vazio, e aí não há o que devolver.
        parsed = response.parsed_output
        if parsed is None:
            raise LLMOutputError(f"saída estruturada ausente (stop_reason={usage.stop_reason})")
        return StructuredResult(output=parsed, usage=usage)

    def _result(self, response: Any) -> ChatResult:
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

    def __init__(
        self,
        text: str = "resposta fake",
        structured: BaseModel | list[BaseModel] | None = None,
        requested_tools: list[tuple[str, dict[str, Any]]] | None = None,
    ) -> None:
        self.text = text
        # Uma lista devolve uma saída por chamada, em ordem; a última se repete.
        self.structured = structured if isinstance(structured, list) else [structured]
        self.calls: list[tuple[str, str]] = []
        self._structured_calls = 0
        # Tools que o "modelo" pede em complete_structured_with_tools, uma por rodada,
        # antes de devolver a saída. Os resultados ficam em tool_results.
        self.requested_tools = requested_tools or []
        self.tool_results: list[tuple[str, bool]] = []

    def complete(self, system: str, user: str) -> ChatResult:
        self.calls.append((system, user))
        return _empty_usage(self.text)

    def complete_structured[M: BaseModel](
        self, system: str, user: str, output: type[M]
    ) -> StructuredResult[M]:
        self.calls.append((system, user))
        out = self.structured[min(self._structured_calls, len(self.structured) - 1)]
        self._structured_calls += 1
        if not isinstance(out, output):
            raise LLMOutputError(f"FakeChat sem saída do tipo {output.__name__}")
        return StructuredResult(output=out, usage=_empty_usage(""))

    def complete_structured_with_tools[M: BaseModel](
        self,
        system: str,
        user: str,
        output: type[M],
        tools: Sequence[Tool],
        max_iterations: int = MAX_TOOL_ITERATIONS,
    ) -> StructuredResult[M]:
        # Cada tool pedida gasta uma rodada; a resposta final, mais uma.
        if len(self.requested_tools) >= max_iterations:
            raise LLMOutputError(f"o modelo passou de {max_iterations} chamadas sem terminar")
        tool_calls = []
        for name, data in self.requested_tools:
            call, content, is_error = run_tool(tools, name, data)
            self.tool_results.append((content, is_error))
            if call:
                tool_calls.append(call)
        r = self.complete_structured(system, user, output)
        return StructuredResult(r.output, r.usage, tool_calls)


def _empty_usage(text: str) -> ChatResult:
    return ChatResult(
        text=text,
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
