import pytest

from copiloto.config import Settings


@pytest.mark.parametrize(("valor", "esperado"), [("null", None), ("0.7", 0.7)])
def test_out_of_scope_threshold_from_env(
    monkeypatch: pytest.MonkeyPatch, valor: str, esperado: float | None
) -> None:
    monkeypatch.setenv("RAG_LIMIAR_FORA_DO_ESCOPO", valor)
    assert Settings(_env_file=None).rag_limiar_fora_do_escopo == esperado
