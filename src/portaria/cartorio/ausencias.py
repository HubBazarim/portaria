"""Linhas que vieram antes e não estão no reenvio. Faltar não prova cancelamento: uma pessoa decide."""

from collections.abc import Collection
from datetime import datetime

from portaria.cartorio.registro import Vigia, expressao_mes
from portaria.chaves.unificacao import publicar
from portaria.core.banco import Banco
from portaria.core.carga import (
    LINHAS_DE_VOLTA,
    coluna_fisica,
    conferir_contrato,
    mes_na_tabela,
    por_mes,
    rotulo_chave,
    tabela,
    visao,
)
from portaria.core.contrato import Contrato
from portaria.core.devolutiva import MENOS_LINHAS, OUTRA_PARCELA, mes_por_extenso, milhar, quantas, reais
from portaria.core.validacao import Resultado


class ErroAusencia(Exception):
    """Decisão que não dá para tomar. A mensagem diz por quê."""


def anotar(banco: Banco, contrato: Contrato, lote_id: int, resultado: Resultado) -> None:
    """Na mesma transação da carga. Só olha os meses que vieram no arquivo novo."""
    if not contrato.chave:
        return
    _marcar_que_voltaram(banco, contrato)
    if contrato.politica.chave_repetida == "avisar" or _ja_teve_repetida(banco, contrato):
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
    # Quem já respondeu "não foi cancelada" não é perguntado de novo a cada envio.
    mantidas = {
        (x["lote_origem"], x["linha"]): x["decidido_em"]
        for x in banco.consultar(
            "SELECT a.lote_origem, a.linha, MAX(a.decidido_em) AS decidido_em FROM ausencia a "
            "JOIN lote l ON l.id = a.lote_id WHERE l.contrato = ? AND a.retirada = 0 AND a.decidido_em IS NOT NULL "
            "GROUP BY a.lote_origem, a.linha",
            (contrato.contrato,),
        )
    }
    mudaram = (
        _mudaram_de_mes(banco, contrato, lote_id, valor, len(contrato.chave)) if por_mes(contrato) else {}
    )
    ja = {(x["_lote_id"], x["_linha"]) for x in linhas}
    com_erro: dict[tuple, set[str]] = {}
    if por_mes(contrato):
        for partes, mes in resultado.meses_retidos:
            if mes:
                com_erro.setdefault(partes, set()).add(mes)
    novos = _meses_novos(banco, contrato, lote_id) if por_mes(contrato) and (linhas or mudaram) else {}
    vieram = {mes for meses in com_erro.values() for mes in meses} | _meses(banco, contrato, lote_id)
    faltam, parcelas = [], {}
    for x in [*linhas, *(x for origem, x in mudaram.items() if origem not in ja)]:
        partes, mes = tuple(str(x[f"k{i}"]) for i in range(len(contrato.chave))), x["periodo"]
        if _retidas(contrato, resultado, partes, mes):  # se veio com erro, só está em quarentena
            continue
        origem, rotulo = (x["_lote_id"], x["_linha"]), rotulo_chave(contrato, partes)
        agora = mudaram[origem]["agora"] if origem in mudaram else min(novos.get(partes, ()), default=None)
        # O arquivo começa depois do mês antigo: é a parcela seguinte. Perguntar uma por uma faria alguém tirar tudo.
        if origem not in mantidas and agora in novos.get(partes, ()) and mes < min(vieram):
            parcelas.setdefault((mes, agora), []).append(rotulo)
            continue
        erro = None if agora else min(com_erro.get(partes, set()) - {mes}, default=None)
        faltam.append((lote_id, *origem, mes, rotulo, x["valor"], mantidas.get(origem), agora, erro))
    banco.varios(
        "INSERT INTO ausencia (lote_id, lote_origem, linha, periodo, chave, valor, decidido_em, veio_em, erro_em, "
        "retirada) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
        faltam,
    )
    banco.varios(
        "INSERT INTO aviso (lote_id, linha, coluna, regra, valor, mensagem) VALUES (?, NULL, '', ?, '', ?)",
        [
            (lote_id, OUTRA_PARCELA, _outra_parcela(*meses, quais))
            for meses, quais in sorted(parcelas.items())
        ],
    )


