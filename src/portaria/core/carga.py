"""Grava um lote validado, inteiro ou nada. O mesmo arquivo nunca entra duas vezes."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import PureWindowsPath
from typing import Protocol

from .banco import Banco, ErroBanco
from .contrato import DINHEIRO, Contrato, esconder
from .validacao import Ocorrencia, Resultado

_SEPARADOR = "\x1f"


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


def _preparar_visao(banco: Banco, contrato: Contrato) -> None:
    """`atual_<contrato>`: para cada chave, a versão do lote mais recente. É o que o Power BI lê."""
    dados, nome = tabela(contrato.contrato), visao(contrato.contrato)
    colunas = ["d._lote_id", "d._linha"]
    for n, c in contrato.colunas.items():
        fisica = f'd."{coluna_fisica(contrato, n)}"'
        if c.tipo in DINHEIRO:
            reais = f"CAST({fisica} / 100.0 AS NUMERIC(20, 2))" if banco.postgres else f"{fisica} / 100.0"
            colunas += [fisica, f'{reais} AS "{n}"']
        elif c.tipo == "data" and banco.postgres:
            colunas.append(f'CAST({fisica} AS DATE) AS "{n}"')
        else:
            colunas.append(fisica)
    juncao = ""
    if contrato.chave:
        chave = [f'"{coluna_fisica(contrato, n)}"' for n in contrato.chave]
        banco.executar(
            f'CREATE INDEX IF NOT EXISTS "chave_{contrato.contrato}_{contrato.versao}" ON "{dados}" ({", ".join(chave)})'
        )
        iguais = " AND ".join(f"u.{c} = d.{c}" for c in chave)
        juncao = (
            f'JOIN (SELECT {", ".join(chave)}, MAX(_lote_id) AS ultimo FROM "{dados}" GROUP BY {", ".join(chave)}) u '
            f"ON {iguais} AND d._lote_id = u.ultimo "
            "WHERE NOT EXISTS (SELECT 1 FROM ausencia a WHERE a.lote_origem = d._lote_id AND a.linha = d._linha "
            "AND a.retirada = 1)"
        )
    definicao = f'SELECT {", ".join(colunas)} FROM "{dados}" d {juncao}'
    anterior = banco.consultar("SELECT definicao FROM visao WHERE nome = ?", (nome,))
    if anterior and anterior[0]["definicao"] == definicao:
        return
    banco.executar(f'DROP VIEW IF EXISTS "{nome}"')
    banco.executar(f'CREATE VIEW "{nome}" AS {definicao}')
    banco.executar("DELETE FROM visao WHERE nome = ?", (nome,))
    banco.executar("INSERT INTO visao (nome, definicao) VALUES (?, ?)", (nome, definicao))


def chaves_retidas(banco: Banco, lote_id: int) -> set[tuple[str, ...]]:
    linhas = banco.consultar("SELECT chave FROM chave_retida WHERE lote_id = ?", (lote_id,))
    return {tuple(x["chave"].split(_SEPARADOR)) for x in linhas}


def historico(banco: Banco, contrato: str | None = None, limite: int = 50) -> list[dict]:
    filtro, valores = ("WHERE contrato = ?", (contrato,)) if contrato else ("", ())
    return banco.consultar(f"SELECT * FROM lote {filtro} ORDER BY id DESC LIMIT ?", (*valores, limite))
