from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from copiloto.config import Settings, get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.llm import ChatProvider, LLMOutputError, build_chat
from copiloto.prompts import SUGESTAO_SYSTEM
from copiloto.rag import (
    PgRetriever,
    Retriever,
    SugestaoModelo,
    build_user_prompt,
    cited_numbers,
)

app = FastAPI(title="Copiloto de Atendimento", version="0.1.0")


@app.get("/health")
def health(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, str]:
    return {"status": "ok", "env": settings.app_env}


def get_chat(settings: Annotated[Settings, Depends(get_settings)]) -> ChatProvider:
    return build_chat(settings)


def get_retriever(settings: Annotated[Settings, Depends(get_settings)]) -> Retriever:
    # O modelo de embedding fica em cache (lru_cache): carrega uma vez só por processo.
    return PgRetriever(
        embedder=get_fastembed_provider(settings.embed_model),
        database_url=settings.database_url,
        embed_model=settings.embed_model,
    )


class SugestaoRequest(BaseModel):
    # max_length limita o tamanho do prompt e, por tabela, o custo de cada chamada.
    mensagem_cliente: str = Field(min_length=1, max_length=4000)


class Uso(BaseModel):
    input_tokens: int
    output_tokens: int
    custo_usd: float


class Fonte(BaseModel):
    numero: int
    doc_id: str
    titulo: str
    secao: str
    score: float
    citada: bool  # o modelo usou [numero] na sugestão?


class SugestaoResponse(BaseModel):
    resposta_cliente: str
    confirmar_antes: list[str]
    fontes: list[Fonte]
    uso: Uso


@app.post("/sugestao")
def sugestao(
    body: SugestaoRequest,
    chat: Annotated[ChatProvider, Depends(get_chat)],
    retriever: Annotated[Retriever, Depends(get_retriever)],
) -> SugestaoResponse:
    trechos = retriever.retrieve(body.mensagem_cliente)
    try:
        result = chat.complete_structured(
            system=SUGESTAO_SYSTEM,
            user=build_user_prompt(body.mensagem_cliente, trechos),
            output=SugestaoModelo,
        )
    except LLMOutputError as exc:
        # 502: o problema veio do serviço de que dependemos, não do pedido do cliente.
        raise HTTPException(
            status_code=502, detail="o modelo não devolveu uma sugestão válida"
        ) from exc
    sugestao = result.output
    citadas = cited_numbers(
        " ".join([sugestao.resposta_cliente, *sugestao.confirmar_antes]), len(trechos)
    )
    return SugestaoResponse(
        resposta_cliente=sugestao.resposta_cliente,
        confirmar_antes=sugestao.confirmar_antes,
        fontes=[
            Fonte(
                numero=n,
                doc_id=t.doc_id,
                titulo=t.title,
                secao=t.section,
                score=round(t.score, 3),
                citada=n in citadas,
            )
            for n, t in enumerate(trechos, start=1)
        ],
        uso=Uso(
            input_tokens=result.usage.input_tokens,
            output_tokens=result.usage.output_tokens,
            custo_usd=result.usage.cost_usd,
        ),
    )
