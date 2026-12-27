"""Datas no formato declarado pelo contrato. Saída sempre em ISO (AAAA-MM-DD)."""

import re
from datetime import date

from .base import Aviso, Convertido, ErroValor, TextoData, TextoNumerico

FORMATOS = {
    "DD/MM/AAAA": re.compile(r"(?P<d>[0-9]{2})/(?P<m>[0-9]{2})/(?P<a>[0-9]{4})"),
    "DD-MM-AAAA": re.compile(r"(?P<d>[0-9]{2})-(?P<m>[0-9]{2})-(?P<a>[0-9]{4})"),
    "DD.MM.AAAA": re.compile(r"(?P<d>[0-9]{2})\.(?P<m>[0-9]{2})\.(?P<a>[0-9]{4})"),
    "AAAA-MM-DD": re.compile(r"(?P<a>[0-9]{4})-(?P<m>[0-9]{2})-(?P<d>[0-9]{2})"),
    "MM/DD/AAAA": re.compile(r"(?P<m>[0-9]{2})/(?P<d>[0-9]{2})/(?P<a>[0-9]{4})"),
}
_ANOS = range(1900, 2101)


def converter(texto: str, formato: str) -> Convertido:
    avisos = ()
    if isinstance(texto, TextoData):
        dia, _, hora = texto.partition("T")
        if hora and hora != "00:00:00":
            avisos = (Aviso("hora_descartada", "A célula tinha data e hora; só a data foi usada."),)
        partes = FORMATOS["AAAA-MM-DD"].fullmatch(dia)
    else:
        partes = FORMATOS[formato].fullmatch(texto)
    if partes:
        ano, mes, dia = int(partes["a"]), int(partes["m"]), int(partes["d"])
        try:
            if ano in _ANOS:
                return Convertido(date(ano, mes, dia).isoformat(), avisos)
        except ValueError:
            pass
    if isinstance(texto, TextoNumerico):
        raise ErroValor(
            "data_invalida", "A data virou número no Excel. Formate a coluna como Data e confira o valor."
        )
    raise ErroValor("data_invalida", f"A data precisa existir no calendário e estar no formato {formato}.")