def _outra_parcela(antes: str, agora: str, chaves: list[str]) -> str:
    quais = ", ".join(chaves[:5]) + (f" e mais {milhar(len(chaves) - 5)}" if len(chaves) > 5 else "")
    antes, agora = mes_por_extenso(antes), mes_por_extenso(agora)
    return (
        f"{quantas(len(chaves), 'linha', 'linhas')} de {antes} {'tem' if len(chaves) == 1 else 'têm'} agora outra em "
        f"{agora}: {quais}. Os dois meses contam, o que é normal em parcelas. Se a data foi só corrigida, peça um "
        f"arquivo que traga também {antes}: a linha antiga aparece para você decidir."
    )


def _meses(banco: Banco, contrato: Contrato, lote_id: int) -> set[str]:
    linhas = banco.consultar(
        "SELECT periodo FROM registro_lote WHERE lote_id = ? AND grupo = '' AND metrica = 'linhas'",
        (lote_id,),
    )
    return {x["periodo"] for x in linhas}


def _meses_novos(banco: Banco, contrato: Contrato, lote_id: int) -> dict[tuple, set[str]]:
    """Por chave, os meses em que ela aparece neste lote e nunca tinha aparecido."""
    dados = tabela(contrato.contrato)
    colunas = [f'"{coluna_fisica(contrato, c)}"' for c in contrato.chave]
    chave = ", ".join(f"n.{c} AS k{i}" for i, c in enumerate(colunas))
    saida: dict[tuple, set[str]] = {}
    for x in banco.consultar(
        f'SELECT DISTINCT {chave}, {mes_na_tabela(contrato, "n")} AS mes FROM "{dados}" n WHERE n._lote_id = ? '
        f'AND NOT EXISTS (SELECT 1 FROM "{dados}" o WHERE o._lote_id < ? AND {_iguais(contrato, "o", "n")})',
        (lote_id, lote_id),
    ):
        saida.setdefault(tuple(str(x[f"k{i}"]) for i in range(len(colunas))), set()).add(x["mes"])
    return saida


def _retidas(contrato: Contrato, resultado: Resultado, partes: tuple, mes: str) -> int:
    """Quantas linhas em quarentena podem ser esta. Nas parcelas, só as do mesmo mês ou com a data ilegível."""
    if not por_mes(contrato):
        return resultado.chaves_retidas[partes]
    return resultado.meses_retidos[partes, mes] + resultado.meses_retidos[partes, None]


def _mudaram_de_mes(banco: Banco, contrato: Contrato, lote_id: int, valor: str, n: int) -> dict[tuple, dict]:
    """Parcela que estava em um mês e agora veio em outro: data corrigida ou segunda parcela? Só uma pessoa sabe.

    Parcela comum não cai aqui: só conta se o envio antigo já trazia o mês novo e, nele, não tinha esta chave.
    """
    dados = tabela(contrato.contrato)
    colunas = [f'"{coluna_fisica(contrato, c)}"' for c in contrato.chave]
    chave = ", ".join(f"v.{c} AS k{i}" for i, c in enumerate(colunas))
    antes, depois = mes_na_tabela(contrato, "v"), mes_na_tabela(contrato, "n")

    def mesma(a: str, b: str) -> str:
        return " AND ".join(f"{a}.{c} = {b}.{c}" for c in colunas)

    # Ao abrir um banco até a v1.7, a correção pode ter sido em qualquer envio: lá ela tirava a linha antiga do total.
    voltaram = banco.consultar(
        "SELECT 1 AS x FROM aviso WHERE lote_id = ? AND regra = ? LIMIT 1", (lote_id, LINHAS_DE_VOLTA)
    )
    quais = "n._lote_id > v._lote_id AND n._lote_id <= ?" if voltaram else "n._lote_id = ?"
    linhas = banco.consultar(
        f"SELECT DISTINCT v._lote_id, v._linha, {antes} AS periodo, "
        f"{f'v.{valor}' if valor != 'NULL' else 'CAST(NULL AS BIGINT)'} AS valor, {chave}, {depois} AS agora "
        f'FROM "{visao(contrato.contrato)}" a JOIN "{dados}" v ON v._lote_id = a._lote_id AND v._linha = a._linha '
        f'JOIN "{dados}" n ON {mesma("n", "v")} AND {quais} '
        f"WHERE v._lote_id < ? AND {antes} <> {depois} "
        "AND EXISTS (SELECT 1 FROM registro_lote r WHERE r.lote_id = v._lote_id AND r.grupo = '' "
        f"AND r.metrica = 'linhas' AND r.periodo = {depois}) "
        f'AND NOT EXISTS (SELECT 1 FROM "{dados}" o WHERE o._lote_id = v._lote_id AND {mesma("o", "v")} '
        f"AND {mes_na_tabela(contrato, 'o')} = {depois}) ORDER BY v._lote_id, v._linha",
        (lote_id, lote_id),
    )
    return {(x["_lote_id"], x["_linha"]): x for x in linhas}


