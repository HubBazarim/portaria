"""Dinheiro em centavos inteiros. O formato vem do contrato; nada é adivinhado."""

import re
from decimal import Decimal

from .base import Aviso, Convertido, ErroValor, TextoNumerico

_BR = re.compile(r"(-?)(?:R\$ ?)?((?:[0-9]{1,3}(?:\.[0-9]{3})+|[0-9]+)(?:,[0-9]{1,2})?)")
_PONTO = re.compile(r"(-?)((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?)")
_EXEMPLO = {"br": "1.234,56", "ponto": "1234.56"}
_CENTAVO = Decimal("0.01")


def centavos(valor: Decimal) -> int:
    """Converte reais em centavos; recusa fração de centavo."""
    total = valor * 100
    if total != total.to_integral_value():
        raise ValueError(f"{valor} tem mais de duas casas decimais")
    return int(total)


def converter_dinheiro(texto: str, formato: str) -> Convertido:
    if isinstance(texto, TextoNumerico):
        return _do_excel(texto)
    if formato == "br" and (partes := _BR.fullmatch(texto)):
        numero = partes[2].replace(".", "").replace(",", ".")
    elif formato == "ponto" and (partes := _PONTO.fullmatch(texto)):
        numero = partes[2].replace(",", "")
    else:
        raise ErroValor("dinheiro_formato", f"O valor precisa estar no formato {_EXEMPLO[formato]}.")
    return Convertido(centavos(Decimal(partes[1] + numero)))


def _do_excel(texto: str) -> Convertido:
    exato = Decimal(texto)
    arredondado = exato.quantize(_CENTAVO)
    if exato == arredondado:
        return Convertido(centavos(arredondado))
    if abs(exato - arredondado) < Decimal("0.000001"):
        aviso = Aviso(
            "dinheiro_arredondado", "Sobra de cálculo do Excel na sexta casa decimal ou além foi removida."
        )
        return Convertido(centavos(arredondado), (aviso,))
    raise ErroValor(
        "dinheiro_formato", "O valor tem mais de duas casas decimais. Arredonde na origem e reenvie."
    )
