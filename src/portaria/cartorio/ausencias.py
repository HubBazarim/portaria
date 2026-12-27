"""Linhas que vieram antes e não estão no reenvio. Faltar não prova cancelamento: uma pessoa decide."""

from datetime import datetime

from portaria.cartorio.registro import Vigia, expressao_mes
from portaria.core.banco import Banco
from portaria.core.carga import coluna_fisica, rotulo_chave, tabela, visao
from portaria.core.contrato import Contrato
from portaria.core.validacao import Resultado


class ErroAusencia(Exception):
    """Decisão que não dá para tomar. A mensagem diz por quê."""


def anotar(banco: Banco, contrato: Contrato, lote_id: int, resultado: Resultado) -> None:
    """Na mesma transação da carga. Só olha os meses que vieram no arquivo novo."""
    if not contrato.chave or contrato.politica.linha_ausente == "ignorar":
        return
    atual, dados = visao(contrato.contrato), tabela(contrato.contrato)
    chave = ", ".join(f'"{coluna_fisica(contrato, c)}" AS k{i}' for i, c in enumerate(contrato.chave))
    valor = f'"{coluna_fisica(contrato, contrato.conciliacao.valor)}"' if contrato.conciliacao else "NULL"
    # Se a chave estivesse no arquivo novo, a visão já mostraria a linha dele. O que sobrou de lotes
    # anteriores nesses meses é o que não veio.
    linhas = banco.consultar(
        f"SELECT _lote_id, _linha, {expressao_mes(banco, contrato, atual)} AS periodo, {valor} AS valor, {chave} "
        f'FROM "{atual}" WHERE _lote_id <> ? AND {expressao_mes(banco, contrato, atual)} IN '
        f'(SELECT DISTINCT {expressao_mes(banco, contrato, dados)} FROM "{dados}" WHERE _lote_id = ?)',
        (lote_id, lote_id),
    )
    faltam = []
    for x in linhas:
        partes = tuple(str(x[f"k{i}"]) for i in range(len(contrato.chave)))
        if partes not in resultado.chaves_retidas:  # a linha veio, só está em quarentena
            rotulo = rotulo_chave(contrato, partes)
            faltam.append((lote_id, x["_lote_id"], x["_linha"], x["periodo"], rotulo, x["valor"]))
    banco.varios(
        "INSERT INTO ausencia (lote_id, lote_origem, linha, periodo, chave, valor, retirada) "
        "VALUES (?, ?, ?, ?, ?, ?, 0)",
        faltam,
    )


def decidir(
    banco: Banco, contrato: Contrato, lote_id: int, *, retirar: bool, periodo: str | None = None
) -> int:
    """Tira do total, ou devolve, o que faltou no lote. As linhas continuam guardadas. Devolve quantas mudaram."""
    filtro, valores = (" AND periodo = ?", (lote_id, periodo)) if periodo is not None else ("", (lote_id,))
    with banco.transacao(contrato.contrato):
        if not banco.consultar(f"SELECT 1 AS x FROM ausencia WHERE lote_id = ?{filtro} LIMIT 1", valores):
            onde = f" em {periodo}" if periodo else ""
            raise ErroAusencia(f"Nenhuma linha faltou no lote {lote_id}{onde}.")
        vigia = Vigia(contrato)
        vigia.antes(banco)
        # A decisão é sobre a linha: vale para todo lote em que a mesma linha faltou.
        mudou = banco.executar(
            "UPDATE ausencia SET retirada = ?, decidido_em = ? WHERE retirada <> ? AND (lote_origem, linha) IN "
            f"(SELECT lote_origem, linha FROM ausencia WHERE lote_id = ?{filtro})",
            (int(retirar), datetime.now().astimezone().isoformat(timespec="seconds"), int(retirar), *valores),
        ).rowcount
        vigia.conferir(banco, lote_id)
    return mudou
