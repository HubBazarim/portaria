"""Linhas que vieram antes e não estão no reenvio. Faltar não prova cancelamento: uma pessoa decide."""

from datetime import datetime

from portaria.cartorio.registro import Vigia, expressao_mes
from portaria.chaves.unificacao import publicar
from portaria.core.banco import Banco
from portaria.core.carga import coluna_fisica, rotulo_chave, tabela, visao
from portaria.core.contrato import Contrato
from portaria.core.devolutiva import MENOS_LINHAS, milhar, reais
from portaria.core.validacao import Resultado


class ErroAusencia(Exception):
    """Decisão que não dá para tomar. A mensagem diz por quê."""


def anotar(banco: Banco, contrato: Contrato, lote_id: int, resultado: Resultado) -> None:
    """Na mesma transação da carga. Só olha os meses que vieram no arquivo novo."""
    if not contrato.chave:
        return
    _marcar_que_voltaram(banco, contrato)
    if contrato.politica.chave_repetida == "avisar":
        _avisar_menos_linhas(banco, contrato, lote_id, resultado)
    if contrato.politica.linha_ausente == "ignorar":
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


def _iguais(contrato: Contrato, a: str, b: str) -> str:
    nomes = [coluna_fisica(contrato, c) for c in contrato.chave]
    return " AND ".join(f'{a}."{n}" = {b}."{n}"' for n in nomes)


def _marcar_que_voltaram(banco: Banco, contrato: Contrato) -> None:
    """Linha que faltou em um lote e veio em outro mais novo: já não há o que decidir sobre ela."""
    dados = tabela(contrato.contrato)
    banco.executar(
        f'UPDATE ausencia SET voltou_em = (SELECT MIN(nova._lote_id) FROM "{dados}" velha JOIN "{dados}" nova '
        f"ON {_iguais(contrato, 'velha', 'nova')} AND nova._lote_id > ausencia.lote_id "
        "WHERE velha._lote_id = ausencia.lote_origem AND velha._linha = ausencia.linha) "
        "WHERE voltou_em IS NULL AND lote_id IN (SELECT id FROM lote WHERE contrato = ?)",
        (contrato.contrato,),
    )


def _avisar_menos_linhas(banco: Banco, contrato: Contrato, lote_id: int, resultado: Resultado) -> None:
    """Com chave repetida, o envio novo troca todas as linhas da chave. Se vier uma a menos, ela sai do total."""
    dados = tabela(contrato.contrato)
    nomes = [f'"{coluna_fisica(contrato, c)}"' for c in contrato.chave]
    chave, daqui = ", ".join(nomes), ", ".join(f"d.{n}" for n in nomes)
    valor = (
        f'd."{coluna_fisica(contrato, contrato.conciliacao.valor)}"'
        if contrato.conciliacao
        else "CAST(NULL AS BIGINT)"
    )
    contar = f'SELECT {daqui}, d._lote_id, COUNT(*) AS n, SUM({valor}) AS soma FROM "{dados}" d'
    fora = (
        "NOT EXISTS (SELECT 1 FROM ausencia a WHERE a.lote_origem = d._lote_id AND a.linha = d._linha "
        "AND a.retirada = 1)"
    )
    linhas = banco.consultar(
        f"SELECT antes.*, novo.n AS veio, novo.soma AS soma_nova FROM ({contar} JOIN (SELECT {chave}, "
        f'MAX(_lote_id) AS ultimo FROM "{dados}" WHERE _lote_id < ? GROUP BY {chave}) u '
        f"ON {_iguais(contrato, 'u', 'd')} AND d._lote_id = u.ultimo WHERE {fora} GROUP BY {daqui}, d._lote_id) antes "
        f"JOIN ({contar} WHERE d._lote_id = ? GROUP BY {daqui}, d._lote_id) novo "
        f"ON {_iguais(contrato, 'novo', 'antes')} WHERE antes.n > novo.n ORDER BY {', '.join(f'antes.{n}' for n in nomes)}",
        (lote_id, lote_id),
    )
    avisos = []
    for x in linhas:
        partes = tuple(str(x[coluna_fisica(contrato, c)]) for c in contrato.chave)
        if x["veio"] + resultado.chaves_retidas[partes] >= x["n"]:  # a linha veio, só está em quarentena
            continue
        rotulo = rotulo_chave(contrato, partes)
        antes, agora = (
            f" ({reais(int(soma))})" if soma is not None else "" for soma in (x["soma"], x["soma_nova"])
        )
        mensagem = (
            f"{rotulo} tinha {milhar(x['n'])} linhas no lote {x['_lote_id']}{antes} e agora veio com "
            f"{milhar(x['veio'])}{agora}. No total vale só o que veio agora."
        )
        avisos.append((lote_id, " + ".join(contrato.chave), MENOS_LINHAS, rotulo, mensagem))
    banco.varios(
        "INSERT INTO aviso (lote_id, linha, coluna, regra, valor, mensagem) VALUES (?, NULL, ?, ?, ?, ?)",
        avisos,
    )


def decidir(
    banco: Banco, contrato: Contrato, lote_id: int, *, retirar: bool, periodo: str | None = None
) -> int:
    """Tira do total, ou devolve, o que faltou no lote. As linhas continuam guardadas. Devolve quantas mudaram."""
    filtro, valores = (" AND periodo = ?", (lote_id, periodo)) if periodo is not None else ("", (lote_id,))
    with banco.transacao(contrato.contrato):
        faltas = banco.consultar(f"SELECT voltou_em FROM ausencia WHERE lote_id = ?{filtro}", valores)
        onde = f" em {periodo}" if periodo else ""
        if not faltas:
            raise ErroAusencia(f"Nenhuma linha faltou no lote {lote_id}{onde}.")
        if all(x["voltou_em"] for x in faltas):
            raise ErroAusencia(
                f"O que faltou no lote {lote_id}{onde} já voltou em outro envio. Não há o que decidir."
            )
        vigia = Vigia(contrato)
        vigia.antes(banco)
        # A decisão é sobre a linha: vale para todo lote em que a mesma linha faltou, e conta uma vez só.
        mudar = (
            "retirada <> ? AND voltou_em IS NULL AND (lote_origem, linha) IN "
            f"(SELECT lote_origem, linha FROM ausencia WHERE lote_id = ?{filtro})"
        )
        mudou = banco.consultar(
            f"SELECT COUNT(*) AS n FROM (SELECT DISTINCT lote_origem, linha FROM ausencia WHERE {mudar}) x",
            (int(retirar), *valores),
        )[0]["n"]
        banco.executar(
            f"UPDATE ausencia SET retirada = ?, decidido_em = ? WHERE {mudar}",
            (int(retirar), datetime.now().astimezone().isoformat(timespec="seconds"), int(retirar), *valores),
        )
        vigia.conferir(banco, lote_id)
        publicar(banco, contrato)  # cliente retirado deixa de ser o principal do grupo dele
    return mudou
