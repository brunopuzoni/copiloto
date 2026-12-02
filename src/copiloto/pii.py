"""Mascara dados pessoais antes de a mensagem ir ao modelo, aos logs ou às rodadas salvas.

Tudo em código, sem LLM: regex mais validação onde existe uma (Luhn no cartão, dígitos
verificadores no CPF sem pontuação), para não mascarar um protocolo ou um valor que só
parece um número de documento. O final de 4 dígitos do cartão fica visível: o atendente
e a tool `consultar_cartao` usam esse final, e sozinho ele não identifica ninguém.

O que não é mascarado: nome (sem lista de nomes, a regex erraria muito) e endereço.
"""

import re
from dataclasses import dataclass, field

# 13 a 19 dígitos, com espaço ou hífen entre os grupos (como as pessoas digitam).
_CARTAO = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
_CPF_FORMATADO = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
_CPF_SO_DIGITOS = re.compile(r"\b\d{11}\b")
# CVV só com rótulo: 3 dígitos soltos são comuns demais (valor, DDD, código de loja).
_CVV = re.compile(
    r"\b(cvv|cvc|c[óo]digo de seguran[çc]a)(\W{0,5}(?:é|e|:)?\W{0,3})(\d{3,4})\b",
    re.IGNORECASE,
)
# DDD obrigatório e com separadores: "11 91234-5678", "(21) 3456-7890", "+55 21 ...".
# Onze dígitos colados ficam de fora de propósito: são indistinguíveis de um protocolo.
_TELEFONE = re.compile(r"(?:\+55\s?)?(?:\(\d{2}\)\s?|\b\d{2}\s)9?\d{4}[-\s]\d{4}\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")


def luhn_valido(digitos: str) -> bool:
    """Dígito verificador de cartão: dobra um dígito sim, outro não, da direita."""
    total = 0
    for i, d in enumerate(reversed(digitos)):
        n = int(d)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def cpf_valido(digitos: str) -> bool:
    if len(digitos) != 11 or digitos == digitos[0] * 11:
        return False
    for tamanho in (9, 10):
        # Pesos 10..2 nos 9 primeiros dígitos, depois 11..2 nos 10 primeiros.
        pesos = range(tamanho + 1, 1, -1)
        soma = sum(int(d) * p for d, p in zip(digitos[:tamanho], pesos, strict=True))
        verificador = (soma * 10) % 11 % 10
        if verificador != int(digitos[tamanho]):
            return False
    return True


@dataclass(frozen=True)
class TextoMascarado:
    texto: str
    tipos: list[str] = field(default_factory=list)  # o que foi mascarado, sem os valores


def mascarar(texto: str) -> TextoMascarado:
    tipos: list[str] = []

    def cartao(m: re.Match[str]) -> str:
        digitos = re.sub(r"\D", "", m.group())
        if not luhn_valido(digitos):
            return m.group()
        tipos.append("cartao")
        return f"[cartão final {digitos[-4:]}]"

    def cpf_digitos(m: re.Match[str]) -> str:
        if not cpf_valido(m.group()):
            return m.group()
        tipos.append("cpf")
        return "[CPF]"

    def marcar(tipo: str, substituto: str) -> str:
        tipos.append(tipo)
        return substituto

    # A ordem importa: o cartão primeiro, para o telefone não pegar um pedaço dele.
    texto = _CARTAO.sub(cartao, texto)
    texto = _CPF_FORMATADO.sub(lambda m: marcar("cpf", "[CPF]"), texto)
    texto = _CPF_SO_DIGITOS.sub(cpf_digitos, texto)
    texto = _CVV.sub(lambda m: marcar("cvv", f"{m.group(1)}{m.group(2)}[CVV]"), texto)
    texto = _EMAIL.sub(lambda m: marcar("email", "[e-mail]"), texto)
    texto = _TELEFONE.sub(lambda m: marcar("telefone", "[telefone]"), texto)
    return TextoMascarado(texto, sorted(set(tipos)))
