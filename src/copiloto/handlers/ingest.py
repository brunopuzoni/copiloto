"""Lambda de ingestão: cada política que chega no S3 vira chunks no RDS."""

import logging
import time
from typing import Any
from urllib.parse import unquote_plus

import boto3

from copiloto.chunking import chunk_by_section, parse_document
from copiloto.config import get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.handlers.rds import iam_url
from copiloto.store import connect, replace_document_chunks

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event: dict[str, Any], context: object) -> None:
    s3 = boto3.client("s3")
    embed_model = get_settings().embed_model
    for record in event["Records"]:
        inicio = time.perf_counter()
        bucket = record["s3"]["bucket"]["name"]
        # O S3 manda a chave codificada como URL ("minha+politica.md").
        key = unquote_plus(record["s3"]["object"]["key"])
        text = s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8")

        doc = parse_document(text, source=key.rsplit("/", 1)[-1])
        chunks = chunk_by_section(doc)
        provider = get_fastembed_provider(embed_model)  # fica em memória entre invocações
        vectors = provider.embed_documents([c.embedding_text() for c in chunks])

        # Idempotente: troca todos os chunks do documento numa transação. Se o S3
        # entregar o evento duas vezes, o resultado é o mesmo.
        with connect(iam_url()) as conn:
            total = replace_document_chunks(conn, doc.doc_id, chunks, vectors, embed_model)
            row = conn.execute("SELECT count(*) FROM chunks").fetchone()
        logger.info(
            "ingestão: doc=%s chunks=%d total_na_tabela=%d duracao=%.2fs",
            doc.doc_id,
            total,
            row[0] if row else 0,
            time.perf_counter() - inicio,
        )
