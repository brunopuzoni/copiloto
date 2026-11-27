"""Brinca com embeddings de verdade, sem banco: similaridade entre frases e uma busca
nas seções das políticas de data/docs/. Roda local e não custa nada.

Uso: uv run python scripts/explore_embeddings.py ["sua pergunta"]
Na primeira vez baixa o modelo (~220 MB).
"""

import sys
import time
from pathlib import Path

import numpy as np

from copiloto.config import get_settings
from copiloto.embeddings import cosine_similarity, get_fastembed_provider

DOCS_DIR = Path(__file__).resolve().parent.parent / "data" / "docs"

FRASES = [
    "Não reconheço uma compra no meu cartão",
    "Tem uma cobrança na fatura que eu não fiz",
    "Quero aumentar o limite do cartão",
    "Perdi meu cartão ontem",
    "I don't recognize a charge on my card",
]


def secoes(path: Path) -> list[tuple[str, str]]:
    """Divide um markdown nas seções '## '. Um chunking bem ingênuo, só para explorar."""
    titulo_doc = path.stem
    resultado = []
    for bloco in path.read_text(encoding="utf-8").split("\n## ")[1:]:
        titulo, _, corpo = bloco.partition("\n")
        resultado.append((f"{titulo_doc} > {titulo}", corpo.strip()))
    return resultado


def main() -> None:
    settings = get_settings()
    inicio = time.perf_counter()
    provider = get_fastembed_provider(settings.embed_model)
    print(f"modelo: {settings.embed_model}")
    print(f"dimensão: {provider.dim} | carregado em {time.perf_counter() - inicio:.1f}s\n")

    vetores = provider.embed_documents(FRASES)
    print(f"um vetor (primeiros 8 de {provider.dim} números): {np.round(vetores[0][:8], 3)}\n")

    print("similaridade de cosseno entre as frases:")
    matriz = cosine_similarity(vetores, vetores)
    for i, frase in enumerate(FRASES):
        linha = " ".join(f"{valor:5.2f}" for valor in matriz[i])
        print(f"  {linha}   {frase}")

    pergunta = (
        sys.argv[1]
        if len(sys.argv) > 1
        else "o cliente pode contestar uma compra de 4 meses atrás?"
    )
    todas = [s for path in sorted(DOCS_DIR.glob("pol-*.md")) for s in secoes(path)]
    docs = provider.embed_documents([f"{titulo}\n{corpo}" for titulo, corpo in todas])
    scores = cosine_similarity(provider.embed_query(pergunta), docs)[0]

    print(f'\nbusca: "{pergunta}" em {len(todas)} seções')
    for indice in np.argsort(scores)[::-1][:3]:
        print(f"  {scores[indice]:.2f}  {todas[indice][0]}")


if __name__ == "__main__":
    main()
