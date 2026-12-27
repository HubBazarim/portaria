"""Junta o núcleo e os módulos para a linha de comando e a página web fazerem o mesmo."""

from dataclasses import dataclass
from pathlib import Path

from portaria.cartorio import ausencias
from portaria.cartorio.registro import Vigia
from portaria.core import devolutiva
from portaria.core.banco import Banco
from portaria.core.carga import Carga, carregar, historico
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


def recebidos(banco: Banco, limite: int = 20) -> list[dict]:
    """Os últimos lotes, cada um com os pontos a confirmar que a situação sozinha esconderia."""
    lotes = historico(banco, limite=limite)
    if not lotes:
        return []
    desde = (lotes[-1]["id"],)
    fechados: dict[int, list[str]] = {}
    for x in banco.consultar(
        "SELECT DISTINCT lote_id, periodo FROM alerta WHERE lote_id >= ? ORDER BY lote_id, periodo", desde
    ):
        fechados.setdefault(x["lote_id"], []).append(devolutiva.mes_por_extenso(x["periodo"]))
    faltas = {
        x["lote_id"]: (x["todas"], x["retiradas"])
        for x in banco.consultar(
            "SELECT lote_id, COUNT(*) AS todas, SUM(CASE WHEN retirada THEN 1 ELSE 0 END) AS retiradas "
            "FROM ausencia WHERE lote_id >= ? GROUP BY lote_id",
            desde,
        )
    }
    for lote in lotes:
        lote["pontos"] = pontos = []
        if meses := fechados.get(lote["id"]):
            pontos.append(f"Mudou mês fechado: {', '.join(meses)}")
        todas, retiradas = faltas.get(lote["id"], (0, 0))
        if n := todas - retiradas:
            pontos.append("1 linha faltou" if n == 1 else f"{devolutiva.milhar(n)} linhas faltaram")
    return lotes


def _compara(contrato: str, pasta: Path) -> bool:
    try:
        return abrir(localizar(contrato, pasta)).conciliacao is not None
    except ErroContrato:
        return False


def comparaveis(banco: Banco, pasta: Path, limite: int = 200) -> dict[str, list[dict]]:
    """Lotes que a comparação aceita, por contrato. Contrato com um lote só não tem o que comparar."""
    grupos: dict[str, list[dict]] = {}
    for lote in historico(banco, limite=limite):
        if lote["status"] != "REJEITADO":
            grupos.setdefault(lote["contrato"], []).append(lote)
    return {nome: lotes for nome, lotes in grupos.items() if len(lotes) > 1 and _compara(nome, pasta)}


def anterior(banco: Banco, d: devolutiva.Devolutiva, pasta: Path) -> dict | None:
    """O envio do mesmo contrato logo antes deste, se der para comparar os dois."""
    if d.lote_id is None or d.status == "REJEITADO":
        return None
    achado = banco.consultar(
        "SELECT id, arquivo FROM lote WHERE contrato = ? AND id < ? AND status <> 'REJEITADO' "
        "ORDER BY id DESC LIMIT 1",
        (d.contrato, d.lote_id),
    )
    return achado[0] if achado and _compara(d.contrato, pasta) else None
