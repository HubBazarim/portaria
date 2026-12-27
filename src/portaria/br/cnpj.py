"""CNPJ numérico e alfanumérico (válido desde julho de 2026)."""

import re

from .base import Aviso, Convertido, ErroValor

_PESOS_1 = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
_PESOS_2 = (6, *_PESOS_1)
_SIMPLES = re.compile(r"[0-9A-Z]{12}[0-9]{2}")
_MASCARA = re.compile(r"([0-9A-Z]{2})\.([0-9A-Z]{3})\.([0-9A-Z]{3})/([0-9A-Z]{4})-([0-9]{2})")
_INTEIRO = re.compile(r"[0-9]{1,14}")
_CIENTIFICA = re.compile(r"[0-9]+[.,][0-9]+[Ee]\+?[0-9]+|[0-9]+[Ee]\+[0-9]+")


def digitos(base: str) -> str:
    """Dígitos verificadores das 12 primeiras posições."""
    saida = ""
    for pesos in (_PESOS_1, _PESOS_2):
        resto = sum((ord(c) - 48) * p for c, p in zip(base + saida, pesos, strict=True)) % 11
        saida += "0" if resto < 2 else str(11 - resto)
    return saida


def formatar(cnpj: str) -> str:
    return f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}"


def converter(texto: str) -> Convertido:
    if _CIENTIFICA.fullmatch(texto):
        raise ErroValor(
            "cnpj_notacao_cientifica",
            "O Excel transformou o CNPJ em número e perdeu dígitos. Formate a coluna como Texto e digite de novo.",
        )
    avisos = []
    valor = texto.upper() if texto.isascii() else texto
    if valor != texto:
        avisos.append(Aviso("cnpj_minusculas", "Letras do CNPJ passadas para maiúsculas."))
    if partes := _MASCARA.fullmatch(valor):
        valor = "".join(partes.groups())
    elif _INTEIRO.fullmatch(valor) and len(valor) < 14:
        valor = valor.zfill(14)
        avisos.append(Aviso("cnpj_zeros_completados", "CNPJ veio como número; zeros à esquerda completados."))
    if not _SIMPLES.fullmatch(valor):
        raise ErroValor(
            "cnpj_formato",
            "O CNPJ precisa de 14 posições (letras só nas 12 primeiras), com a máscara 00.000.000/0000-00 ou sem ela.",
        )
    if valor == "0" * 14 or digitos(valor[:12]) != valor[12:]:
        raise ErroValor(
            "cnpj_invalido", "Os dígitos verificadores não conferem. Verifique se houve erro de digitação."
        )
    return Convertido(valor, tuple(avisos))
