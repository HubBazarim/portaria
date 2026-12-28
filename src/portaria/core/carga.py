"""Grava um lote validado, inteiro ou nada. O mesmo arquivo nunca entra duas vezes."""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import PureWindowsPath
from typing import Protocol

from .banco import Banco, ErroBanco
from .contrato import DINHEIRO, Contrato, esconder
from .validacao import Ocorrencia, Resultado

_SEPARADOR = "\x1f"
# Avisos para quem opera a Portaria. Não vão na mensagem para quem enviou o arquivo.
LINHAS_DE_VOLTA = "linhas_de_volta"
LINHAS_FORA = "linhas_fora_do_total"


class ContratoMudou(ErroBanco):
    """Com o contrato novo, linhas gravadas com o antigo sairiam do total sem ninguém pedir."""


@dataclass(frozen=True)
class Carga:
    lote_id: int
    status: str
    ja_existia: bool = False
    superadas: int = 0  # linhas deste lote que envios mais novos já substituíram
    versao_anterior: int | None = None  # o arquivo entrou com outra versão do contrato


class Acompanhante(Protocol):
    """Módulo opcional que participa da mesma transação da carga."""

    def antes(self, banco: Banco) -> None: ...

    def depois(self, banco: Banco, lote_id: int) -> None: ...


def tabela(contrato: str) -> str:
    return f"dados_{contrato}"


def visao(contrato: str) -> str:
    return f"atual_{contrato}"


def coluna_fisica(contrato: Contrato, nome: str) -> str:
    """Dinheiro é gravado em centavos, e o nome da coluna diz isso."""
    return f"{nome}_centavos" if contrato.colunas[nome].tipo in DINHEIRO else nome


def por_mes(contrato: Contrato) -> bool:
    """Com chave repetida (parcelas), o envio novo só troca as linhas da chave no mês que veio."""
    return bool(contrato.chave and contrato.periodo) and contrato.politica.chave_repetida == "avisar"


def mes_na_tabela(contrato: Contrato, apelido: str) -> str:
    """O mês de uma linha em `dados_`, onde a data é sempre texto ISO."""
    return f"COALESCE(substr({apelido}.\"{contrato.periodo.coluna}\", 1, 7), '')"


def colunas_novas(banco: Banco, contrato: Contrato, nomes: Iterable[str]) -> list[str]:
    """Colunas que o contrato já declara, mas que nenhum arquivo trouxe ainda."""
    existentes = banco.colunas(visao(contrato.contrato))
    return [n for n in nomes if coluna_fisica(contrato, n) not in existentes]


def rotulo_chave(contrato: Contrato, partes: Iterable) -> str:
    """A chave para mostrar na tela e no relatório, sem revelar documento."""
    pares = zip(contrato.chave, map(str, partes), strict=True)
    return " / ".join(esconder(p) if contrato.colunas[n].mascarar else p for n, p in pares)


