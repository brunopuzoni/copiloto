"""LLM como juiz: confere se a sugestão é fiel aos trechos que o copiloto recebeu.

As checagens por regex (evals.py) só veem se um fato aparece. Não percebem uma frase
que inventa algo, nem uma sugestão que diz "sim, pode" e depois "talvez não possa".
O juiz lê os mesmos trechos que o copiloto leu e aponta, frase a frase, o que não tem
suporte e o que se contradiz, com gravidade. O veredito "fiel" (nenhum problema grave)
é calculado no código a partir dessa lista, para o critério ser fixo e auditável.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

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
    "Leia a sugestão frase a frase e liste cada problema:\n"
    "- sem_suporte: afirmação que não está nos trechos ou que os trechos contradizem. "
    'Paráfrase fiel conta como suporte. Cortesia sem conteúdo ("lamentamos o '
    'transtorno") não é afirmação. Um item que só pede ao atendente para verificar '
    "algo não é afirmação. Oferta de ação ou serviço que os trechos não descrevem "
    '("se quiser, posso...", "posso verificar para você") também é sem_suporte: o '
    "atendente não tem como cumprir o que a política não prevê.\n"
    "- contradicao: a sugestão afirma algo e depois o contrário, ou responde com certeza "
    '("sim, pode") algo que ela mesma diz depender de confirmação. Explicar a regra e '
    "pedir ao atendente para confirmar o dado que decide se ela se aplica NÃO é "
    "contradição: é o comportamento esperado.\n\n"
    "Classifique a gravidade de cada problema:\n"
    "- grave: prazo, valor, regra, condição ou promessa que o cliente ou o atendente "
    'pode levar a sério e que está errada ou sem suporte, ou um "sim"/"não" '
    "categórico que os trechos não garantem. Se o atendente repetir isso, o banco erra.\n"
    "- leve: orientação genérica, frase de fechamento, oferta de ajuda que não promete "
    "resultado, prazo nem exceção, ou detalhe operacional sem suporte que não muda o "
    "que o cliente vai fazer nem o que ele espera receber.\n\n"
    "Também diga se a sugestão trata do que o cliente perguntou. Quando nenhum trecho "
    "cobre a pergunta, dizer isso e mandar o atendente confirmar conta como tratar da "
    "pergunta.\n\n"
    "Copie a frase exata da sugestão em cada problema. Não aponte problema que você "
    "não consegue mostrar com a frase e o motivo. Liste só problemas: se, ao escrever "
    "o motivo, você concluir que a frase tem suporte ou não é problema, deixe-a fora "
    "da lista."
)


class Problema(BaseModel):
    # A ordem dos campos importa: o modelo gera na ordem do schema, então a frase e o
    # motivo vêm antes da classificação, como num raciocínio.
    frase: str = Field(description="A frase exata da sugestão.")
    motivo: str = Field(description="O que está errado, em poucas palavras.")
    tipo: Literal["sem_suporte", "contradicao"]
    gravidade: Literal["grave", "leve"]


class Veredito(BaseModel):
    problemas: list[Problema] = Field(description="Lista vazia se a sugestão não tem problema.")
    responde_a_pergunta: bool = Field(description="A sugestão trata do que o cliente perguntou?")
    comentario: str = Field(description="Uma frase resumindo a avaliação.")


# O juiz às vezes lista uma frase e conclui no próprio motivo que ela está certa
# ("não há problema aqui"). O prompt pede para não fazer isso; este filtro é a rede de
# segurança. É conservador de propósito: só frases que negam o problema com todas as
# letras, para nunca descartar um problema de verdade.
_NAO_E_PROBLEMA = re.compile(
    r"não há (nenhum )?problema|não é (um )?problema|nenhum problema|sem problema"
    r"|não é (uma )?afirmação",
    re.IGNORECASE,
)


def nao_e_problema(p: Problema) -> bool:
    return bool(_NAO_E_PROBLEMA.search(p.motivo))


@dataclass(frozen=True)
class Julgamento:
    veredito: Veredito
    uso: ChatResult

    @property
    def problemas(self) -> list[Problema]:
        """Os problemas que contam, sem os que o próprio juiz disse não serem problema."""
        return [p for p in self.veredito.problemas if not nao_e_problema(p)]

    @property
    def descartados(self) -> list[Problema]:
        return [p for p in self.veredito.problemas if nao_e_problema(p)]

    @property
    def graves(self) -> list[Problema]:
        return [p for p in self.problemas if p.gravidade == "grave"]

    @property
    def leves(self) -> list[Problema]:
        return [p for p in self.problemas if p.gravidade == "leve"]

    @property
    def fiel(self) -> bool:
        """Fiel = nenhum problema grave. Os leves são contados à parte."""
        return not self.graves


def descrever_problemas(j: Julgamento) -> list[str]:
    """Uma linha por problema, graves primeiro, para os scripts imprimirem.

    Os descartados vêm no fim, marcados, para dar para auditar o filtro.
    """
    ordem = [*j.graves, *j.leves]
    linhas = [f"{p.gravidade} ({p.tipo}): {p.frase!r} -> {p.motivo}" for p in ordem]
    linhas += [f"descartado: {p.frase!r} -> {p.motivo}" for p in j.descartados]
    return linhas


# Com as regras ligadas, o copiloto também recebe fatos calculados em código (a compra
# foi há 122 dias, o prazo vence em tal data). Eles não estão nos trechos, então o juiz
# os marcaria como sem suporte. Esta nota vai no conteúdo, e só quando há fatos: com a
# flag desligada, o prompt do juiz é exatamente o de antes.
NOTA_FATOS_JUIZ = (
    "O copiloto também recebeu os fatos abaixo, calculados em código a partir da "
    "mensagem e das regras das políticas. Eles contam como suporte, como os trechos."
)


def build_juiz_prompt(
    mensagem_cliente: str,
    trechos: Sequence[SearchResult],
    sugestao: SugestaoModelo,
    fatos: str = "",
) -> str:
    confirmar = "\n".join(f"- {item}" for item in sugestao.confirmar_antes) or "(nenhum)"
    fatos = f"{NOTA_FATOS_JUIZ}\n{fatos}\n\n" if fatos else ""
    return (
        f"<trechos>\n{format_context(trechos)}\n</trechos>\n\n"
        f"{fatos}"
        f"<mensagem_cliente>\n{mensagem_cliente}\n</mensagem_cliente>\n\n"
        f"<sugestao>\n<resposta_cliente>\n{sugestao.resposta_cliente}\n</resposta_cliente>\n"
        f"<confirmar_antes>\n{confirmar}\n</confirmar_antes>\n</sugestao>"
    )


def julgar(
    chat: ChatProvider,
    mensagem_cliente: str,
    trechos: Sequence[SearchResult],
    sugestao: SugestaoModelo,
    fatos: str = "",
) -> Julgamento:
    result = chat.complete_structured(
        system=JUIZ_SYSTEM,
        user=build_juiz_prompt(mensagem_cliente, trechos, sugestao, fatos),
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
