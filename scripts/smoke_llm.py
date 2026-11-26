"""Uma chamada real ao modelo, para conferir chave, modelo e custo. Custa frações de centavo.

Uso: uv run python scripts/smoke_llm.py
"""

import logging

from copiloto.config import get_settings
from copiloto.llm import build_chat

SYSTEM = (
    "Você é um copiloto que ajuda atendentes de um banco. Responda em português, em até 3 frases."
)
USER = (
    "Um cliente quer contestar uma compra no cartão que não reconhece. "
    "O que o atendente deve fazer?"
)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    chat = build_chat(get_settings())

    result = chat.complete(system=SYSTEM, user=USER)

    print("\n--- resposta ---")
    print(result.text)
    print("\n--- uso ---")
    print(f"entrada={result.input_tokens} saída={result.output_tokens} stop={result.stop_reason}")
    print(f"custo=US$ {result.cost_usd:.6f}")


if __name__ == "__main__":
    main()