def carregar(
    banco: Banco, resultado: Resultado, acompanhante: Acompanhante | None = None, *, de_novo: bool = False
) -> Carga:
    """`de_novo` só age quando muda alguma coisa: há envio mais novo por cima, ou o contrato mudou de versão."""
    contrato = resultado.contrato
    with banco.transacao(contrato.contrato):
        existente = banco.consultar(
            "SELECT id, status, aceitas, versao FROM lote WHERE contrato = ? AND sha256 = ? AND status <> 'REJEITADO' "
            "ORDER BY id DESC",
            (contrato.contrato, resultado.sha256),
        )
        if existente:
            anterior = existente[0]
            valendo = banco.consultar(
                f'SELECT COUNT(*) AS n FROM "{visao(contrato.contrato)}" WHERE _lote_id = ?',
                (anterior["id"],),
            )[0]["n"]
            superadas = anterior["aceitas"] - valendo
            # Sem chave, a mesma linha entraria ao lado da antiga e contaria em dobro.
            mudou = bool(contrato.chave) and anterior["versao"] != contrato.versao
            if not (de_novo and (superadas or mudou)):
                return Carga(
                    anterior["id"],
                    anterior["status"],
                    ja_existia=True,
                    superadas=superadas,
                    versao_anterior=anterior["versao"] if mudou else None,
                )
        lote_id = banco.executar(
            "INSERT INTO lote (contrato, versao, remetente, arquivo, sha256, recebido_em, linhas_recebidas, "
            "aceitas, quarentena, valor_retido, repeticao, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (
                contrato.contrato,
                contrato.versao,
                contrato.remetente,
                nome_seguro(resultado.arquivo),
                resultado.sha256,
                datetime.now().astimezone().isoformat(timespec="seconds"),
                resultado.recebidas,
                resultado.aceitas,
                resultado.quarentena,
                resultado.valor_retido,
                len(existente),
                resultado.status,
            ),
        ).fetchone()["id"]
        graves = [o for o in resultado.estrutura if o.grave]
        leves = [o for o in resultado.estrutura if not o.grave]
        _ocorrencias(banco, "quarentena", lote_id, [*graves, *resultado.erros])
        _ocorrencias(banco, "aviso", lote_id, [*leves, *resultado.avisos])
        if resultado.status != "REJEITADO":
            conferir_contrato(banco, contrato)
            if acompanhante:
                acompanhante.antes(banco)
            voltaram, sairam = _preparar_tabela(banco, contrato)
            _linhas(banco, contrato, lote_id, resultado)
            # Só para comparar lotes: fica no banco, ao lado dos dados, e nunca é exibida.
            banco.varios(
                "INSERT INTO chave_retida (lote_id, chave) VALUES (?, ?)",
                [(lote_id, _SEPARADOR.join(chave)) for chave in sorted(resultado.chaves_retidas)],
            )
            _avisar_quem_opera(banco, contrato, lote_id, voltaram, sairam)
            _guardar_base(banco, contrato)
            if acompanhante:
                acompanhante.depois(banco, lote_id)
    return Carga(lote_id, resultado.status)


def nome_seguro(nome: str) -> str:
    """Nome só para exibir: sem pasta e sem caractere de controle. Nunca vira caminho."""
    return "".join(c for c in PureWindowsPath(nome).name if c.isprintable())[:200] or "sem_nome"


def _ocorrencias(banco: Banco, destino: str, lote_id: int, itens: list[Ocorrencia]) -> None:
    banco.varios(
        f"INSERT INTO {destino} (lote_id, linha, coluna, regra, valor, mensagem) VALUES (?, ?, ?, ?, ?, ?)",
        [(lote_id, o.linha, o.coluna, o.regra, o.valor, o.mensagem) for o in itens],
    )


def _linhas(banco: Banco, contrato: Contrato, lote_id: int, resultado: Resultado) -> None:
    nomes = ", ".join(f'"{coluna_fisica(contrato, n)}"' for n in contrato.colunas)
    marcas = ", ".join("?" * (len(contrato.colunas) + 2))
    # Os nomes vêm do contrato, que só aceita [a-z0-9_]; os valores vão por parâmetro.
    banco.varios(
        f'INSERT INTO "{tabela(contrato.contrato)}" (_lote_id, _linha, {nomes}) VALUES ({marcas})',
        ((lote_id, linha.numero, *linha.valores) for linha in resultado.linhas),
    )
    banco.contar_de_novo(tabela(contrato.contrato))


def _preparar_tabela(banco: Banco, contrato: Contrato) -> tuple[list[dict], int]:
    """Devolve as linhas antigas que voltaram ao total com a visão nova, e quantas saíram dele."""
    nome = tabela(contrato.contrato)
    numericas = {"inteiro", *DINHEIRO}
    desejadas = {
        coluna_fisica(contrato, n): "BIGINT" if c.tipo in numericas else "TEXT"
        for n, c in contrato.colunas.items()
    }
    atuais = banco.colunas(nome)
    if not atuais:
        definicao = ", ".join(f'"{n}" {t}' for n, t in desejadas.items())
        banco.executar(
            f'CREATE TABLE "{nome}" (_lote_id BIGINT NOT NULL REFERENCES lote (id), '
            f"_linha INTEGER NOT NULL, {definicao}, PRIMARY KEY (_lote_id, _linha))"
        )
    for coluna, tipo in desejadas.items() if atuais else ():
        if coluna not in atuais:
            banco.executar(f'ALTER TABLE "{nome}" ADD COLUMN "{coluna}" {tipo}')
        elif atuais[coluna] != tipo:
            raise ContratoMudou(
                f"A coluna '{coluna}' já existe em {nome} com outro tipo. Dê outro nome à coluna ou ao contrato. "
                "Nada foi gravado."
            )
    return _preparar_visao(banco, contrato)


