"""LLM como juiz: confere se a sugestão é fiel aos trechos que o copiloto recebeu.

As checagens por regex (evals.py) só veem se um fato aparece. Não percebem uma frase
que inventa algo, nem uma sugestão que diz "sim, pode" e depois "talvez não possa".
O juiz lê os mesmos trechos que o copiloto leu e aponta, frase a frase, o que não tem
suporte e o que se contradiz. O veredito "fiel" é calculado no código a partir dessas
listas, para o critério ser sempre o mesmo e auditável.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, Field

from copiloto.config import Settings
from copiloto.llm import AnthropicChat, ChatProvider, ChatResult, get_anthropic_client
from copiloto.rag import SugestaoModelo, format_context
from copiloto.store import SearchResult

JUIZ_SYSTEM = (
    "Você avalia sugestões de um copiloto para atendentes de banco. Você recebe os "
    "trechos das políticas que o copiloto viu (<trechos>), a mensagem do cliente "
    "(<mensagem_cliente>) e a sugestão do copiloto (<sugestao>), com o texto para o "
    "cliente e os itens que o atendente deve confirmar antes.\n\n"
    "Leia a sugestão frase a frase e verifique:\n"
    "1. Afirmações sem suporte: prazo, valor, regra, condição ou promessa que não está "
    "nos trechos, ou que os trechos contradizem. Paráfrase fiel conta como suporte. "
    'Cortesia sem conteúdo ("lamentamos o transtorno") não conta. Um item que só pede '
    "ao atendente para verificar algo não é afirmação.\n"
    "2. Contradições: a sugestão afirma algo e depois o contrário, ou responde com "
    'certeza ("sim, pode") algo que ela mesma diz depender de confirmação.\n'
    "3. Se a sugestão trata do que o cliente perguntou. Quando nenhum trecho cobre a "
    "pergunta, dizer isso e mandar o atendente confirmar conta como tratar da pergunta.\n\n"
    "Seja rigoroso: na dúvida, aponte. Em cada problema, copie a frase exata da sugestão "
    "e diga em poucas palavras o que está errado."
)


class Veredito(BaseModel):
    # A ordem dos campos importa: o modelo gera na ordem do schema, então as evidências
    # vêm antes da conclusão, como num raciocínio.
    afirmacoes_sem_suporte: list[str] = Field(
        description="Frases da sugestão sem suporte nos trechos, cada uma com o motivo."
    )
    contradicoes: list[str] = Field(
        description="Partes da sugestão que se contradizem, cada uma com o motivo."
    )
    responde_a_pergunta: bool = Field(description="A sugestão trata do que o cliente perguntou?")
    comentario: str = Field(description="Uma frase resumindo a avaliação.")


@dataclass(frozen=True)
class Julgamento:
    veredito: Veredito
    uso: ChatResult

    @property
    def fiel(self) -> bool:
        v = self.veredito
        return not v.afirmacoes_sem_suporte and not v.contradicoes


def build_juiz_prompt(
    mensagem_cliente: str, trechos: Sequence[SearchResult], sugestao: SugestaoModelo
) -> str:
    confirmar = "\n".join(f"- {item}" for item in sugestao.confirmar_antes) or "(nenhum)"
    return (
        f"<trechos>\n{format_context(trechos)}\n</trechos>\n\n"
        f"<mensagem_cliente>\n{mensagem_cliente}\n</mensagem_cliente>\n\n"
        f"<sugestao>\n<resposta_cliente>\n{sugestao.resposta_cliente}\n</resposta_cliente>\n"
        f"<confirmar_antes>\n{confirmar}\n</confirmar_antes>\n</sugestao>"
    )


def julgar(
    chat: ChatProvider,
    mensagem_cliente: str,
    trechos: Sequence[SearchResult],
    sugestao: SugestaoModelo,
) -> Julgamento:
    result = chat.complete_structured(
        system=JUIZ_SYSTEM,
        user=build_juiz_prompt(mensagem_cliente, trechos, sugestao),
        output=Veredito,
    )
    return Julgamento(veredito=result.output, uso=result.usage)


def build_juiz(settings: Settings, model: str | None = None) -> ChatProvider:
    """Um ChatProvider com o modelo, o effort e o max_tokens do juiz."""
    api_key = settings.anthropic_api_key.get_secret_value()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY não definida no .env")
    juiz_settings = settings.model_copy(
        update={
            "llm_model": model or settings.juiz_model,
            "llm_effort": settings.juiz_effort,
            "llm_max_tokens": settings.juiz_max_tokens,
        }
    )
    return AnthropicChat(get_anthropic_client(api_key), juiz_settings)