def _iguais(contrato: Contrato, a: str, b: str) -> str:
    """As duas linhas são da mesma chave e, nas parcelas, também do mesmo mês: uma toma o lugar da outra."""
    partes = [f'{a}."{n}" = {b}."{n}"' for n in (coluna_fisica(contrato, c) for c in contrato.chave)]
    if por_mes(contrato):
        partes.append(f"{mes_na_tabela(contrato, a)} = {mes_na_tabela(contrato, b)}")
    return " AND ".join(partes)


def _ja_teve_repetida(banco: Banco, contrato: Contrato) -> bool:
    """O contrato já aceitou chave repetida, e a primeira carga com a regra nova ainda pode encolher uma chave."""
    return bool(
        banco.consultar(
            "SELECT 1 AS x FROM aviso a JOIN lote l ON l.id = a.lote_id WHERE l.contrato = ? "
            "AND a.regra = 'chave_repetida' LIMIT 1",
            (contrato.contrato,),
        )
    )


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
    """Com chave repetida, o envio novo troca as linhas da chave naquele mês. Se vier uma a menos, ela sai do total."""
    dados = tabela(contrato.contrato)
    nomes = [f'"{coluna_fisica(contrato, c)}"' for c in contrato.chave]
    mes = mes_na_tabela(contrato, "d") if por_mes(contrato) else "''"
    valor = (
        f'd."{coluna_fisica(contrato, contrato.conciliacao.valor)}"'
        if contrato.conciliacao
        else "CAST(NULL AS BIGINT)"
    )
    # Sem período não há mês para agrupar: o PostgreSQL recusa uma constante no GROUP BY.
    grupo = ", ".join([f"d.{n}" for n in nomes] + ([mes] if por_mes(contrato) else []))
    contar = (
        f"SELECT {', '.join(f'd.{n}' for n in nomes)}, {mes} AS mes, d._lote_id, COUNT(*) AS n, SUM({valor}) AS soma "
        f'FROM "{dados}" d'
    )
    fora = (
        "NOT EXISTS (SELECT 1 FROM ausencia a WHERE a.lote_origem = d._lote_id AND a.linha = d._linha "
        "AND a.retirada = 1)"
    )
    # O lote que valia antes deste, para cada chave (e mês).
    valia = f'd._lote_id = (SELECT MAX(o._lote_id) FROM "{dados}" o WHERE o._lote_id < ? AND {_iguais(contrato, "o", "d")})'
    linhas = banco.consultar(
        f"WITH novo AS ({contar} WHERE d._lote_id = ? GROUP BY {grupo}, d._lote_id), "
        f"antes AS ({contar} WHERE d._lote_id < ? AND {valia} AND {fora} GROUP BY {grupo}, d._lote_id) "
        "SELECT antes.*, novo.n AS veio, novo.soma AS soma_nova FROM antes JOIN novo ON antes.mes = novo.mes AND "
        f"{' AND '.join(f'antes.{n} = novo.{n}' for n in nomes)} WHERE antes.n > novo.n "
        f"ORDER BY {', '.join(f'antes.{n}' for n in nomes)}, antes.mes",
        (lote_id, lote_id, lote_id),
    )
    avisos = []
    for x in linhas:
        partes = tuple(str(x[coluna_fisica(contrato, c)]) for c in contrato.chave)
        rotulo = rotulo_chave(contrato, partes)
        antes, agora = (
            f" ({reais(int(soma))})" if soma is not None else "" for soma in (x["soma"], x["soma_nova"])
        )
        quando = f" em {mes_por_extenso(x['mes'])}" if x["mes"] else ""
        inicio = (
            f"{' + '.join(contrato.chave)} {rotulo}: tinha {milhar(x['n'])} linhas{quando} "
            f"no lote {x['_lote_id']}{antes} e agora veio com "
        )
        if x["veio"] + _retidas(contrato, resultado, partes, x["mes"]) >= x["n"]:
            fim = f"{milhar(x['veio'])}{agora}; o resto ficou em quarentena e está fora do total até ser corrigido."
        else:
            fim = f"{milhar(x['veio'])}{agora}. A diferença já saiu do total."
        avisos.append((lote_id, " + ".join(contrato.chave), MENOS_LINHAS, rotulo, inicio + fim))
    banco.varios(
        "INSERT INTO aviso (lote_id, linha, coluna, regra, valor, mensagem) VALUES (?, NULL, ?, ?, ?, ?)",
        avisos,
    )