def _chave_gravada(banco: Banco, contrato: Contrato) -> list[str] | None:
    """As colunas da chave com que a visão foi criada. None: ainda não há visão."""
    visoes = banco.consultar("SELECT definicao FROM visao WHERE nome = ?", (visao(contrato.contrato),))
    if not visoes:
        return None
    grupo = re.search(r"GROUP BY (.+?)\) u ON", visoes[0]["definicao"])
    colunas = re.sub(r"COALESCE\(.+", "", grupo[1]) if grupo else ""  # o mês, quando há, vem por último
    return re.findall('"(.+?)"', colunas)


def _fisicas(contrato: Contrato) -> list[str]:
    return [coluna_fisica(contrato, n) for n in contrato.chave]


def _n(numero: int, uma: str, varias: str) -> str:
    return f"{numero} {uma if numero == 1 else varias}"


def _nome(fisica: str) -> str:
    """O nome da coluna como está no contrato."""
    return fisica.removesuffix("_centavos")


def _base(contrato: Contrato) -> dict:
    """Tudo o que decide quais linhas contam, quanto valem e em que mês."""
    return {
        "chave": _fisicas(contrato),
        "por_mes": por_mes(contrato),
        "valor": coluna_fisica(contrato, contrato.conciliacao.valor) if contrato.conciliacao else None,
        "periodo": contrato.periodo.coluna if contrato.periodo else None,
        "tipos": {coluna_fisica(contrato, n): c.tipo for n, c in contrato.colunas.items()},
    }


def _base_gravada(banco: Banco, contrato: Contrato) -> dict | None:
    achada = banco.consultar("SELECT base FROM base_total WHERE contrato = ?", (contrato.contrato,))
    return json.loads(achada[0]["base"]) if achada else None


def _guardar_base(banco: Banco, contrato: Contrato) -> None:
    antiga, nova = _base_gravada(banco, contrato), _base(contrato)
    if antiga == nova:
        return
    if antiga:  # coluna que saiu do contrato pode voltar depois: o tipo dela continua valendo
        nova["tipos"] = antiga["tipos"] | nova["tipos"]
    banco.executar("DELETE FROM base_total WHERE contrato = ?", (contrato.contrato,))
    banco.executar(
        "INSERT INTO base_total (contrato, base) VALUES (?, ?)", (contrato.contrato, json.dumps(nova))
    )


def _sem_valor(banco: Banco, contrato: Contrato, colunas: list[str]) -> int:
    """Linhas gravadas em que falta alguma destas colunas. Coluna que nem existe falta em todas."""
    dados = tabela(contrato.contrato)
    existentes = banco.colunas(dados)
    if any(c not in existentes for c in colunas):
        return _contar(banco, dados)
    return _contar(banco, dados, "WHERE " + " OR ".join(f'"{c}" IS NULL' for c in colunas)) if colunas else 0


_SAIDA = (
    "Se só o título mudou no arquivo, mantenha o nome da coluna no contrato e ponha o título novo em apelidos. "
    "Se a regra mudou mesmo, dê outro nome ao contrato e carregue os arquivos nele. Nada foi gravado."
)


def conferir_contrato(banco: Banco, contrato: Contrato) -> None:
    """Recusa o contrato que mudaria, sem ninguém pedir, o total do que já está gravado.

    A regra em uso fica em `base_total`. Se mudou, a comparação é linha por linha: mudança que não mexe em nenhuma
    linha que está valendo passa.
    """
    dados = tabela(contrato.contrato)
    if not banco.colunas(dados) or not banco.consultar(f'SELECT 1 AS x FROM "{dados}" LIMIT 1'):
        return
    antiga, nova = _base_gravada(banco, contrato), _base(contrato)
    if antiga == nova:
        return
    chave = antiga["chave"] if antiga else _chave_gravada(banco, contrato)
    if chave is not None:
        _conferir_chave(banco, contrato, chave)
    if antiga is None:
        _conferir_sem_base(banco, contrato, nova)
        return
    for nome, c in contrato.colunas.items():
        for fisica in (nome, f"{nome}_centavos"):  # de texto para dinheiro, o nome no banco também muda
            _conferir_tipo(banco, contrato, fisica, antiga["tipos"].get(fisica, c.tipo), c.tipo)
    for papel, campo in (("valor", "valor"), ("período", "periodo")):
        if antiga[campo] and antiga[campo] != nova[campo]:
            _conferir_papel(banco, contrato, papel, antiga[campo], nova[campo])
    if antiga["por_mes"] != nova["por_mes"] and nova["chave"]:
        _conferir_repeticao(banco, contrato)


