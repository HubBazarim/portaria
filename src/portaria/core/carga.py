"""Grava um lote validado, inteiro ou nada. O mesmo arquivo nunca entra duas vezes."""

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
            _conferir_base(banco, contrato)
            if acompanhante:
                acompanhante.antes(banco)
            _preparar_tabela(banco, contrato)
            _linhas(banco, contrato, lote_id, resultado)
            # Só para comparar lotes: fica no banco, ao lado dos dados, e nunca é exibida.
            banco.varios(
                "INSERT INTO chave_retida (lote_id, chave) VALUES (?, ?)",
                [(lote_id, _SEPARADOR.join(chave)) for chave in sorted(resultado.chaves_retidas)],
            )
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


def _preparar_tabela(banco: Banco, contrato: Contrato) -> None:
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
            raise ErroBanco(
                f"A coluna '{coluna}' já existe em {nome} com outro tipo. Dê outro nome à coluna ou ao contrato."
            )
    _preparar_visao(banco, contrato)


def _chave_gravada(banco: Banco, contrato: Contrato) -> list[str] | None:
    """As colunas da chave com que a visão foi criada. None: ainda não há visão."""
    visoes = banco.consultar("SELECT definicao FROM visao WHERE nome = ?", (visao(contrato.contrato),))
    if not visoes:
        return None
    grupo = re.search(r"GROUP BY (.+?)\) u ON", visoes[0]["definicao"])
    return re.findall('"(.+?)"', grupo[1]) if grupo else []


def _conferir_base(banco: Banco, contrato: Contrato) -> None:
    """Chave, valor e período definem o total. Se mudam, as linhas antigas somem dele ou contam em dobro."""
    dados = tabela(contrato.contrato)
    existentes = banco.colunas(dados)
    if not existentes or not banco.consultar(f'SELECT 1 AS x FROM "{dados}" LIMIT 1'):
        return
    saida = (
        "Se só o título mudou no arquivo, mantenha o nome da coluna no contrato e ponha o título novo em apelidos. "
        "Se a regra mudou mesmo, dê outro nome ao contrato e carregue os arquivos nele. Nada foi gravado."
    )
    antiga = _chave_gravada(banco, contrato)
    nova = [coluna_fisica(contrato, n) for n in contrato.chave]
    if antiga is not None and set(antiga) != set(nova):
        era, agora = (" + ".join(c) or "nenhuma" for c in (antiga, nova))
        raise ContratoMudou(
            f"A chave do contrato mudou: era {era} e agora é {agora}. As linhas já gravadas sairiam do total ou "
            f"contariam em dobro. {saida}"
        )
    bases = []
    if contrato.conciliacao:
        bases.append(("valor", contrato.conciliacao.valor, "r.metrica = 'soma_centavos' AND r.valor <> 0"))
    if contrato.periodo:
        bases.append(("período", contrato.periodo.coluna, "r.periodo <> ''"))
    for papel, nome, tinha in bases:
        fisica = coluna_fisica(contrato, nome)
        vazia = (
            f'AND NOT EXISTS (SELECT 1 FROM "{dados}" d WHERE d._lote_id = l.id AND d."{fisica}" IS NOT NULL)'
            if fisica in existentes
            else ""
        )
        lotes = banco.consultar(
            "SELECT l.id FROM lote l JOIN registro_lote r ON r.lote_id = l.id "
            f"WHERE l.contrato = ? AND r.grupo = '' AND {tinha} {vazia} ORDER BY l.id LIMIT 1",
            (contrato.contrato,),
        )
        if lotes:
            raise ContratoMudou(
                f"A coluna de {papel} do contrato agora é '{nome}', que está vazia nas linhas já gravadas (lote "
                f"{lotes[0]['id']}). O total delas mudaria. {saida}"
            )


def _preparar_visao(banco: Banco, contrato: Contrato) -> None:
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
        iguais = " AND ".join(f"u.{c} = d.{c}" for c in chave)
        juncao = (
            f'JOIN (SELECT {", ".join(chave)}, MAX(_lote_id) AS ultimo FROM "{dados}" GROUP BY {", ".join(chave)}) u '
            f"ON {iguais} AND d._lote_id = u.ultimo "
            "WHERE NOT EXISTS (SELECT 1 FROM ausencia a WHERE a.lote_origem = d._lote_id AND a.linha = d._linha "
            "AND a.retirada = 1)"
        )
    definicao = f'SELECT {", ".join(colunas[c] for c in ordem)} FROM "{dados}" d {juncao}'
    anterior = banco.consultar("SELECT definicao FROM visao WHERE nome = ?", (nome,))
    _indexar(banco, contrato, chave)
    if anterior and anterior[0]["definicao"] == definicao:
        return
    banco.trocar_visao(nome, definicao)
    banco.executar("DELETE FROM visao WHERE nome = ?", (nome,))
    banco.executar("INSERT INTO visao (nome, definicao) VALUES (?, ?)", (nome, definicao))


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
