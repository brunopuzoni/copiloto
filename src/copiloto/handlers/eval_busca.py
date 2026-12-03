"""Lambda que roda o scripts/eval_busca.py dentro da VPC, contra o RDS.

O Mac não alcança a subnet isolada, então o script vai até o banco.
"""

import contextlib
import io
import os
import runpy
import sys
from pathlib import Path
from typing import Any
from unittest import mock

from copiloto.config import get_settings
from copiloto.handlers.rds import iam_url

SCRIPT = Path(os.getenv("LAMBDA_TASK_ROOT", ".")) / "scripts" / "eval_busca.py"


def handler(event: dict[str, Any], context: object) -> dict[str, str]:
    # O script lê a URL do Settings, que lê DATABASE_URL. O token muda a cada chamada,
    # por isso o cache do Settings é limpo.
    saida = io.StringIO()
    with (
        mock.patch.dict(os.environ, {"DATABASE_URL": iam_url()}),
        mock.patch.object(sys, "argv", [str(SCRIPT), *event.get("args", [])]),
        contextlib.redirect_stdout(saida),
    ):
        get_settings.cache_clear()
        runpy.run_path(str(SCRIPT), run_name="__main__")
    return {"saida": saida.getvalue()}