def _conferir_chave(banco: Banco, contrato: Contrato, antiga: list[str]) -> None:
    nova = _fisicas(contrato)
    if set(antiga) == set(nova):
        return
    # Até a v1.6 a chave mudava em silêncio e tirava linhas do total. Voltar à chave que elas têm conserta.
    if nova and _sem_valor(banco, contrato, antiga) and _serve_de_chave(banco, contrato, antiga, nova):
        return
    era, agora = (" + ".join(map(_nome, c)) or "nenhuma" for c in (antiga, nova))
    raise ContratoMudou(
        f"A chave do contrato mudou: era {era} e agora é {agora}. As linhas já gravadas sairiam do total ou "
        f"contariam em dobro. {_SAIDA}"
    )


def _serve_de_chave(banco: Banco, contrato: Contrato, antiga: list[str], nova: list[str]) -> bool:
    """A chave de antes: a mesma sem as colunas vazias, ou outra que está cheia e nunca se repete em um arquivo."""
    if _sem_valor(banco, contrato, nova):
        return False
    if set(nova) == {c for c in antiga if not _sem_valor(banco, contrato, [c])}:
        return True
    colunas = ", ".join(f'"{c}"' for c in nova)
    return not banco.consultar(
        f'SELECT 1 AS x FROM "{tabela(contrato.contrato)}" GROUP BY _lote_id, {colunas} HAVING COUNT(*) > 1 LIMIT 1'
    )


def _conferir_tipo(banco: Banco, contrato: Contrato, coluna: str, era: str, agora: str) -> None:
    if era == agora or {era, agora} <= DINHEIRO:
        return
    dados = tabela(contrato.contrato)
    if coluna in banco.colunas(dados) and _contar(banco, dados, f'WHERE "{coluna}" IS NOT NULL'):
        base = _base(contrato)
        outra = "Dê outro nome à coluna no contrato e ponha o título do arquivo em apelidos, ou dê"
        if coluna in (*base["chave"], base["valor"], base["periodo"]):  # estas não podem mudar de nome
            outra = "Dê"
        raise ContratoMudou(
            f"A coluna '{_nome(coluna)}' era do tipo {era} e agora é {agora}. O que já está gravado nela foi lido com o "
            f"tipo antigo e seria entendido errado. {outra} outro nome ao contrato e carregue os arquivos nele. Nada foi "
            "gravado."
        )


def _conferir_papel(banco: Banco, contrato: Contrato, papel: str, antiga: str, nova: str | None) -> None:
    if nova is None:
        raise ContratoMudou(
            f"O contrato deixou de declarar a coluna de {papel}, que era '{_nome(antiga)}'. Sem ela, mudança em mês fechado "
            f"não gera mais alerta. {_SAIDA}"
        )
    dados, atual = tabela(contrato.contrato), visao(contrato.contrato)
    existentes = banco.colunas(dados)

    def ler(coluna: str) -> str:
        if papel == "valor":
            return f'COALESCE(d."{coluna}", 0)' if coluna in existentes else "0"
        return f"COALESCE(substr(d.\"{coluna}\", 1, 7), '')" if coluna in existentes else "''"

    mudam = banco.consultar(
        f'SELECT COUNT(*) AS n, MIN(d._lote_id) AS lote FROM "{dados}" d JOIN "{atual}" a '
        f"ON a._lote_id = d._lote_id AND a._linha = d._linha WHERE {ler(antiga)} <> {ler(nova)}"
    )[0]
    if mudam["n"]:
        raise ContratoMudou(
            f"A coluna de {papel} do contrato era '{_nome(antiga)}' e agora é '{_nome(nova)}'. Isso mudaria o {papel} de "
            f"{_n(mudam['n'], 'linha já gravada', 'linhas já gravadas')}, a partir do lote {mudam['lote']}. {_SAIDA}"
        )
    if papel == "período" and por_mes(contrato) and nova in existentes:
        _conferir_substituidas(banco, contrato, antiga, nova)


