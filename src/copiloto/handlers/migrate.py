"""Lambda de migração: extensão vector, tabela chunks e o usuário com login IAM.

É a única que usa a senha mestre. Pode rodar quantas vezes quiser.
"""

import os
from typing import Any

from copiloto.config import get_settings
from copiloto.embeddings import get_fastembed_provider
from copiloto.handlers.rds import APP_USER, build_url
from copiloto.store import connect, ensure_schema

# rds_iam é uma role do próprio RDS: quem a recebe entra com token IAM, não com senha.
# O usuário do app só lê e escreve nos chunks. Quem cria e altera tabela é a migração.
_GRANTS = f"""
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_USER}') THEN
        CREATE ROLE {APP_USER} LOGIN;
    END IF;
END $$;
GRANT rds_iam TO {APP_USER};
GRANT SELECT, INSERT, DELETE ON chunks TO {APP_USER};
GRANT USAGE ON SEQUENCE chunks_id_seq TO {APP_USER};
"""


def handler(event: dict[str, Any], context: object) -> dict[str, str]:
    url = build_url(os.environ["DB_MASTER_USER"], os.environ["DB_MASTER_PASSWORD"])
    with connect(url) as conn:  # o connect já cria a extensão vector
        ensure_schema(conn, get_fastembed_provider(get_settings().embed_model).dim)
        conn.execute(_GRANTS)
        row = conn.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()
    assert row is not None
    return {"pgvector": row[0], "usuario": APP_USER}
