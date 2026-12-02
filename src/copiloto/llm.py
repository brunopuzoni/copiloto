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


def somar_uso(a: ChatResult, b: ChatResult) -> ChatResult:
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
class Ferramenta:
    """Uma tool que o modelo pode chamar: o schema de entrada é um modelo pydantic, e
    `executar` recebe a entrada já validada e devolve um resultado também pydantic.

    O resultado vai ao modelo como JSON e volta ao código, intacto, em
    `StructuredResult.chamadas`: quem decide em cima dele são as regras, não o modelo.
    """

    nome: str
    descricao: str
    entrada: type[BaseModel]
    executar: Callable[[Any], BaseModel]


@dataclass(frozen=True)
class ChamadaFerramenta:
    nome: str
    entrada: BaseModel
    resultado: BaseModel


def executar_ferramenta(
    ferramentas: Sequence[Ferramenta], nome: str, dados: object
) -> tuple[ChamadaFerramenta | None, str, bool]:
    """Roda a tool pedida pelo modelo: (chamada, conteúdo para o modelo, é erro?).

    Tool desconhecida ou entrada inválida não derruba a requisição: o erro volta ao
    modelo como tool_result com is_error, e ele pode corrigir a chamada.
    """
    ferramenta = next((f for f in ferramentas if f.nome == nome), None)
    if ferramenta is None:
        return None, f"ferramenta desconhecida: {nome}", True
    try:
        entrada = ferramenta.entrada.model_validate(dados)
    except ValidationError as exc:
        return None, f"entrada inválida: {exc.errors()[0]['msg']}", True
    resultado = ferramenta.executar(entrada)
    return ChamadaFerramenta(nome, entrada, resultado), resultado.model_dump_json(), False


@dataclass(frozen=True)
class StructuredResult[M: BaseModel]:
    """Saída já validada contra o schema, mais o uso de tokens da chamada."""

    output: M
    usage: ChatResult
    chamadas: list[ChamadaFerramenta] = field(default_factory=list)  # tools executadas


class LLMOutputError(RuntimeError):
    """O modelo não devolveu uma saída que valide contra o schema (recusa, corte etc.)."""


class LLMIndisponivelError(RuntimeError):
    """A API não atendeu: limite de uso, sobrecarga, rede, ou chave/créditos com problema.

    `retentavel` diz se vale tentar de novo mais tarde (429, 5xx, rede) ou se precisa
    de alguém mexer na conta (chave inválida ou expirada, sem crédito). O SDK já tentou
    de novo 2 vezes, com espera, antes de chegar aqui.
    """

    def __init__(self, motivo: str, *, retentavel: bool) -> None:
        super().__init__(motivo)
        self.retentavel = retentavel


def _traduzir_erro(exc: anthropic.APIError) -> LLMIndisponivelError | None:
    """Erro do SDK -> LLMIndisponivelError, ou None se for erro nosso (400, 404...).

    A ordem importa: as classes mais específicas primeiro. OverloadedError (529) é
    subclasse de InternalServerError, e APITimeoutError de APIConnectionError.
    """
    if isinstance(exc, anthropic.RateLimitError):
        return LLMIndisponivelError("limite de uso da API (429)", retentavel=True)
    if isinstance(exc, anthropic.InternalServerError):
        return LLMIndisponivelError(
            f"API sobrecarregada ou com erro ({exc.status_code})", retentavel=True
        )
    if isinstance(exc, anthropic.APIConnectionError):
        return LLMIndisponivelError("sem conexão com a API ou timeout", retentavel=True)
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return LLMIndisponivelError(
            "chave da API inválida, expirada ou sem permissão", retentavel=False
        )
    if isinstance(exc, anthropic.APIStatusError) and exc.type == "billing_error":
        return LLMIndisponivelError("conta sem crédito na API", retentavel=False)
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
        ferramentas: Sequence[Ferramenta],
        max_iteracoes: int = 4,
    ) -> StructuredResult[M]: ...


MAX_ITERACOES_TOOLS = 4


def _tool_param(f: Ferramenta) -> ToolParam:
    return {
        "name": f.nome,
        "description": f.descricao,
        "input_schema": f.entrada.model_json_schema(),
    }


def _bloco_para_historico(bloco: Any) -> dict[str, Any]:
    """Bloco da resposta -> parâmetro para mandar de volta no histórico.

    Os blocos de thinking têm que voltar intactos (com a assinatura) quando há tool use.
    `parsed_output` é um campo só do SDK: a API recusaria.
    """
    dados: dict[str, Any] = bloco.model_dump(exclude_none=True)
    dados.pop("parsed_output", None)
    return dados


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


