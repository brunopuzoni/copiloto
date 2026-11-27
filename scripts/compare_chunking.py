"""Compara chunking por seção e por tamanho fixo com um mini conjunto de perguntas.

Cada pergunta diz qual política deveria ser encontrada. Para cada estratégia, mede:
- hit@1: a política certa veio em 1º lugar;
- hit@3: a política certa apareceu entre os 3 primeiros trechos.

Uso: uv run python scripts/compare_chunking.py [--verbose] [--fake]

--fake troca o modelo pelo FakeEmbeddingProvider (só palavras em comum), para ver
o quanto o modelo de verdade acrescenta.
"""

import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np

from copiloto.chunking import Chunk, Document, chunk_by_section, chunk_fixed, load_documents
from copiloto.config import get_settings
from copiloto.embeddings import (
    EmbeddingProvider,
    FakeEmbeddingProvider,
    cosine_similarity,
    get_fastembed_provider,
)

DOCS_DIR = Path(__file__).resolve().parent.parent / "data" / "docs"

# Perguntas escritas com palavras diferentes das usadas nas políticas, de propósito.
PERGUNTAS: list[tuple[str, str]] = [
    ("faz 4 meses que apareceu uma compra estranha, ainda dá pra reclamar?", "POL-CART-001"),
    ("em quanto tempo o valor contestado volta pra fatura?", "POL-CART-001"),
    ("me roubaram a carteira com o cartão dentro", "POL-CART-002"),
    ("troquei de cartão e a assinatura do streaming parou de ser paga", "POL-CART-002"),
    ("o celular que o cliente comprou nunca chegou", "POL-CART-003"),
    ("a academia fechou e continua cobrando, a loja não responde", "POL-CART-003"),
    ("quanto tempo demora pra devolverem o dinheiro de uma compra cancelada?", "POL-CART-004"),
    ("a mesma compra veio duas vezes na fatura", "POL-CART-004"),
    ("fui recusado no aumento de limite, quando posso pedir de novo?", "POL-CART-005"),
    ("a compra no site foi negada, mas eu tenho limite sobrando", "POL-CART-005"),
    ("tem como não pagar a anuidade do cartão gold?", "POL-CART-006"),
    ("quanto custa sacar dinheiro no exterior com o crédito?", "POL-CART-006"),
]

Strategy = Callable[[Document], list[Chunk]]


def avaliar(nome: str, chunker: Strategy, provider: EmbeddingProvider, verbose: bool) -> None:
    docs = load_documents(DOCS_DIR)
    chunks = [chunk for doc in docs for chunk in chunker(doc)]
    vetores = provider.embed_documents([c.embedding_text() for c in chunks])
    tamanhos = [len(c.text.split()) for c in chunks]

    hit1 = hit3 = 0
    erros: list[str] = []
    for pergunta, esperado in PERGUNTAS:
        scores = cosine_similarity(provider.embed_query(pergunta), vetores)[0]
        top = [chunks[i] for i in np.argsort(scores)[::-1][:3]]
        hit1 += top[0].doc_id == esperado
        hit3 += any(c.doc_id == esperado for c in top)
        if top[0].doc_id != esperado:
            erros.append(f'    "{pergunta}"\n      esperado {esperado}, veio {top[0].doc_id}')

    total = len(PERGUNTAS)
    print(f"\n{nome}")
    print(f"  trechos: {len(chunks)} | palavras por trecho: {min(tamanhos)} a {max(tamanhos)}")
    print(f"  hit@1: {hit1}/{total}   hit@3: {hit3}/{total}")
    if verbose and erros:
        print("  errou no 1º lugar:")
        print("\n".join(erros))


def main() -> None:
    verbose = "--verbose" in sys.argv
    provider: EmbeddingProvider
    if "--fake" in sys.argv:
        print("modelo: fake (só palavras em comum)")
        provider = FakeEmbeddingProvider(dim=256)
    else:
        model = get_settings().embed_model
        print(f"modelo: {model}")
        provider = get_fastembed_provider(model)
    avaliar("por seção (com título e seção no texto)", chunk_by_section, provider, verbose)
    avaliar("tamanho fixo (60 palavras, sobreposição de 15)", chunk_fixed, provider, verbose)


if __name__ == "__main__":
    main()
