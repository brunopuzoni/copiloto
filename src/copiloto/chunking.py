"""Chunking: quebra as políticas em trechos pequenos para virar embedding e entrar no prompt.

Duas estratégias, para comparar:
- por seção: respeita a estrutura do documento (cada "## " vira um trecho);
- por tamanho fixo: janelas de N palavras com sobreposição, sem olhar a estrutura.
"""

import re
from dataclasses import dataclass
from pathlib import Path

# O modelo de embedding atual foi treinado com até 128 tokens (~90 a 100 palavras em
# português). Texto além disso é cortado antes de virar vetor, então trechos maiores
# perdem o final sem aviso.
DEFAULT_MAX_WORDS = 100


@dataclass(frozen=True)
class Document:
    source: str  # nome do arquivo
    doc_id: str  # ex.: POL-CART-001
    title: str
    version: str
    body: str  # tudo depois do cabeçalho de metadados


@dataclass(frozen=True)
class Chunk:
    doc_id: str
    source: str
    title: str
    section: str
    index: int  # posição do trecho dentro do documento
    text: str

    def embedding_text(self) -> str:
        """Texto que vira vetor: o trecho com título e seção na frente.

        O cabeçalho dá contexto a trechos que sozinhos seriam ambíguos (por exemplo,
        "O prazo é de 30 dias" não diz de quê). Isso costuma melhorar bastante a busca.
        """
        header = f"{self.title} > {self.section}" if self.section else self.title
        return f"{header}\n{self.text}"


_META = re.compile(r"^- (\w+): (.+)$", re.MULTILINE)


def parse_document(text: str, source: str) -> Document:
    """Lê o formato de data/docs: '# título', linhas '- chave: valor', depois as seções."""
    title_match = re.search(r"^# (.+)$", text, re.MULTILINE)
    if title_match is None:
        raise ValueError(f"{source}: falta o título '# ...'")
    meta = dict(_META.findall(text))
    if "id" not in meta:
        raise ValueError(f"{source}: falta a linha '- id: ...'")
    first_section = text.find("\n## ")
    body = text[first_section:].strip() if first_section != -1 else ""
    return Document(
        source=source,
        doc_id=meta["id"],
        title=title_match.group(1).strip(),
        version=meta.get("versão", ""),
        body=body,
    )


def load_documents(directory: Path) -> list[Document]:
    return [
        parse_document(path.read_text(encoding="utf-8"), path.name)
        for path in sorted(directory.glob("pol-*.md"))
    ]


def split_words(text: str, size: int, overlap: int) -> list[str]:
    """Janelas de `size` palavras; cada uma repete as últimas `overlap` da anterior.

    A sobreposição evita que uma frase importante fique cortada ao meio entre dois
    trechos sem aparecer inteira em nenhum.
    """
    if not 0 <= overlap < size:
        raise ValueError("overlap precisa ser >= 0 e menor que size")
    words = text.split()
    if len(words) <= size:
        return [" ".join(words)] if words else []
    step = size - overlap
    windows = []
    for start in range(0, len(words), step):
        windows.append(" ".join(words[start : start + size]))
        if start + size >= len(words):
            break
    return windows


def chunk_by_section(doc: Document, max_words: int = DEFAULT_MAX_WORDS) -> list[Chunk]:
    """Um trecho por seção '## '. Seção grande demais é quebrada em janelas."""
    chunks: list[Chunk] = []
    for block in doc.body.split("## ")[1:]:
        heading, _, content = block.partition("\n")
        for piece in split_words(content, size=max_words, overlap=max_words // 5):
            chunks.append(
                Chunk(
                    doc_id=doc.doc_id,
                    source=doc.source,
                    title=doc.title,
                    section=heading.strip(),
                    index=len(chunks),
                    text=piece,
                )
            )
    return chunks


def chunk_fixed(doc: Document, size: int = 60, overlap: int = 15) -> list[Chunk]:
    """Janelas de tamanho fixo sobre o documento inteiro, ignorando as seções."""
    plain = re.sub(r"^#+ ", "", doc.body, flags=re.MULTILINE)
    return [
        Chunk(
            doc_id=doc.doc_id,
            source=doc.source,
            title=doc.title,
            section="",
            index=i,
            text=piece,
        )
        for i, piece in enumerate(split_words(plain, size=size, overlap=overlap))
    ]
