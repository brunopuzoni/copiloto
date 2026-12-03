"""Lambda que loga o bucket e a chave de cada objeto criado no S3."""

import logging
from typing import Any
from urllib.parse import unquote_plus

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event: dict[str, Any], context: object) -> None:
    # Um evento pode trazer mais de um objeto, por isso o loop.
    for record in event["Records"]:
        bucket = record["s3"]["bucket"]["name"]
        # O S3 manda a chave codificada como URL ("minha+politica.md").
        key = unquote_plus(record["s3"]["object"]["key"])
        logger.info("objeto criado: bucket=%s key=%s", bucket, key)
