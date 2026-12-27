"""CPF: 11 dígitos, sempre tratado como dado sensível."""

import re

from .base import Aviso, Convertido, ErroValor

_MASCARA = re.compile(r"([0-9]{3})\.([0-9]{3})\.([0-9]{3})-([0-9]{2})")


def digitos(base: str) -> str:
    saida = ""
    for inicio in (10, 11):
        soma = sum(int(c) * (inicio - i) for i, c in enumerate(base + saida))
        saida += str(soma * 10 % 11 % 10)
    return saida


def converter(texto: str) -> Convertido:
    avisos = ()
    valor = "".join(partes.groups()) if (partes := _MASCARA.fullmatch(texto)) else texto
    if re.fullmatch(r"[0-9]{1,10}", valor):
        valor = valor.zfill(11)
        avisos = (Aviso("cpf_zeros_completados", "CPF veio como número; zeros à esquerda completados."),)
    if not re.fullmatch(r"[0-9]{11}", valor):
        raise ErroValor(
            "cpf_formato", "O CPF precisa de 11 dígitos, com a máscara 000.000.000-00 ou sem ela."
        )
    if valor == valor[0] * 11 or digitos(valor[:9]) != valor[9:]:
        raise ErroValor(
            "cpf_invalido", "Os dígitos verificadores não conferem. Verifique se houve erro de digitação."
        )
    return Convertido(valor, avisos)
