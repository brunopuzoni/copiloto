from typing import Annotated

from fastapi import Depends, FastAPI
from pydantic import BaseModel, Field

from copiloto.config import Settings, get_settings
from copiloto.llm import ChatProvider, build_chat
from copiloto.prompts import SUGESTAO_SYSTEM

app = FastAPI(title="Copiloto de Atendimento", version="0.1.0")


@app.get("/health")
def health(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, str]:
    return {"status": "ok", "env": settings.app_env}


def get_chat(settings: Annotated[Settings, Depends(get_settings)]) -> ChatProvider:
    return build_chat(settings)


class SugestaoRequest(BaseModel):
    # max_length limita o tamanho do prompt e, por tabela, o custo de cada chamada.
    mensagem_cliente: str = Field(min_length=1, max_length=4000)


class Uso(BaseModel):
    input_tokens: int
    output_tokens: int
    custo_usd: float


class SugestaoResponse(BaseModel):
    sugestao: str
    uso: Uso


@app.post("/sugestao")
def sugestao(
    body: SugestaoRequest, chat: Annotated[ChatProvider, Depends(get_chat)]
) -> SugestaoResponse:
    result = chat.complete(system=SUGESTAO_SYSTEM, user=body.mensagem_cliente)
    return SugestaoResponse(
        sugestao=result.text,
        uso=Uso(
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            custo_usd=result.cost_usd,
        ),
    )
