"""Junta o núcleo e os módulos para a linha de comando e a página web fazerem o mesmo."""

from dataclasses import dataclass

from portaria.cartorio.registro import Vigia
from portaria.core import devolutiva
from portaria.core.banco import Banco
from portaria.core.carga import Carga, carregar
from portaria.core.validacao import Resultado


@dataclass(frozen=True)
class Recebimento:
    carga: Carga
    devolutiva: devolutiva.Devolutiva

    @property
    def alertas(self) -> list[dict]:
        return self.devolutiva.alertas


def receber(banco: Banco, resultado: Resultado) -> Recebimento:
    carga = carregar(banco, resultado, Vigia(resultado.contrato))
    d = devolutiva.do_banco(banco, carga.lote_id)
    d.reenvio = carga.ja_existia
    return Recebimento(carga, d)
