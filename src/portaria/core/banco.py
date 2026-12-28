"""Conexão única para SQLite e PostgreSQL, com transação explícita."""

import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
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
  fechado BIGINT NOT NULL, antes BIGINT NOT NULL, depois BIGINT NOT NULL, fechamento_id BIGINT,
  PRIMARY KEY (lote_id, periodo, grupo, metrica)
);
CREATE TABLE IF NOT EXISTS ausencia (
  lote_id BIGINT NOT NULL REFERENCES lote (id), lote_origem BIGINT NOT NULL REFERENCES lote (id),
  linha INTEGER NOT NULL, periodo TEXT NOT NULL, chave TEXT NOT NULL, valor BIGINT,
  retirada INTEGER NOT NULL, decidido_em TEXT, voltou_em BIGINT, veio_em TEXT, erro_em TEXT,
  PRIMARY KEY (lote_id, lote_origem, linha)
);
CREATE TABLE IF NOT EXISTS chave_retida (
  lote_id BIGINT NOT NULL REFERENCES lote (id), chave TEXT NOT NULL, PRIMARY KEY (lote_id, chave)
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
  sugestao_id BIGINT REFERENCES sugestao (id), separa INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS de_para_par_ativo ON de_para (contrato, chave_origem, chave_mestre) WHERE ativo = 1;
CREATE TABLE IF NOT EXISTS chave_final (
  contrato TEXT NOT NULL, chave_origem TEXT NOT NULL, chave_mestre TEXT NOT NULL,
  PRIMARY KEY (contrato, chave_origem)
);
CREATE TABLE IF NOT EXISTS visao (nome TEXT PRIMARY KEY, definicao TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS base_total (contrato TEXT PRIMARY KEY, base TEXT NOT NULL);
"""


# Tudo o que se perde ao apagar uma visão no PostgreSQL, já em forma de comando: permissões da visão e de cada
# coluna, com o direito de repassar, e os comentários.
_REPOR = """
WITH v AS (SELECT oid, relname, relacl, relowner FROM pg_class WHERE oid = to_regclass(quote_ident(?))),
acessos AS (
  SELECT NULL::text AS coluna, a.* FROM v, aclexplode(v.relacl) a
  UNION ALL
  SELECT t.attname::text, a.* FROM v JOIN pg_attribute t ON t.attrelid = v.oid, aclexplode(t.attacl) a
)
SELECT coluna, format('GRANT %%s%%s ON %%I TO %%s%%s', a.privilege_type, COALESCE('(' || quote_ident(coluna) || ')', ''),
  v.relname, CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE quote_ident(pg_get_userbyid(a.grantee)) END,
  CASE WHEN a.is_grantable THEN ' WITH GRANT OPTION' ELSE '' END) AS comando
FROM v, acessos a WHERE a.grantee <> v.relowner
UNION ALL
SELECT t.attname::text, CASE WHEN t.attname IS NULL THEN format('COMMENT ON VIEW %%I IS %%L', v.relname, d.description)
  ELSE format('COMMENT ON COLUMN %%I.%%I IS %%L', v.relname, t.attname, d.description) END
FROM v JOIN pg_description d ON d.objoid = v.oid AND d.classoid = 'pg_class'::regclass
LEFT JOIN pg_attribute t ON t.attrelid = v.oid AND t.attnum = d.objsubid AND d.objsubid > 0
"""


class ErroBanco(Exception):
    """Banco inacessível ou incompatível com o contrato."""


def _caiu(erro: Exception) -> bool:
    import psycopg

    return isinstance(erro, psycopg.OperationalError)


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
        for nome, coluna in (
            ("ausencia", "voltou_em BIGINT"),
            ("ausencia", "veio_em TEXT"),
            ("ausencia", "erro_em TEXT"),
            ("alerta", "fechamento_id BIGINT"),
            ("de_para", "separa INTEGER NOT NULL DEFAULT 1"),
        ):
            if (existentes := self.colunas(nome)) and coluna.split()[0] not in existentes:
                self.executar(f"ALTER TABLE {nome} ADD COLUMN {coluna}")
        if self._tem_indice(
            "de_para_um_ativo"
        ):  # até a v1.4 ficavam as raízes do momento, e não o par decidido
            self.executar("DROP INDEX de_para_um_ativo")
            for coluna, original in (("chave_origem", "origem"), ("chave_mestre", "mestre")):
                self.executar(
                    f"UPDATE de_para SET {coluna} = (SELECT s.{original} FROM sugestao s "
                    "WHERE s.id = de_para.sugestao_id) WHERE sugestao_id IS NOT NULL"
                )

    def _tem_indice(self, nome: str) -> bool:
        if self.postgres:
            return self.consultar("SELECT to_regclass(?) IS NOT NULL AS tem", (nome,))[0]["tem"]
        return bool(
            self.consultar("SELECT 1 AS x FROM sqlite_master WHERE type = 'index' AND name = ?", (nome,))
        )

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
        except (sqlite3.DatabaseError, OSError) as erro:
            if "not a database" in str(erro):
                raise ErroBanco(f"{caminho} não é um banco da Portaria. Confira PORTARIA_DB.") from erro
            raise ErroBanco(
                f"Não consegui abrir o banco em {caminho}. Se a pasta fica em Documentos, o Acesso Controlado "
                "a Pastas do Windows pode ter barrado o Python: aponte PORTARIA_DB para outra pasta."
            ) from erro
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        # Sem isto, "coluna_que_nao_existe" vira texto em vez de erro, e a conta sai errada em silêncio.
        for opcao in (sqlite3.SQLITE_DBCONFIG_DQS_DML, sqlite3.SQLITE_DBCONFIG_DQS_DDL):
            con.setconfig(opcao, False)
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
        with self._traduzir():
            return self._con.execute(self._sql(sql), tuple(valores))

    def varios(self, sql: str, linhas: Iterable[tuple]) -> None:
        with self._traduzir():
            self._con.cursor().executemany(self._sql(sql), linhas)

    @contextmanager
    def _traduzir(self) -> Iterator[None]:
        """Banco ocupado, disco cheio ou conexão perdida viram ErroBanco. Erro de programação segue como está."""
        try:
            yield
        except sqlite3.OperationalError as erro:
            if "locked" in str(erro) or "busy" in str(erro):
                raise ErroBanco(
                    "O banco está ocupado por outro programa. Tente de novo em instantes."
                ) from erro
            if "readonly" in str(erro):
                raise ErroBanco("O banco está aberto só para leitura (read-only).") from erro
            if any(x in str(erro) for x in ("disk", "unable to open")):
                raise ErroBanco(
                    "O banco não conseguiu gravar. Confira o espaço em disco e a permissão."
                ) from erro
            raise
        except Exception as erro:
            if self.postgres and _caiu(erro):
                raise ErroBanco("O PostgreSQL interrompeu a operação. Confira se ele está no ar.") from None
            raise

    def consultar(self, sql: str, valores: Iterable = ()) -> list[dict]:
        return [dict(linha) for linha in self.executar(sql, valores).fetchall()]

    def colunas(self, tabela: str) -> dict[str, str]:
        """Colunas e tipos de uma tabela; vazio se ela não existe."""
        if self.postgres:
            linhas = self.consultar(
                "SELECT column_name AS name, data_type AS type FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = ? ORDER BY ordinal_position",
                (tabela,),
            )
        else:
            linhas = self.consultar("SELECT name, type FROM pragma_table_info(?)", (tabela,))
        return {linha["name"]: linha["type"].upper() for linha in linhas}

    def indices(self, tabela: str) -> set[str]:
        sql = (
            "SELECT indexname AS name FROM pg_indexes WHERE schemaname = current_schema() AND tablename = ?"
            if self.postgres
            else "SELECT name FROM pragma_index_list(?)"
        )
        return {linha["name"] for linha in self.consultar(sql, (tabela,))}

    def contar_de_novo(self, tabela: str) -> None:
        """Depois de gravar muitas linhas. Sem isto, o PostgreSQL supõe que o lote novo tem uma linha só, e a
        conferência que leva um segundo passa a levar minutos. O SQLite não precisa."""
        if self.postgres:
            self.executar(f'ANALYZE "{tabela}"')

    def trocar_visao(self, nome: str, consulta: str) -> None:
        """Troca a visão sem atrapalhar quem já a lê: permissões e visões montadas em cima dela continuam."""
        if not self.postgres:
            self.executar(f'DROP VIEW IF EXISTS "{nome}"')
            self.executar(f'CREATE VIEW "{nome}" AS {consulta}')
            return
        from psycopg import errors

        self.executar("SAVEPOINT visao")
        try:
            self.executar(f'CREATE OR REPLACE VIEW "{nome}" AS {consulta}')
        except errors.InvalidTableDefinition:  # o contrato tirou uma coluna ou mudou o tipo dela
            self.executar("ROLLBACK TO SAVEPOINT visao")
            repor = self.consultar(_REPOR, (nome,))
            try:
                self.executar(f'DROP VIEW "{nome}"')
            except errors.DependentObjectsStillExist:
                raise ErroBanco(
                    f"O contrato tirou ou mudou uma coluna de {nome}, e outra visão do banco usa {nome}. "
                    "Apague essa outra visão, carregue de novo e recrie."
                ) from None
            self.executar(f'CREATE VIEW "{nome}" AS {consulta}')
            restaram = self.colunas(nome)
            for x in repor:
                if x["coluna"] is None or x["coluna"] in restaram:
                    with self._traduzir():  # sem parâmetros: um % no comentário é só um %
                        self._con.execute(x["comando"])

    @contextmanager
    def transacao(self, fila: str = "") -> Iterator[None]:
        """Tudo ou nada. Com `fila`, uma de cada vez por contrato: o SQLite já é assim, o PostgreSQL não."""
        self.executar("BEGIN" if self.postgres else "BEGIN IMMEDIATE")
        try:
            if self.postgres and fila:
                self.executar("SELECT pg_advisory_xact_lock(hashtext(?))", (fila,))
            yield
        except BaseException:
            with suppress(Exception):  # a conexão pode ter caído; o erro que importa é o primeiro
                self._con.execute("ROLLBACK")
            raise
        self.executar("COMMIT")

    def fechar(self) -> None:
        self._con.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.fechar()
