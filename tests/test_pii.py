import pytest

from copiloto.pii import cpf_valido, luhn_valido, mascarar

# Números de teste públicos: 4111 1111 1111 1111 é o cartão de teste Visa, e
# 529.982.247-25 é um CPF gerado (válido no dígito, de ninguém).


def test_luhn_and_cpf_check_digits() -> None:
    assert luhn_valido("4111111111111111")
    assert not luhn_valido("4111111111111112")
    assert cpf_valido("52998224725")
    assert not cpf_valido("52998224726")
    assert not cpf_valido("11111111111")


@pytest.mark.parametrize(
    ("entrada", "saida", "tipos"),
    [
        (
            "meu cartão é 4111 1111 1111 1111 e foi clonado",
            "meu cartão é [cartão final 1111] e foi clonado",
            ["cartao"],
        ),
        ("cartão 4111-1111-1111-1111", "cartão [cartão final 1111]", ["cartao"]),
        ("meu CPF é 529.982.247-25", "meu CPF é [CPF]", ["cpf"]),
        ("cpf 52998224725", "cpf [CPF]", ["cpf"]),
        ("o cvv é 123", "o cvv é [CVV]", ["cvv"]),
        ("Código de segurança: 4567", "Código de segurança: [CVV]", ["cvv"]),
        ("me liga no (11) 91234-5678", "me liga no [telefone]", ["telefone"]),
        ("whats +55 21 3456-7890", "whats [telefone]", ["telefone"]),
        ("manda pra fulano.tal@exemplo.com.br", "manda pra [e-mail]", ["email"]),
    ],
)
def test_masks_personal_data(entrada: str, saida: str, tipos: list[str]) -> None:
    m = mascarar(entrada)
    assert m.texto == saida
    assert m.tipos == tipos


@pytest.mark.parametrize(
    "texto",
    [
        # O que a extração e as tools precisam continua igual.
        "meu cartão final 4821 está bloqueado",
        "minha contestação é a CT-2026-0412",
        "compra de R$ 1.234,56 no dia 03/09/2026",
        "fizeram compras 3 dias antes, 72 horas",
        # Parece número de cartão ou CPF, mas o dígito verificador não bate.
        "pedido 4111 1111 1111 1112",
        "protocolo 52998224726",
        "a compra de 123 reais",  # 3 dígitos sem rótulo de CVV
    ],
)
def test_keeps_what_is_not_personal_data(texto: str) -> None:
    m = mascarar(texto)
    assert m.texto == texto
    assert m.tipos == []


def test_several_kinds_in_one_message() -> None:
    m = mascarar("CPF 529.982.247-25, cartão 4111111111111111, cvv 999, a@b.com")
    assert m.texto == "CPF [CPF], cartão [cartão final 1111], cvv [CVV], [e-mail]"
    assert m.tipos == ["cartao", "cpf", "cvv", "email"]
