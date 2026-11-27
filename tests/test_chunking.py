from pathlib import Path

import pytest

from copiloto.chunking import (
    Document,
    chunk_by_section,
    chunk_fixed,
    load_documents,
    parse_document,
    split_words,
)

DOCS_DIR = Path(__file__).resolve().parent.parent / "data" / "docs"

SAMPLE = """# Política de teste

- id: POL-TESTE-001
- versão: 1.0
- vigência: a partir de 2026-01-01

## Primeira seção

Texto da primeira seção.

## Segunda seção

Texto da segunda seção, um pouco maior.
"""


def test_parse_document_reads_metadata_and_body() -> None:
    doc = parse_document(SAMPLE, "teste.md")

    assert doc.doc_id == "POL-TESTE-001"
    assert doc.title == "Política de teste"
    assert doc.version == "1.0"
    assert doc.body.startswith("## Primeira seção")
    assert "vigência" not in doc.body


def test_parse_document_without_id_fails() -> None:
    with pytest.raises(ValueError, match="id"):
        parse_document("# Sem id\n\n## Seção\n\ntexto", "ruim.md")


def test_split_words_overlaps_windows() -> None:
    text = " ".join(str(n) for n in range(10))  # "0 1 2 ... 9"

    windows = split_words(text, size=4, overlap=1)

    assert windows == ["0 1 2 3", "3 4 5 6", "6 7 8 9"]


def test_split_words_short_text_is_one_window() -> None:
    assert split_words("poucas palavras aqui", size=10, overlap=2) == ["poucas palavras aqui"]


def test_chunk_by_section_keeps_headings() -> None:
    doc = parse_document(SAMPLE, "teste.md")

    chunks = chunk_by_section(doc)

    assert [c.section for c in chunks] == ["Primeira seção", "Segunda seção"]
    assert chunks[0].text == "Texto da primeira seção."
    assert chunks[0].embedding_text() == (
        "Política de teste > Primeira seção\nTexto da primeira seção."
    )


def test_chunk_by_section_splits_long_section() -> None:
    long_section = " ".join(["palavra"] * 250)
    doc = Document("x.md", "POL-X", "X", "1", f"## Longa\n\n{long_section}")

    chunks = chunk_by_section(doc, max_words=100)

    assert len(chunks) == 3
    assert all(c.section == "Longa" for c in chunks)
    assert all(len(c.text.split()) <= 100 for c in chunks)


def test_chunk_fixed_ignores_sections() -> None:
    doc = parse_document(SAMPLE, "teste.md")

    chunks = chunk_fixed(doc, size=5, overlap=1)

    assert all(c.section == "" for c in chunks)
    assert "##" not in " ".join(c.text for c in chunks)


def test_sample_policies_fit_the_model_window() -> None:
    docs = load_documents(DOCS_DIR)

    chunks = [c for doc in docs for c in chunk_by_section(doc)]

    assert len(docs) == 6
    assert len({d.doc_id for d in docs}) == 6
    assert all(len(c.text.split()) <= 100 for c in chunks)
