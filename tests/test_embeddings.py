import numpy as np
import pytest

from copiloto.embeddings import FakeEmbeddingProvider, cosine_similarity, normalize


def test_normalize_gives_unit_length() -> None:
    vectors = np.array([[3.0, 4.0], [0.0, 2.0]], dtype=np.float32)

    lengths = np.linalg.norm(normalize(vectors), axis=1)

    assert lengths == pytest.approx([1.0, 1.0])


def test_cosine_similarity_basics() -> None:
    a = np.array([[1.0, 0.0]], dtype=np.float32)
    same_direction = np.array([[5.0, 0.0]], dtype=np.float32)
    orthogonal = np.array([[0.0, 1.0]], dtype=np.float32)
    opposite = np.array([[-1.0, 0.0]], dtype=np.float32)

    # O cosseno olha só a direção, não o tamanho do vetor.
    assert cosine_similarity(a, same_direction)[0, 0] == pytest.approx(1.0)
    assert cosine_similarity(a, orthogonal)[0, 0] == pytest.approx(0.0)
    assert cosine_similarity(a, opposite)[0, 0] == pytest.approx(-1.0)


def test_fake_provider_shapes() -> None:
    provider = FakeEmbeddingProvider(dim=32)

    docs = provider.embed_documents(["um texto", "outro texto", "mais um"])
    query = provider.embed_query("um texto")

    assert docs.shape == (3, 32)
    assert query.shape == (1, 32)


def test_fake_provider_ranks_overlapping_text_first() -> None:
    provider = FakeEmbeddingProvider()
    docs = provider.embed_documents(
        ["prazo para contestar compra no cartão", "tarifa de anuidade do cartão gold"]
    )

    query = provider.embed_query("qual o prazo para contestar uma compra")

    scores = cosine_similarity(query, docs)[0]
    assert scores.argmax() == 0