def _conferir_substituidas(banco: Banco, contrato: Contrato, antiga: str, nova: str) -> None:
    """Nas parcelas, o mês diz quem substitui quem: com outra coluna, uma linha já trocada poderia voltar."""
    dados, atual = tabela(contrato.contrato), visao(contrato.contrato)
    chave = ", ".join(f'"{c}"' for c in _fisicas(contrato))
    igual = " AND ".join(f'u."{c}" = d."{c}"' for c in _fisicas(contrato))
    valeriam = (
        f'SELECT d._lote_id, d._linha FROM "{dados}" d JOIN (SELECT {chave}, {mes_na_tabela(contrato, "x")} AS _mes, '
        f'MAX(_lote_id) AS ultimo FROM "{dados}" x GROUP BY {chave}, {mes_na_tabela(contrato, "x")}) u ON {igual} '
        f"AND u._mes = {mes_na_tabela(contrato, 'd')} AND u.ultimo = d._lote_id WHERE NOT EXISTS (SELECT 1 FROM ausencia a "
        "WHERE a.lote_origem = d._lote_id AND a.linha = d._linha AND a.retirada = 1)"
    )
    valem = f'SELECT _lote_id, _linha FROM "{atual}"'
    for a, b in ((valeriam, valem), (valem, valeriam)):
        if banco.consultar(f"SELECT * FROM ({a} EXCEPT {b}) x LIMIT 1"):
            raise ContratoMudou(
                f"A coluna de período do contrato era '{antiga}' e agora é '{nova}'. Com ela, linhas que um envio mais "
                f"novo já trocou voltariam ao total, ou o contrário. {_SAIDA}"
            )


def _conferir_repeticao(banco: Banco, contrato: Contrato) -> None:
    """Trocar `chave_repetida` muda quais linhas um envio novo substitui."""
    dados = tabela(contrato.contrato)
    chave = ", ".join(f'x."{c}"' for c in _fisicas(contrato))
    por = f"{chave}, {mes_na_tabela(contrato, 'x')}" if contrato.periodo else chave
    grupos = f'SELECT {chave}, MAX(_lote_id) AS ultimo FROM "{dados}" x GROUP BY {por}'
    colunas = ", ".join(f'"{c}"' for c in _fisicas(contrato))
    if banco.consultar(
        f"SELECT 1 AS x FROM ({grupos}) g GROUP BY {colunas} HAVING MIN(ultimo) <> MAX(ultimo) LIMIT 1"
    ):
        raise ContratoMudou(
            "O contrato mudou o que fazer com chave repetida, ou passou a ter período. Há chaves gravadas em mais de "
            f"um mês, e parte das linhas delas entraria no total ou sairia dele. {_SAIDA}"
        )


