"""Embeddings: transformam texto em vetores para a busca por significado do RAG.

O resto do app depende só de `EmbeddingProvider`. Hoje a implementação real roda
local com fastembed (ADR 0003); depois pode entrar uma do Bedrock (Titan).
"""

import hashlib
import re
from collections.abc import Sequence
from functools import lru_cache
from typing import Protocol

import numpy as np
from fastembed import TextEmbedding
from numpy.typing import NDArray

# Um vetor por linha: shape (quantidade de textos, dimensão).
Vectors = NDArray[np.float32]


class EmbeddingProvider(Protocol):
    @property
    def dim(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> Vectors: ...

    def embed_query(self, text: str) -> Vectors: ...


def normalize(vectors: Vectors) -> Vectors:
    """Deixa cada vetor com tamanho 1. Aí o produto escalar vira a similaridade de cosseno."""
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return (vectors / np.maximum(norms, 1e-12)).astype(np.float32)


def cosine_similarity(a: Vectors, b: Vectors) -> NDArray[np.float32]:
    """Matriz de similaridade: linha i, coluna j = cosseno entre a[i] e b[j], de -1 a 1."""
    return normalize(a) @ normalize(b).T


class FastEmbedProvider:
    """Roda o modelo na CPU, local. Na primeira vez baixa o modelo (~220 MB) para o cache."""

    def __init__(self, model_name: str) -> None:
        self._model = TextEmbedding(model_name=model_name)
        self._dim = self._model.embedding_size

    @property
    def dim(self) -> int:
        return self._dim

    def embed_documents(self, texts: Sequence[str]) -> Vectors:
        # passage_embed/query_embed existem porque alguns modelos (ex.: e5) esperam
        # prefixos diferentes para documento e pergunta. Neste modelo dá no mesmo,
        # mas usar os dois deixa a troca de modelo segura.
        vectors = list(self._model.passage_embed(list(texts)))
        return normalize(np.asarray(vectors, dtype=np.float32))

    def embed_query(self, text: str) -> Vectors:
        vectors = list(self._model.query_embed(text))
        return normalize(np.asarray(vectors, dtype=np.float32))


class FakeEmbeddingProvider:
    """Para testes: sem modelo e sem download.

    Cada palavra cai numa posição do vetor (pelo hash dela). Textos com palavras em
    comum ficam parecidos, o que basta para testar a busca, mas não entende sinônimos.
    """

    def __init__(self, dim: int = 64) -> None:
        self._dim = dim

    @property
    def dim(self) -> int:
        return self._dim

    def _embed(self, text: str) -> NDArray[np.float32]:
        vector = np.zeros(self._dim, dtype=np.float32)
        for word in re.findall(r"\w+", text.lower()):
            bucket = int(hashlib.md5(word.encode()).hexdigest(), 16) % self._dim
            vector[bucket] += 1.0
        return vector

    def embed_documents(self, texts: Sequence[str]) -> Vectors:
        return normalize(np.array([self._embed(t) for t in texts], dtype=np.float32))

    def embed_query(self, text: str) -> Vectors:
        return self.embed_documents([text])


@lru_cache
def get_fastembed_provider(model_name: str) -> FastEmbedProvider:
    # Carregar o modelo leva alguns segundos: uma instância por processo basta.
    return FastEmbedProvider(model_name)