def decidir(
    banco: Banco,
    contrato: Contrato,
    lote_id: int,
    *,
    retirar: bool,
    periodo: str | None = None,
    linhas: Collection[tuple[int, int]] | None = None,
) -> int:
    """Tira do total o que faltou no lote, ou mantém nele. As linhas continuam guardadas. Diz quantas mudaram.

    Com `linhas` (lote de origem e número da linha), vale só para elas, já decididas ou não.

    Se há linha esperando resposta, a decisão é só sobre ela: o que alguém já decidiu não muda junto. Sem nenhuma
    esperando, retirar vale para as mantidas e manter devolve as retiradas.
    """
    filtro, valores = (" AND periodo = ?", (lote_id, periodo)) if periodo is not None else ("", (lote_id,))
    if linhas is not None:
        if not linhas:
            raise ErroAusencia("Marque pelo menos uma linha. Nada mudou.")
        filtro += f" AND (lote_origem, linha) IN (VALUES {', '.join(['(?, ?)'] * len(linhas))})"
        valores = (*valores, *(n for par in linhas for n in par))
    with banco.transacao(contrato.contrato):
        conferir_contrato(banco, contrato)
        faltas = banco.consultar(
            f"SELECT voltou_em, retirada, decidido_em FROM ausencia WHERE lote_id = ?{filtro}", valores
        )
        onde = f" em {periodo}" if periodo else ""
        if not faltas:
            raise ErroAusencia(f"Nenhuma linha faltou no lote {lote_id}{onde}.")
        if linhas is not None and len(faltas) != len(set(linhas)):
            raise ErroAusencia(
                f"Alguma das linhas escolhidas não faltou no lote {lote_id}{onde}. Nada mudou."
            )
        if all(x["voltou_em"] for x in faltas):
            raise ErroAusencia(
                f"O que faltou no lote {lote_id}{onde} já voltou em outro envio. Não há o que decidir."
            )
        vigia = Vigia(contrato)
        vigia.antes(banco)
        # A decisão é sobre a linha: vale para todo lote em que a mesma linha faltou, e conta uma vez só.
        if linhas is not None:
            quais = "retirada = 0" if retirar else "(retirada = 1 OR decidido_em IS NULL)"
        elif any(x["voltou_em"] is None and not x["retirada"] and x["decidido_em"] is None for x in faltas):
            quais = "retirada = 0 AND decidido_em IS NULL"
        else:
            quais = f"retirada = {int(not retirar)}"
        mudar = (
            f"{quais} AND voltou_em IS NULL AND (lote_origem, linha) IN "
            f"(SELECT lote_origem, linha FROM ausencia WHERE lote_id = ?{filtro})"
        )
        mudou = banco.consultar(
            f"SELECT COUNT(*) AS n FROM (SELECT DISTINCT lote_origem, linha FROM ausencia WHERE {mudar}) x",
            valores,
        )[0]["n"]
        banco.executar(
            f"UPDATE ausencia SET retirada = ?, decidido_em = ? WHERE {mudar}",
            (int(retirar), datetime.now().astimezone().isoformat(timespec="seconds"), *valores),
        )
        vigia.conferir(banco, lote_id)
        publicar(banco, contrato)  # cliente retirado deixa de ser o principal do grupo dele
    return mudou