def _conferir_sem_base(banco: Banco, contrato: Contrato, nova: dict) -> None:
    """Banco gravado até a v1.7: a regra em uso é a que explica o registro do último lote."""
    dados = tabela(contrato.contrato)
    existentes = banco.colunas(dados)
    for nome, c in contrato.colunas.items():
        if c.tipo == "data" and nome in existentes:
            ruim = f'WHERE "{nome}" IS NOT NULL AND "{nome}" NOT LIKE \'____-__-__\''
            if _contar(banco, dados, ruim):
                _conferir_tipo(banco, contrato, nome, "texto", "data")
    ultimo = banco.consultar(
        "SELECT MAX(l.id) AS id FROM lote l JOIN registro_lote r ON r.lote_id = l.id WHERE l.contrato = ?",
        (contrato.contrato,),
    )[0]["id"]
    if ultimo is None:
        return
    registro: dict[str, dict[str, int]] = {}
    for x in banco.consultar(
        "SELECT periodo, metrica, valor FROM registro_lote WHERE lote_id = ? AND grupo = ''", (ultimo,)
    ):
        registro.setdefault(x["periodo"], {})[x["metrica"]] = int(x["valor"])
    tinha = {
        "período": any(registro),
        "valor": any("soma_centavos" in numeros for numeros in registro.values()),
    }
    mes = mes_na_tabela(contrato, "d") if nova["periodo"] in existentes and tinha["período"] else "''"
    soma = f'SUM(COALESCE(d."{nova["valor"]}", 0))' if nova["valor"] in existentes else "0"
    agora = {
        x["periodo"]: {"linhas": x["linhas"], "soma_centavos": int(x["soma"])}
        for x in banco.consultar(
            f'SELECT {mes} AS periodo, COUNT(*) AS linhas, {soma} AS soma FROM "{dados}" d WHERE _lote_id = ? GROUP BY 1',
            (ultimo,),
        )
    }
    for papel, metrica in (("período", "linhas"), ("valor", "soma_centavos")):
        antes, depois = ({p: x.get(metrica) for p, x in y.items()} for y in (registro, agora))
        if tinha[papel] and (nova["periodo" if papel == "período" else "valor"] is None or antes != depois):
            raise ContratoMudou(
                f"A coluna de {papel} do contrato não é a mesma com que o lote {ultimo} foi gravado. O total do que já "
                f"está gravado mudaria. {_SAIDA}"
            )

    if _lotes_que_nao_batem(banco, contrato, nova["periodo"], nova["valor"]):
        datas = [n for n, c in contrato.colunas.items() if c.tipo == "data" and n in existentes]
        valores = [c for c in existentes if c.endswith("_centavos")]
        for periodo in datas if tinha["período"] else [None]:
            for coluna in valores if tinha["valor"] else [None]:
                if not _lotes_que_nao_batem(banco, contrato, periodo, coluna):
                    era = " e ".join(f"'{_nome(c)}'" for c in (periodo, coluna) if c)
                    raise ContratoMudou(
                        f"Todos os lotes gravados batem com {era} como período e valor, e não com o que o contrato declara "
                        f"agora. O total do que já está gravado mudaria. {_SAIDA}"
                    )


def _lotes_que_nao_batem(
    banco: Banco, contrato: Contrato, periodo: str | None, valor: str | None
) -> list[int]:
    """Lotes cujo registro, feito na carga, não sai igual com estas colunas."""
    dados = tabela(contrato.contrato)
    existentes = banco.colunas(dados)
    registro: dict[int, dict[tuple, int]] = {}
    for x in banco.consultar(
        "SELECT r.lote_id, r.periodo, r.metrica, r.valor FROM registro_lote r JOIN lote l ON l.id = r.lote_id "
        "WHERE l.contrato = ? AND r.grupo = ''",
        (contrato.contrato,),
    ):
        registro.setdefault(x["lote_id"], {})[x["periodo"], x["metrica"]] = int(x["valor"])
    mes = f"COALESCE(substr(\"{periodo}\", 1, 7), '')" if periodo in existentes else "''"
    soma = f'SUM(COALESCE("{valor}", 0))' if valor in existentes else "0"
    agora: dict[int, dict[tuple, int]] = {}
    for x in banco.consultar(
        f'SELECT _lote_id, {mes} AS periodo, COUNT(*) AS n, {soma} AS soma FROM "{dados}" GROUP BY 1, 2'
    ):
        for metrica, numero in (("linhas", x["n"]), ("soma_centavos", int(x["soma"]))):
            deste = agora.setdefault(x["_lote_id"], {})
            deste[x["periodo"], metrica] = numero
            deste["*", metrica] = deste.get(("*", metrica), 0) + numero
    ruins = []
    for lote, antes in registro.items():
        sem_mes = not any(p for p, _ in antes)  # gravado quando o contrato ainda não tinha período
        tem = agora.get(lote, {})
        if any(tem.get(("*" if sem_mes else p, m), 0) != n for (p, m), n in antes.items()):
            ruins.append(lote)
    return sorted(ruins)