def _system_em_cache(system: str) -> list[TextBlockParam]:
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
                system=_system_em_cache(system),
                messages=[{"role": "user", "content": user}],
            )
        except anthropic.APIError as exc:
            raise _traduzir_erro(exc) or exc from exc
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
        ferramentas: Sequence[Ferramenta],
        max_iteracoes: int = MAX_ITERACOES_TOOLS,
    ) -> StructuredResult[M]:
        """Loop de tool use: o modelo pede tools, o código executa e devolve os
        resultados, até o modelo responder com a saída estruturada.

        `max_iteracoes` limita o número de chamadas à API: um modelo que fica pedindo
        tools para sempre vira LLMOutputError, não uma conta sem fim.
        """
        tools = [_tool_param(f) for f in ferramentas]
        messages: list[Any] = [{"role": "user", "content": user}]
        chamadas: list[ChamadaFerramenta] = []
        uso: ChatResult | None = None
        for _ in range(max_iteracoes):
            response = self._parse(system, messages, output, tools)
            uso_chamada = self._result(response)
            uso = somar_uso(uso, uso_chamada) if uso else uso_chamada
            if response.stop_reason != "tool_use":
                r = self._structured(response, uso)
                return StructuredResult(r.output, r.usage, chamadas)
            messages.append(
                {
                    "role": "assistant",
                    "content": [_bloco_para_historico(b) for b in response.content],
                }
            )
            resultados = []
            for bloco in response.content:
                if isinstance(bloco, ToolUseBlock):
                    chamada, conteudo, erro = executar_ferramenta(
                        ferramentas, bloco.name, bloco.input
                    )
                    logger.info("tool %s(%s) erro=%s", bloco.name, json.dumps(bloco.input), erro)
                    if chamada:
                        chamadas.append(chamada)
                    resultados.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": bloco.id,
                            "content": conteudo,
                            "is_error": erro,
                        }
                    )
            messages.append({"role": "user", "content": resultados})
        raise LLMOutputError(f"o modelo passou de {max_iteracoes} chamadas sem terminar")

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
                system=_system_em_cache(system),
                messages=messages,
                **extra,
            )
        except anthropic.APIError as exc:
            raise _traduzir_erro(exc) or exc from exc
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
        tools_pedidas: list[tuple[str, dict[str, Any]]] | None = None,
    ) -> None:
        self.text = text
        # Uma lista devolve uma saída por chamada, em ordem; a última se repete.
        self.structured = structured if isinstance(structured, list) else [structured]
        self.calls: list[tuple[str, str]] = []
        self._structured_calls = 0
        # Tools que o "modelo" pede em complete_structured_with_tools, uma por rodada,
        # antes de devolver a saída. Os resultados ficam em tool_results.
        self.tools_pedidas = tools_pedidas or []
        self.tool_results: list[tuple[str, bool]] = []

    def complete(self, system: str, user: str) -> ChatResult:
        self.calls.append((system, user))
        return _empty_usage(self.text)

    def complete_structured[M: BaseModel](
        self, system: str, user: str, output: type[M]
    ) -> StructuredResult[M]:
        self.calls.append((system, user))
        saida = self.structured[min(self._structured_calls, len(self.structured) - 1)]
        self._structured_calls += 1
        if not isinstance(saida, output):
            raise LLMOutputError(f"FakeChat sem saída do tipo {output.__name__}")
        return StructuredResult(output=saida, usage=_empty_usage(""))

    def complete_structured_with_tools[M: BaseModel](
        self,
        system: str,
        user: str,
        output: type[M],
        ferramentas: Sequence[Ferramenta],
        max_iteracoes: int = MAX_ITERACOES_TOOLS,
    ) -> StructuredResult[M]:
        # Cada tool pedida gasta uma rodada; a resposta final, mais uma.
        if len(self.tools_pedidas) >= max_iteracoes:
            raise LLMOutputError(f"o modelo passou de {max_iteracoes} chamadas sem terminar")
        chamadas = []
        for nome, dados in self.tools_pedidas:
            chamada, conteudo, erro = executar_ferramenta(ferramentas, nome, dados)
            self.tool_results.append((conteudo, erro))
            if chamada:
                chamadas.append(chamada)
        r = self.complete_structured(system, user, output)
        return StructuredResult(r.output, r.usage, chamadas)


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
