"""Cartório: o que cada lote trouxe, por período e grupo, e o que mudou em período fechado."""

import re
from datetime import datetime

from portaria.core.banco import Banco
from portaria.core.carga import coluna_fisica, conferir_contrato, tabela, visao
from portaria.core.contrato import Contrato

Numeros = dict[tuple[str, str], int]  # (grupo, métrica) -> valor


class ErroCartorio(Exception):
    """Fechamento que não faz sentido. A mensagem diz por quê."""


class Vigia:
    """Acompanha uma carga por dentro da transação: fotografa antes, registra e compara depois."""

    def __init__(self, contrato: Contrato):
        self.contrato = contrato
        self._antes: dict[str, Numeros] = {}

    def antes(self, banco: Banco) -> None:
        self._antes = {p: _estado(banco, self.contrato, p) for p in _fechados(banco, self.contrato)}

    def depois(self, banco: Banco, lote_id: int) -> None:
        _registrar(banco, self.contrato, lote_id)
        self.conferir(banco, lote_id)

    def conferir(self, banco: Banco, lote_id: int) -> None:
        """Grava o que este lote mudou nos períodos fechados. Mudança desfeita apaga o alerta.

        Uma decisão tardia soma só a sua diferença: o que outros lotes mudaram nesse meio-tempo não é deste.
        """
        for periodo, fechamento_id in _fechados(banco, self.contrato).items():
            antes, depois = self._antes[periodo], _estado(banco, self.contrato, periodo)
            fechado = _do_fechamento(banco, fechamento_id)
            for c in sorted(antes.keys() | depois.keys()):
                if antes.get(c, 0) == depois.get(c, 0):
                    continue
                onde = (lote_id, periodo, *c)
                filtro = "WHERE lote_id = ? AND periodo = ? AND grupo = ? AND metrica = ?"
                # Alerta de um fechamento que já foi refeito é página virada: a conta recomeça do fechamento novo.
                sem_numero = (
                    0 if _refeito(banco, fechamento_id) else fechamento_id
                )  # alerta gravado até a v1.7
                anterior = banco.consultar(
                    f"SELECT antes, depois FROM alerta {filtro} AND COALESCE(fechamento_id, ?) = ?",
                    (*onde, sem_numero, fechamento_id),
                )
                inicio, final = antes.get(c, 0), depois.get(c, 0)
                if anterior:
                    inicio, final = anterior[0]["antes"], anterior[0]["depois"] + final - inicio
                banco.executar(f"DELETE FROM alerta {filtro}", onde)
                if inicio != final:
                    banco.executar(
                        "INSERT INTO alerta (lote_id, periodo, grupo, metrica, fechado, antes, depois, fechamento_id) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (*onde, fechado.get(c, 0), inicio, final, fechamento_id),
                    )


def fechar(banco: Banco, contrato: Contrato, periodo: str, *, refazer: bool = False) -> Numeros:
    """Guarda a fotografia do período. Refazer troca a fotografia e mantém a antiga no histórico."""
    if not contrato.periodo:
        raise ErroCartorio(f"O contrato {contrato.contrato} não declara periodo, então não há o que fechar.")
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", periodo):
        raise ErroCartorio(f"Período '{periodo}' inválido. Use AAAA-MM, como 2027-01.")
    with banco.transacao(contrato.contrato):
        conferir_contrato(banco, contrato)
        existe = banco.colunas(visao(contrato.contrato))
        numeros = _estado(banco, contrato, periodo) if existe else {}
        if not numeros:
            raise ErroCartorio(f"Nenhuma linha de {contrato.contrato} em {periodo}. Confira o período.")
        if periodo in _fechados(banco, contrato) and not refazer:
            raise ErroCartorio(f"{periodo} já está fechado. Para trocar a fotografia, use --refazer.")
        banco.executar(
            "UPDATE fechamento SET ativo = 0 WHERE contrato = ? AND periodo = ?", (contrato.contrato, periodo)
        )
        fechamento_id = banco.executar(
            "INSERT INTO fechamento (contrato, periodo, fechado_em, ativo) VALUES (?, ?, ?, 1) RETURNING id",
            (contrato.contrato, periodo, datetime.now().astimezone().isoformat(timespec="seconds")),
        ).fetchone()["id"]
        banco.varios(
            "INSERT INTO fechamento_valor (fechamento_id, grupo, metrica, valor) VALUES (?, ?, ?, ?)",
            [(fechamento_id, *chave, valor) for chave, valor in numeros.items()],
        )
    return numeros


