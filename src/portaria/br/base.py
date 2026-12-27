"""Tipos comuns dos conversores: valor convertido, aviso e erro, sempre com motivo."""

from dataclasses import dataclass
from typing import Any


class TextoNumerico(str):
    """Texto de uma célula que o Excel guardava como número (sem ambiguidade de vírgula)."""

    __slots__ = ()


class TextoData(str):
    """Texto ISO de uma célula que o Excel guardava como data."""

    __slots__ = ()


class TextoLogico(str):
    """VERDADEIRO ou FALSO, de uma célula que o Excel guardava como valor lógico."""

    __slots__ = ()


@dataclass(frozen=True)
class Aviso:
    regra: str
    mensagem: str


@dataclass(frozen=True)
class Convertido:
    valor: Any
    avisos: tuple[Aviso, ...] = ()


class ErroValor(ValueError):
    """Valor recusado. `mensagem` diz a quem enviou o que corrigir."""

    def __init__(self, regra: str, mensagem: str):
        super().__init__(mensagem)
        self.regra = regra
        self.mensagem = mensagem
