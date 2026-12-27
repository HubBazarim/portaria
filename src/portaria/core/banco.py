"""Conexão única para SQLite e PostgreSQL, com transação explícita."""

import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS lote (
  id {id},
  contrato TEXT NOT NULL,
  versao INTEGER NOT NULL,
  remetente TEXT NOT NULL,
  arquivo TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  recebido_em TEXT NOT NULL,
  linhas_recebidas INTEGER NOT NULL,
  aceitas INTEGER NOT NULL,
  quarentena INTEGER NOT NULL,
  valor_retido BIGINT,
  repeticao INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL CHECK (status IN ('ACEITO', 'COM_QUARENTENA', 'REJEITADO')),
  CHECK (linhas_recebidas = aceitas + quarentena)
);
CREATE UNIQUE INDEX IF NOT EXISTS lote_unico ON lote (contrato, sha256, repeticao) WHERE status <> 'REJEITADO';
CREATE TABLE IF NOT EXISTS quarentena (
  lote_id BIGINT NOT NULL REFERENCES lote (id),
  linha INTEGER, coluna TEXT NOT NULL, regra TEXT NOT NULL, valor TEXT NOT NULL, mensagem TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS quarentena_lote ON quarentena (lote_id);
CREATE TABLE IF NOT EXISTS aviso (
  lote_id BIGINT NOT NULL REFERENCES lote (id),
  linha INTEGER, coluna TEXT NOT NULL, regra TEXT NOT NULL, valor TEXT NOT NULL, mensagem TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS aviso_lote ON aviso (lote_id);
CREATE TABLE IF NOT EXISTS registro_lote (
  lote_id BIGINT NOT NULL REFERENCES lote (id),
  periodo TEXT NOT NULL, grupo TEXT NOT NULL, metrica TEXT NOT NULL, valor BIGINT NOT NULL,
  PRIMARY KEY (lote_id, periodo, grupo, metrica)
);
CREATE TABLE IF NOT EXISTS fechamento (
  id {id},
  contrato TEXT NOT NULL, periodo TEXT NOT NULL, fechado_em TEXT NOT NULL, ativo INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS fechamento_um_ativo ON fechamento (contrato, periodo) WHERE ativo = 1;
CREATE TABLE IF NOT EXISTS fechamento_valor (
  fechamento_id BIGINT NOT NULL REFERENCES fechamento (id),
  grupo TEXT NOT NULL, metrica TEXT NOT NULL, valor BIGINT NOT NULL,
  PRIMARY KEY (fechamento_id, grupo, metrica)
);
CREATE TABLE IF NOT EXISTS alerta (
  lote_id BIGINT NOT NULL REFERENCES lote (id),
  periodo TEXT NOT NULL, grupo TEXT NOT NULL, metrica TEXT NOT NULL,
  fechado BIGINT NOT NULL, antes BIGINT NOT NULL, depois BIGINT NOT NULL,
  PRIMARY KEY (lote_id, periodo, grupo, metrica)
);
CREATE TABLE IF NOT EXISTS ausencia (
  lote_id BIGINT NOT NULL REFERENCES lote (id), lote_origem BIGINT NOT NULL REFERENCES lote (id),
  linha INTEGER NOT NULL, periodo TEXT NOT NULL, chave TEXT NOT NULL, valor BIGINT,
  retirada INTEGER NOT NULL, decidido_em TEXT,
  PRIMARY KEY (lote_id, lote_origem, linha)
);
CREATE INDEX IF NOT EXISTS ausencia_linha ON ausencia (lote_origem, linha);
CREATE TABLE IF NOT EXISTS sugestao (
  id {id},
  contrato TEXT NOT NULL, origem TEXT NOT NULL, mestre TEXT NOT NULL, regra TEXT NOT NULL, nota INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pendente', 'aprovada', 'recusada')), criada_em TEXT NOT NULL,
  UNIQUE (contrato, origem, mestre)
);
CREATE TABLE IF NOT EXISTS de_para (
  id {id},
  contrato TEXT NOT NULL, chave_origem TEXT NOT NULL, chave_mestre TEXT NOT NULL, regra TEXT NOT NULL,
  decidido_por TEXT NOT NULL, decidido_em TEXT NOT NULL, ativo INTEGER NOT NULL,
  sugestao_id BIGINT REFERENCES sugestao (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS de_para_um_ativo ON de_para (contrato, chave_origem) WHERE ativo = 1;
CREATE TABLE IF NOT EXISTS chave_final (
  contrato TEXT NOT NULL, chave_origem TEXT NOT NULL, chave_mestre TEXT NOT NULL,
  PRIMARY KEY (contrato, chave_origem)
);
CREATE TABLE IF NOT EXISTS visao (nome TEXT PRIMARY KEY, definicao TEXT NOT NULL);
"""


class ErroBanco(Exception):
    """Banco inacessível ou incompatível com o contrato."""


class Banco:
    """Uma conexão. Use como contexto: `with Banco(destino) as banco:`."""

    def __init__(self, destino: str, *, somente_leitura: bool = False):
        self.postgres = destino.startswith(("postgresql://", "postgres://"))
        self._con = self._postgres(destino) if self.postgres else self._sqlite(destino, somente_leitura)
        if self.postgres and somente_leitura:
            self._con.execute("SET default_transaction_read_only = on")
        if not somente_leitura:
            tipo_id = (
                "BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY"
                if self.postgres
                else "INTEGER PRIMARY KEY AUTOINCREMENT"
            )
            with self.transacao():
                if self.postgres:  # dois processos criando o esquema ao mesmo tempo entram em fila
                    self.executar("SELECT pg_advisory_xact_lock(20261227)")
                self._atualizar()
                for comando in _ESQUEMA.format(id=tipo_id).split(";\n"):
                    if comando.strip():
                        self.executar(comando)

    def _atualizar(self) -> None:
        """Banco criado por uma versão antiga ganha as colunas novas, sem perder nada."""
        existentes = self.colunas("lote")
        if existentes and "valor_retido" not in existentes:
            self.executar("ALTER TABLE lote ADD COLUMN valor_retido BIGINT")
        if existentes and "repeticao" not in existentes:
            self.executar("ALTER TABLE lote ADD COLUMN repeticao INTEGER NOT NULL DEFAULT 0")
            self.executar("DROP INDEX IF EXISTS lote_sem_repetir")

    @staticmethod
    def _sqlite(destino: str, somente_leitura: bool):
        caminho = Path(destino).absolute()
        try:
            if somente_leitura:
                con = sqlite3.connect(
                    f"{caminho.as_uri()}?mode=ro", uri=True, isolation_level=None, timeout=15
                )
            else:
                caminho.parent.mkdir(parents=True, exist_ok=True)
                con = sqlite3.connect(caminho, isolation_level=None, timeout=15)
                con.execute("PRAGMA user_version")
        except (sqlite3.OperationalError, OSError) as erro:
            raise ErroBanco(
                f"Não consegui abrir o banco em {caminho}. Se a pasta fica em Documentos, o Acesso Controlado "
                "a Pastas do Windows pode ter barrado o Python: aponte PORTARIA_DB para outra pasta."
            ) from erro
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    @staticmethod
    def _postgres(destino: str):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as erro:
            raise ErroBanco(
                'Falta o driver do PostgreSQL. Instale com: pip install -e ".[postgres]"'
            ) from erro
        try:
            return psycopg.connect(destino, autocommit=True, row_factory=dict_row, connect_timeout=10)
        except psycopg.OperationalError:
            # A mensagem original pode trazer usuário e servidor; não vai para a tela.
            raise ErroBanco(
                "Não consegui conectar ao PostgreSQL. Confira PORTARIA_DB e se ele está no ar."
            ) from None

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.postgres else sql

    def executar(self, sql: str, valores: Iterable = ()):
        return self._con.execute(self._sql(sql), tuple(valores))

    def varios(self, sql: str, linhas: Iterable[tuple]) -> None:
        self._con.cursor().executemany(self._sql(sql), linhas)

    def consultar(self, sql: str, valores: Iterable = ()) -> list[dict]:
        return [dict(linha) for linha in self.executar(sql, valores).fetchall()]

    def colunas(self, tabela: str) -> dict[str, str]:
        """Colunas e tipos de uma tabela; vazio se ela não existe."""
        if self.postgres:
            linhas = self.consultar(
                "SELECT column_name AS name, data_type AS type FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = ?",
                (tabela,),
            )
        else:
            linhas = self.consultar("SELECT name, type FROM pragma_table_info(?)", (tabela,))
        return {linha["name"]: linha["type"].upper() for linha in linhas}

    @contextmanager
    def transacao(self) -> Iterator[None]:
        """Tudo ou nada."""
        self._con.execute("BEGIN" if self.postgres else "BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._con.execute("ROLLBACK")
            raise
        self._con.execute("COMMIT")

    def fechar(self) -> None:
        self._con.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.fechar()