def _preparar_visao(banco: Banco, contrato: Contrato) -> tuple[list[dict], int]:
    """`atual_<contrato>`: para cada chave, a versão do lote mais recente. É o que o Power BI lê."""
    dados, nome = tabela(contrato.contrato), visao(contrato.contrato)
    colunas = {"_lote_id": "d._lote_id", "_linha": "d._linha"}
    for n, c in contrato.colunas.items():
        fisica = coluna_fisica(contrato, n)
        colunas[fisica] = f'd."{fisica}"'
        if c.tipo in DINHEIRO:
            colunas[n] = (
                f'CAST(d."{fisica}" / 100.0 AS NUMERIC(20, 2)) AS "{n}"'
                if banco.postgres
                else f'd."{fisica}" / 100.0 AS "{n}"'
            )
        elif c.tipo == "data" and banco.postgres:
            colunas[n] = f'CAST(d."{fisica}" AS DATE) AS "{n}"'
    # Coluna nova vai para o fim: é a única forma de o PostgreSQL trocar a visão sem apagá-la.
    ordem = [c for c in banco.colunas(nome) if c in colunas]
    ordem += [c for c in colunas if c not in ordem]
    chave = [f'"{coluna_fisica(contrato, n)}"' for n in contrato.chave]
    juncao = ""
    if chave:
        iguais, escolha, grupo = " AND ".join(f"u.{c} = d.{c}" for c in chave), [*chave], [*chave]
        if por_mes(contrato):
            mes = mes_na_tabela(contrato, "x")
            iguais += f" AND u._mes = {mes_na_tabela(contrato, 'd')}"
            escolha, grupo = [*chave, f"{mes} AS _mes"], [*chave, mes]
        juncao = (
            f'JOIN (SELECT {", ".join(escolha)}, MAX(_lote_id) AS ultimo FROM "{dados}" x GROUP BY {", ".join(grupo)}) u '
            f"ON {iguais} AND d._lote_id = u.ultimo "
            "WHERE NOT EXISTS (SELECT 1 FROM ausencia a WHERE a.lote_origem = d._lote_id AND a.linha = d._linha "
            "AND a.retirada = 1)"
        )
    definicao = f'SELECT {", ".join(colunas[c] for c in ordem)} FROM "{dados}" d {juncao}'
    anterior = banco.consultar("SELECT definicao FROM visao WHERE nome = ?", (nome,))
    _indexar(banco, contrato, chave)
    if anterior and anterior[0]["definicao"] == definicao:
        return [], 0
    banco.trocar_visao(nome, definicao)
    banco.executar("DELETE FROM visao WHERE nome = ?", (nome,))
    banco.executar("INSERT INTO visao (nome, definicao) VALUES (?, ?)", (nome, definicao))
    if not anterior:
        return [], 0
    valem = f'SELECT _lote_id, _linha FROM "{nome}"'
    # Até a v1.6 a visão não tinha o número da linha. O que muda é só a lista de colunas: o resto diz quais linhas valiam.
    velha = anterior[0]["definicao"]
    valiam = "SELECT d._lote_id, d._linha" + velha[velha.index(f' FROM "{dados}" d') :]
    voltaram = banco.consultar(f"{valem} EXCEPT {valiam} ORDER BY 1, 2")
    sairam = banco.consultar(f"SELECT COUNT(*) AS n FROM ({valiam} EXCEPT {valem}) x")[0]["n"]
    return voltaram, sairam


def _contar(banco: Banco, origem: str, filtro: str = "") -> int:
    return banco.consultar(f'SELECT COUNT(*) AS n FROM "{origem}" {filtro}')[0]["n"]


