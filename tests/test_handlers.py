"""Handlers das Lambdas: sem AWS e sem modelo (S3, token, banco e embeddings falsos)."""

import io
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import unquote, urlparse

import pytest

from copiloto.embeddings import FakeEmbeddingProvider
from copiloto.handlers import eval_busca, ingest, migrate, rds

POLITICA = "# Política X\n- id: POL-X\n- versão: 1\n\n## Prazo\nSão 30 dias.\n\n## Custo\nGrátis.\n"


@pytest.fixture(autouse=True)
def db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for nome, valor in {"DB_HOST": "db.local", "DB_PORT": "5432", "DB_NAME": "copiloto"}.items():
        monkeypatch.setenv(nome, valor)


def test_build_url_escapa_a_senha_e_exige_ssl() -> None:
    url = urlparse(rds.build_url("u", "a/b&c=d@e"))
    assert url.hostname == "db.local"
    assert unquote(url.password or "") == "a/b&c=d@e"
    assert url.query == "sslmode=require"


def test_iam_url_usa_o_token_do_usuario_do_app(monkeypatch: pytest.MonkeyPatch) -> None:
    cliente = MagicMock()
    cliente.generate_db_auth_token.return_value = "token/assinado"
    monkeypatch.setattr("boto3.client", lambda _: cliente)

    assert "copiloto_app:token%2Fassinado@" in rds.iam_url()
    cliente.generate_db_auth_token.assert_called_once_with(
        DBHostname="db.local", Port=5432, DBUsername="copiloto_app"
    )


def test_ingest_grava_os_chunks_do_arquivo(monkeypatch: pytest.MonkeyPatch) -> None:
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": io.BytesIO(POLITICA.encode())}
    conn = MagicMock()
    gravados: list[Any] = []

    def fake_replace(_c: Any, doc_id: str, chunks: Any, vectors: Any, _m: str) -> int:
        gravados.append((doc_id, [c.section for c in chunks], len(vectors), chunks[0].source))
        return len(chunks)

    monkeypatch.setattr("boto3.client", lambda _: s3)
    monkeypatch.setattr(ingest, "iam_url", lambda: "url")
    monkeypatch.setattr(ingest, "connect", lambda _: nullcontext(conn))
    monkeypatch.setattr(ingest, "replace_document_chunks", fake_replace)
    monkeypatch.setattr(ingest, "get_fastembed_provider", lambda _: FakeEmbeddingProvider())
    evento = {"Records": [{"s3": {"bucket": {"name": "b"}, "object": {"key": "docs/pol+x.md"}}}]}

    ingest.handler(evento, None)

    s3.get_object.assert_called_once_with(Bucket="b", Key="docs/pol x.md")
    assert gravados == [("POL-X", ["Prazo", "Custo"], 2, "pol x.md")]


def test_migrate_cria_schema_e_da_login_iam(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_MASTER_USER", "postgres")
    monkeypatch.setenv("DB_MASTER_PASSWORD", "senha")
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = ("0.8.0",)
    dims: list[int] = []
    monkeypatch.setattr(migrate, "connect", lambda _: nullcontext(conn))
    monkeypatch.setattr(migrate, "ensure_schema", lambda _c, dim: dims.append(dim))
    monkeypatch.setattr(migrate, "get_fastembed_provider", lambda _: SimpleNamespace(dim=384))

    assert migrate.handler({}, None) == {"pgvector": "0.8.0", "usuario": "copiloto_app"}
    assert dims == [384]
    assert "GRANT rds_iam TO copiloto_app" in conn.execute.call_args_list[0].args[0]


def test_eval_busca_devolve_a_saida_do_script(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    script = tmp_path / "eval_busca.py"
    script.write_text("import os, sys\nprint(os.environ['DATABASE_URL'], sys.argv[1:])\n")
    monkeypatch.setattr(eval_busca, "SCRIPT", script)
    monkeypatch.setattr(eval_busca, "iam_url", lambda: "url-com-token")

    saida = eval_busca.handler({"args": ["--k", "3"]}, None)["saida"]

    assert saida == "url-com-token ['--k', '3']\n"
