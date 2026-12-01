"""RAG: busca os trechos das políticas e monta o prompt que o modelo vai responder.

A rota depende só de `Retriever`. A implementação real embeda a pergunta e busca no
pgvector; nos testes entra a `FakeRetriever`, que devolve trechos fixos.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from copiloto.embeddings import EmbeddingProvider
from copiloto.llm import ChatProvider, ChatResult
from copiloto.prompts import SUGESTAO_SYSTEM
from copiloto.store import SearchResult, connect, search, search_hybrid

DEFAULT_K = 3


class SugestaoModelo(BaseModel):
    """O que o modelo tem que devolver. Vira JSON Schema e vai junto na chamada.

    As descrições dos campos também vão no schema: são instruções que o modelo lê.
    """

    resposta_cliente: str = Field(
        description=(
            "Texto pronto para o atendente enviar ao cliente, com as citações [n]. "
            "Sem título, sem aspas e sem notas para o atendente."
        )
    )
    confirmar_antes: list[str] = Field(
        description=(
            "O que o atendente precisa checar antes de enviar, uma frase curta por item, "
            "com citação [n] quando vier de um trecho. Lista vazia se não houver nada."
        )
    )


class Retriever(Protocol):
    def retrieve(self, query: str, k: int = DEFAULT_K) -> list[SearchResult]: ...


@dataclass
class PgRetriever:
    embedder: EmbeddingProvider
    database_url: str
    embed_model: str
    busca: Literal["vetorial", "hibrida"] = "vetorial"
    peso_texto: float = 1.0

    def retrieve(self, query: str, k: int = DEFAULT_K) -> list[SearchResult]:
        vector = self.embedder.embed_query(query)
        # Uma conexão por pergunta é simples e serve por enquanto; pool fica para depois.
        with connect(self.database_url) as conn:
            if self.busca == "hibrida":
                return search_hybrid(
                    conn, query, vector, self.embed_model, k, peso_texto=self.peso_texto
                )
            return search(conn, vector, self.embed_model, k)


@dataclass
class FakeRetriever:
    results: list[SearchResult]

    def retrieve(self, query: str, k: int = DEFAULT_K) -> list[SearchResult]:
        return self.results[:k]


def format_context(results: Sequence[SearchResult]) -> str:
    """Numera os trechos ([1], [2], ...) para o modelo poder citar cada um pelo número."""
    if not results:
        return "(nenhum trecho encontrado)"
    blocos = [
        f"[{n}] {r.doc_id} > {r.section}\n{r.content}" for n, r in enumerate(results, start=1)
    ]
    return "\n\n".join(blocos)


def build_user_prompt(mensagem_cliente: str, results: Sequence[SearchResult]) -> str:
    # Trechos primeiro e a mensagem por último: o modelo lê o material antes da tarefa.
    # As tags separam o que é documento do que é texto do cliente.
    return (
        f"<trechos>\n{format_context(results)}\n</trechos>\n\n"
        f"<mensagem_cliente>\n{mensagem_cliente}\n</mensagem_cliente>"
    )


_CITACAO = re.compile(r"\[(\d+)\]")


def cited_numbers(text: str, total: int) -> set[int]:
    """Números de trecho que aparecem como [n] na resposta, ignorando os que não existem."""
    return {n for n in map(int, _CITACAO.findall(text)) if 1 <= n <= total}


@dataclass(frozen=True)
class SugestaoGerada:
    sugestao: SugestaoModelo
    trechos: list[SearchResult]
    citadas: set[int]  # números dos trechos que aparecem como [n] na sugestão
    uso: ChatResult


def sugerir(
    mensagem_cliente: str, chat: ChatProvider, retriever: Retriever, k: int = DEFAULT_K
) -> SugestaoGerada:
    """O fluxo inteiro do RAG: busca, monta o prompt, chama o modelo e acha as citações.

    Fica fora da rota para o script de avaliação rodar exatamente o mesmo caminho.
    """
    trechos = retriever.retrieve(mensagem_cliente, k)
    result = chat.complete_structured(
        system=SUGESTAO_SYSTEM,
        user=build_user_prompt(mensagem_cliente, trechos),
        output=SugestaoModelo,
    )
    sugestao = result.output
    citadas = cited_numbers(
        " ".join([sugestao.resposta_cliente, *sugestao.confirmar_antes]), len(trechos)
    )
    return SugestaoGerada(sugestao=sugestao, trechos=trechos, citadas=citadas, uso=result.usage)