def _avisar_quem_opera(
    banco: Banco, contrato: Contrato, lote_id: int, voltaram: list[dict], sairam: int
) -> None:
    avisos = []
    if voltaram:
        quais = ", ".join(_onde_esta(banco, contrato, x) for x in voltaram[:5])
        resto = f" e mais {len(voltaram) - 5}" if len(voltaram) > 5 else ""
        avisos.append(
            (
                LINHAS_DE_VOLTA,
                f"{_n(len(voltaram), 'linha de envio antigo voltou', 'linhas de envios antigos voltaram')} ao total, porque "
                f"a regra anterior não {'a' if len(voltaram) == 1 else 'as'} contava: {quais}{resto}. Confira os totais "
                "desses meses.",
            )
        )
    if sairam:
        texto = _n(sairam, "linha antiga saiu", "linhas antigas saíram")
        avisos.append(
            (LINHAS_FORA, f"{texto} do total com a regra nova. Confira os totais dos meses antigos.")
        )
    # Só na primeira carga depois de atualizar um banco até a v1.7.
    if _base_gravada(banco, contrato) is None:
        base = _base(contrato)
        vazias = [c for c in base["chave"] if _sem_valor(banco, contrato, [c])]
        if vazias:
            avisos.append(
                (
                    LINHAS_FORA,
                    f"{_n(_fora_da_visao(banco, contrato, vazias), 'linha antiga está', 'linhas antigas estão')} fora do "
                    f"total: falta {' e '.join(map(_nome, vazias))}, que entrou na chave depois. Para voltar ao total, tire "
                    "essa coluna da chave do contrato e carregue de novo.",
                )
            )
        if outros := [
            x for x in _lotes_que_nao_batem(banco, contrato, base["periodo"], base["valor"]) if x != lote_id
        ]:
            avisos.append(
                (
                    LINHAS_FORA,
                    f"{'O lote' if len(outros) == 1 else 'Os lotes'} {', '.join(map(str, outros[:10]))}"
                    f"{' e outros' if len(outros) > 10 else ''} {'foi gravado' if len(outros) == 1 else 'foram gravados'} com "
                    "outra coluna de valor ou de período. Os totais desses meses podem não ser os da época.",
                )
            )
    banco.varios(
        "INSERT INTO aviso (lote_id, linha, coluna, regra, valor, mensagem) VALUES (?, NULL, '', ?, '', ?)",
        [(lote_id, regra, mensagem) for regra, mensagem in avisos],
    )


def _onde_esta(banco: Banco, contrato: Contrato, linha: dict) -> str:
    colunas = ", ".join(f'"{c}"' for c in _fisicas(contrato)) or "_linha"
    mes = mes_na_tabela(contrato, "d") if contrato.periodo else "''"
    x = banco.consultar(
        f'SELECT {colunas}, {mes} AS _mes FROM "{tabela(contrato.contrato)}" d WHERE _lote_id = ? AND _linha = ?',
        (linha["_lote_id"], linha["_linha"]),
    )[0]
    rotulo = rotulo_chave(contrato, [x[c] for c in _fisicas(contrato)]) or f"linha {linha['_linha']}"
    return f"{rotulo}{' em ' + x['_mes'] if x['_mes'] else ''} (lote {linha['_lote_id']})"


def _fora_da_visao(banco: Banco, contrato: Contrato, vazias: list[str]) -> int:
    """Chaves que só existem sem as colunas novas. Versões antigas da mesma linha contam uma vez."""
    dados = tabela(contrato.contrato)
    cheias = ", ".join(f'"{c}"' for c in _fisicas(contrato) if c not in vazias)
    if not cheias:
        return _sem_valor(banco, contrato, vazias)
    completa = " AND ".join(f'"{c}" IS NOT NULL' for c in vazias)
    return banco.consultar(
        f'SELECT COUNT(*) AS n FROM (SELECT {cheias} FROM "{dados}" GROUP BY {cheias} '
        f"HAVING MAX(CASE WHEN {completa} THEN 1 ELSE 0 END) = 0) x"
    )[0]["n"]


def _indexar(banco: Banco, contrato: Contrato, chave: list[str]) -> None:
    """Chave e lote juntos. Só com a chave, o SQLite relê a tabela inteira para cada cliente."""
    dados, nome = tabela(contrato.contrato), f"chave_lote_{contrato.contrato}"
    existentes = banco.indices(dados)
    if not chave or (nome in existentes and _chave_gravada(banco, contrato) == [c.strip('"') for c in chave]):
        return
    for antigo in sorted(i for i in existentes if i.startswith("chave_")):  # até a v1.6 havia um por versão
        banco.executar(f'DROP INDEX "{antigo}"')
    banco.executar(f'CREATE INDEX "{nome}" ON "{dados}" ({", ".join(chave)}, _lote_id)')


def chaves_retidas(banco: Banco, lote_id: int) -> set[tuple[str, ...]]:
    linhas = banco.consultar("SELECT chave FROM chave_retida WHERE lote_id = ?", (lote_id,))
    return {tuple(x["chave"].split(_SEPARADOR)) for x in linhas}


def historico(banco: Banco, contrato: str | None = None, limite: int = 50) -> list[dict]:
    filtro, valores = ("WHERE contrato = ?", (contrato,)) if contrato else ("", ())
    return banco.consultar(f"SELECT * FROM lote {filtro} ORDER BY id DESC LIMIT ?", (*valores, limite))