def _fechados(banco: Banco, contrato: Contrato) -> dict[str, int]:
    linhas = banco.consultar(
        "SELECT periodo, id FROM fechamento WHERE contrato = ? AND ativo = 1 ORDER BY periodo",
        (contrato.contrato,),
    )
    return {x["periodo"]: x["id"] for x in linhas}


def _refeito(banco: Banco, fechamento_id: int) -> bool:
    """O mês já teve outro fechamento antes deste."""
    return bool(
        banco.consultar(
            "SELECT 1 AS x FROM fechamento a JOIN fechamento b ON a.contrato = b.contrato AND a.periodo = b.periodo "
            "AND a.id < b.id WHERE b.id = ?",
            (fechamento_id,),
        )
    )


def _do_fechamento(banco: Banco, fechamento_id: int) -> Numeros:
    linhas = banco.consultar(
        "SELECT grupo, metrica, valor FROM fechamento_valor WHERE fechamento_id = ?", (fechamento_id,)
    )
    return {(x["grupo"], x["metrica"]): x["valor"] for x in linhas}


def _registrar(banco: Banco, contrato: Contrato, lote_id: int) -> None:
    for periodo, numeros in _somar(
        banco, contrato, tabela(contrato.contrato), "_lote_id = ?", (lote_id,)
    ).items():
        banco.varios(
            "INSERT INTO registro_lote (lote_id, periodo, grupo, metrica, valor) VALUES (?, ?, ?, ?, ?)",
            [(lote_id, periodo, *chave, valor) for chave, valor in numeros.items()],
        )


def _estado(banco: Banco, contrato: Contrato, periodo: str) -> Numeros:
    """Números de um período na visão atual, já com reenvios resolvidos."""
    origem = visao(contrato.contrato)
    return _somar(banco, contrato, origem, f"{expressao_mes(banco, contrato, origem)} = ?", (periodo,)).get(
        periodo, {}
    )


def expressao_mes(banco: Banco, contrato: Contrato, origem: str) -> str:
    if not contrato.periodo or contrato.periodo.coluna not in banco.colunas(origem):
        return "''"
    coluna = f'"{contrato.periodo.coluna}"'
    # Na visão do PostgreSQL a data já é DATE; nas tabelas e no SQLite é texto ISO.
    mes = (
        f"to_char({coluna}, 'YYYY-MM')"
        if banco.postgres and origem.startswith("atual_")
        else f"substr({coluna}, 1, 7)"
    )
    return f"COALESCE({mes}, '')"


def _somar(banco: Banco, contrato: Contrato, origem: str, filtro: str, valores: tuple) -> dict[str, Numeros]:
    conciliacao = contrato.conciliacao
    existentes = banco.colunas(origem)  # uma coluna nova no contrato só aparece aqui depois da primeira carga

    def coluna(nome: str, texto: str, ausente: str) -> str:
        fisica = coluna_fisica(contrato, nome)
        return texto.format(f'"{fisica}"') if fisica in existentes else ausente

    soma = coluna(conciliacao.valor, "SUM(COALESCE({}, 0))", "0") if conciliacao else "NULL"
    mes = expressao_mes(banco, contrato, origem)
    saida: dict[str, Numeros] = {}
    for grupo in [None, *(conciliacao.grupos if conciliacao else [])]:
        rotulo = coluna(grupo, "COALESCE(CAST({} AS TEXT), '(vazio)')", "'(vazio)'") if grupo else "''"
        for x in banco.consultar(
            f'SELECT {mes} AS periodo, {rotulo} AS grupo, COUNT(*) AS linhas, {soma} AS soma FROM "{origem}" '
            f"WHERE {filtro} GROUP BY 1, 2 ORDER BY 1, 2",
            valores,
        ):
            nome = f"{grupo}={x['grupo']}" if grupo else ""
            numeros = saida.setdefault(x["periodo"], {})
            numeros[nome, "linhas"] = x["linhas"]
            if x["soma"] is not None:
                numeros[nome, "soma_centavos"] = int(x["soma"])
    return saida
