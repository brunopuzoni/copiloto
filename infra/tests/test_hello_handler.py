import logging
from typing import Any

import pytest

from lambdas.hello.handler import handler


def evento_s3(*keys: str) -> dict[str, Any]:
    """Só os campos do evento S3 que o handler usa."""
    return {
        "Records": [
            {"s3": {"bucket": {"name": "bucket-teste"}, "object": {"key": k}}} for k in keys
        ]
    }


def test_loga_bucket_e_chave_de_cada_objeto(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        handler(evento_s3("a.md", "docs/b.md"), None)

    assert caplog.messages == [
        "objeto criado: bucket=bucket-teste key=a.md",
        "objeto criado: bucket=bucket-teste key=docs/b.md",
    ]


def test_decodifica_a_chave(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        handler(evento_s3("pol%C3%ADtica+nova.md"), None)

    assert caplog.messages == ["objeto criado: bucket=bucket-teste key=política nova.md"]
