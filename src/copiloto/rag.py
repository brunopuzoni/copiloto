"""RAG: busca os trechos das políticas e monta o prompt que o modelo vai responder.

A rota depende só de `Retriever`. A implementação real embeda a pergunta e busca no
pgvector; nos testes entra a `FakeRetriever`, que devolve trechos fixos.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from copiloto.embeddings import EmbeddingProvider
from copiloto.store import SearchResult, connect, search

DEFAULT_K = 3


class Retriever(Protocol):
    def retrieve(self, query: str, k: int = DEFAULT_K) -> list[SearchResult]: ...


@dataclass
class PgRetriever:
    embedder: EmbeddingProvider
    database_url: str
    embed_model: str

    def retrieve(self, query: str, k: int = DEFAULT_K) -> list[SearchResult]:
        # Uma conexão por pergunta é simples e serve por enquanto; pool fica para depois.
        with connect(self.database_url) as conn:
            return search(conn, self.embedder.embed_query(query), self.embed_model, k)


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
