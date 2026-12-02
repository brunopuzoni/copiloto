import logging
from datetime import date
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from copiloto.config import Settings, get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.llm import (
    ChatProvider,
    Ferramenta,
    LLMIndisponivelError,
    LLMOutputError,
    build_chat,
)
from copiloto.rag import PgRetriever, Retriever, sugerir
from copiloto.sistemas import SistemasMock

app = FastAPI(title="Copiloto de Atendimento", version="0.1.0")
logger = logging.getLogger(__name__)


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
        busca=settings.rag_busca,
        peso_texto=settings.rag_peso_texto,
        documentos=settings.rag_documentos,
    )


@lru_cache
def _sistemas() -> SistemasMock:
    return SistemasMock.carregar()


def get_ferramentas(settings: Annotated[Settings, Depends(get_settings)]) -> list[Ferramenta]:
    # Os sistemas mock são lidos do disco uma vez por processo (lru_cache).
    return _sistemas().ferramentas() if settings.rag_ferramentas else []


def get_hoje() -> date:
    # Uma dependência só para a data: os testes trocam por uma data fixa, e as regras
    # de prazo ficam determinísticas.
    return date.today()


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
    avisos: list[str]  # alertas para o atendente (ex.: abertura com "sim" sem garantia)
    uso: Uso


@app.post("/sugestao")
def sugestao(
    body: SugestaoRequest,
    chat: Annotated[ChatProvider, Depends(get_chat)],
    retriever: Annotated[Retriever, Depends(get_retriever)],
    settings: Annotated[Settings, Depends(get_settings)],
    hoje: Annotated[date, Depends(get_hoje)],
    ferramentas: Annotated[list[Ferramenta], Depends(get_ferramentas)],
) -> SugestaoResponse:
    try:
        gerada = sugerir(
            body.mensagem_cliente,
            chat,
            retriever,
            settings.rag_k,
            settings.rag_reescrever,
            regras=settings.rag_regras,
            hoje=hoje,
            ferramentas=ferramentas,
            limiar_fora_do_escopo=settings.rag_limiar_fora_do_escopo,
        )
    except LLMIndisponivelError as exc:
        # 503: o serviço de que dependemos está fora agora. Retry-After só quando
        # esperar resolve; chave expirada ou sem crédito precisa de alguém na conta.
        logger.error("LLM indisponível: %s (retentável=%s)", exc, exc.retentavel)
        headers = {"Retry-After": "30"} if exc.retentavel else None
        raise HTTPException(
            status_code=503, detail="o serviço de IA está indisponível", headers=headers
        ) from exc
    except LLMOutputError as exc:
        # 502: o problema veio do serviço de que dependemos, não do pedido do cliente.
        raise HTTPException(
            status_code=502, detail="o modelo não devolveu uma sugestão válida"
        ) from exc
    return SugestaoResponse(
        resposta_cliente=gerada.sugestao.resposta_cliente,
        confirmar_antes=gerada.sugestao.confirmar_antes,
        fontes=[
            Fonte(
                numero=n,
                doc_id=t.doc_id,
                titulo=t.title,
                secao=t.section,
                score=round(t.score, 3),
                citada=n in gerada.citadas,
            )
            for n, t in enumerate(gerada.trechos, start=1)
        ],
        avisos=gerada.avisos,
        uso=Uso(
            input_tokens=gerada.uso.input_tokens,
            output_tokens=gerada.uso.output_tokens,
            custo_usd=gerada.uso.cost_usd,
        ),
    )
