"""Junta o núcleo e os módulos para a linha de comando e a página web fazerem o mesmo."""

from dataclasses import dataclass
from pathlib import Path

from portaria.cartorio import ausencias
from portaria.cartorio.registro import Vigia
from portaria.core import devolutiva
from portaria.core.banco import Banco
from portaria.core.carga import Carga, carregar
from portaria.core.contrato import Contrato, ErroContrato, localizar
from portaria.core.contrato import carregar as abrir
from portaria.core.validacao import Resultado


@dataclass(frozen=True)
class Recebimento:
    carga: Carga
    devolutiva: devolutiva.Devolutiva

    @property
    def alertas(self) -> list[dict]:
        return self.devolutiva.alertas


class _Cartorio(Vigia):
    """O que acontece junto de toda carga: vigiar períodos fechados e anotar o que não veio."""

    def __init__(self, resultado: Resultado):
        super().__init__(resultado.contrato)
        self._resultado = resultado

    def depois(self, banco: Banco, lote_id: int) -> None:
        super().depois(banco, lote_id)
        ausencias.anotar(banco, self.contrato, lote_id, self._resultado)


def receber(banco: Banco, resultado: Resultado, *, de_novo: bool = False) -> Recebimento:
    carga = carregar(banco, resultado, _Cartorio(resultado), de_novo=de_novo)
    d = devolutiva.do_banco(banco, carga.lote_id)
    d.reenvio, d.superadas, d.versao_anterior = carga.ja_existia, carga.superadas, carga.versao_anterior
    return Recebimento(carga, d)


def contrato_do_lote(banco: Banco, lote_id: int, pasta: Path) -> Contrato:
    achado = banco.consultar("SELECT contrato FROM lote WHERE id = ?", (lote_id,))
    if not achado:
        raise ErroContrato(f"Lote {lote_id} não existe. Veja os números em: portaria historico.")
    return abrir(localizar(achado[0]["contrato"], pasta))
