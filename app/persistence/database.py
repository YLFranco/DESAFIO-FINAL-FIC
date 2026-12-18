"""SQLite em arquivo, sessoes e migracoes numeradas sem apagar dados."""

from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
from math import isfinite
from pathlib import Path
import sqlite3

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from .models import SchemaMigration, utc_now


class DatabaseError(RuntimeError):
    """Configuracao ou estado da persistencia impede a operacao."""


class SchemaError(DatabaseError):
    """Banco nao inicializado, nao gerenciado ou incompatível."""


class DatabaseBusy(DatabaseError):
    """Outra transacao manteve o banco ocupado alem do prazo configurado."""


@contextmanager
def _translate_sqlite_busy():
    try:
        yield
    except OperationalError as error:
        code = getattr(error.orig, "sqlite_errorcode", None)
        if isinstance(code, int) and code & 255 in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            raise DatabaseBusy("Banco ocupado; tente novamente com a mesma chave de idempotencia") from error
        raise


@dataclass(frozen=True)
class Migration:
    version: int
    checksum: str
    apply: object


def _sql_migration(version, filename):
    # Normaliza CRLF para LF; o checksum e identico no Windows e no Linux.
    content = files("app.persistence").joinpath("migrations", filename).read_text(encoding="utf-8")
    content = content.replace("\r\n", "\n")

    def apply(connection):
        statement = ""
        for line in content.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                connection.exec_driver_sql(statement)
                statement = ""
        if statement.strip():
            raise SchemaError("Migracao SQL incompleta")

    return Migration(version, sha256(content.encode("utf-8")).hexdigest(), apply)


# SQL congelado: nunca alterar uma migracao ja aplicada. Criar uma nova versao.
# Nao usar executescript: ele pode encerrar a transacao DDL antecipadamente.
MIGRATIONS = (
    _sql_migration(1, "001_initial.sql"),
    _sql_migration(2, "002_event_index.sql"),
    _sql_migration(3, "003_auth.sql"),
)
LATEST_SCHEMA_VERSION = MIGRATIONS[-1].version

# A assinatura esperada vem do SQL imutavel, inclusive se um teste substituir
# somente a funcao de aplicacao para simular uma migracao interrompida.
_SCHEMA_MIGRATIONS = MIGRATIONS


def _normalized_schema_sql(value):
    """Normaliza espacos fora dos literais, preservando valores e maiusculas."""
    if value is None:
        return None
    result, quote, spacing = [], None, False
    index = 0
    while index < len(value):
        character = value[index]
        if quote is not None:
            result.append(character)
            if character == quote:
                if index + 1 < len(value) and value[index + 1] == quote:
                    result.append(value[index + 1])
                    index += 1
                else:
                    quote = None
        elif character.isspace():
            spacing = bool(result)
        else:
            if spacing:
                result.append(" ")
                spacing = False
            result.append(character)
            if character in {"'", '"', "`", "["}:
                quote = "]" if character == "[" else character
        index += 1
    return "".join(result)


def _schema_signature(connection):
    rows = connection.exec_driver_sql(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE substr(name, 1, 7) <> 'sqlite_' ORDER BY type, name, tbl_name"
    ).all()
    return tuple((kind, name, table, _normalized_schema_sql(sql))
                 for kind, name, table, sql in rows)


@lru_cache(maxsize=LATEST_SCHEMA_VERSION)
def _expected_schema_signature(version):
    """Reconstroi somente DDL em banco descartavel; nunca consulta dados reais."""
    engine = create_engine("sqlite://")
    try:
        with engine.connect() as connection:
            for migration in _SCHEMA_MIGRATIONS:
                if migration.version <= version:
                    migration.apply(connection)
            return _schema_signature(connection)
    finally:
        engine.dispose()


class Database:
    def __init__(self, path: Path, timeout: float = 10):
        if isinstance(timeout, bool) or not isinstance(timeout, (float, int)) or not isfinite(timeout) or not 0 < timeout <= 60:
            raise DatabaseError("Timeout deve estar entre zero e 60 segundos")
        self.path = Path(path).resolve()
        if self.path.exists() and not self.path.is_file():
            raise DatabaseError("O caminho SQLite deve apontar para um arquivo")
        self.timeout = float(timeout)
        self.engine = create_engine(
            URL.create("sqlite", database=str(self.path)),
            connect_args={"timeout": self.timeout, "check_same_thread": False},
        )

        @event.listens_for(self.engine, "connect")
        def sqlite_configuration(dbapi_connection, connection_record):
            # Desliga o BEGIN implicito do driver e usa transacoes DDL explicitas.
            dbapi_connection.isolation_level = None
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys = ON")
                cursor.execute(f"PRAGMA busy_timeout = {int(self.timeout * 1000)}")
            finally:
                cursor.close()

        @event.listens_for(self.engine, "begin")
        def sqlite_begin(connection):
            command = "BEGIN IMMEDIATE" if connection.get_execution_options().get("write") else "BEGIN"
            connection.exec_driver_sql(command)

    def _schema_version(self, connection):
        signature = _schema_signature(connection)
        if not signature:
            return 0
        tables = {name for kind, name, table, sql in signature if kind == "table"}
        if SchemaMigration.__tablename__ not in tables:
            raise SchemaError("Banco existente nao gerenciado; migracao manual revisada e necessaria")
        history_table = tuple(row for row in signature if row[1] == SchemaMigration.__tablename__)
        expected_history = tuple(row for row in _expected_schema_signature(1)
                                 if row[1] == SchemaMigration.__tablename__)
        if history_table != expected_history:
            raise SchemaError("Estrutura do historico de migracoes divergente; banco nao sera alterado")
        rows = connection.execute(select(SchemaMigration.versao, SchemaMigration.checksum).order_by(SchemaMigration.versao)).all()
        if not rows:
            raise SchemaError("Historico de migracoes vazio em banco existente")
        expected = {migration.version: migration.checksum for migration in MIGRATIONS}
        versions = [row.versao for row in rows]
        if versions[-1] > LATEST_SCHEMA_VERSION or versions != list(range(1, versions[-1] + 1)):
            raise SchemaError("Versao de esquema futura ou historico de migracoes inconsistente")
        for row in rows:
            if row.checksum != expected.get(row.versao):
                raise SchemaError("Checksum de migracao divergente; banco nao sera alterado")
        if signature != _expected_schema_signature(versions[-1]):
            raise SchemaError("Estrutura do esquema divergente; banco nao sera alterado")
        return versions[-1]

    def _require_current_schema(self, connection):
        current = self._schema_version(connection)
        if current != LATEST_SCHEMA_VERSION:
            raise SchemaError(f"Esquema {current}; executar migrate para a versao {LATEST_SCHEMA_VERSION}")

    def schema_version(self):
        if not self.path.is_file():
            return 0
        with _translate_sqlite_busy(), self.engine.connect() as connection:
            return self._schema_version(connection)

    def migrate(self, target_version: int | None = None):
        target = LATEST_SCHEMA_VERSION if target_version is None else target_version
        if isinstance(target, bool) or not isinstance(target, int) or not 1 <= target <= LATEST_SCHEMA_VERSION:
            raise SchemaError("Versao de destino invalida ou futura")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _translate_sqlite_busy(), self.engine.connect().execution_options(write=True) as connection:
            with connection.begin():
                current = self._schema_version(connection)
                if current > target:
                    raise SchemaError("Downgrade nao permitido; restauracao exige procedimento proprio")
                for migration in MIGRATIONS:
                    if current < migration.version <= target:
                        migration.apply(connection)
                        connection.execute(SchemaMigration.__table__.insert().values(
                            versao=migration.version, checksum=migration.checksum, aplicada_em=utc_now(),
                        ))
                if self._schema_version(connection) != target:
                    raise SchemaError("Migracao nao produziu a estrutura esperada")
                return target

    @contextmanager
    def transaction(self):
        if not self.path.is_file():
            raise SchemaError("Banco nao inicializado; executar migrate explicitamente")
        with _translate_sqlite_busy(), Session(self.engine, expire_on_commit=False) as session:
            try:
                connection = session.connection(execution_options={"write": True})
                self._require_current_schema(connection)
                yield session
                session.commit()
            except BaseException:
                session.rollback()
                raise

    @contextmanager
    def session(self):
        if not self.path.is_file():
            raise SchemaError("Banco nao inicializado; executar migrate explicitamente")
        with _translate_sqlite_busy(), Session(self.engine, expire_on_commit=False) as session:
            try:
                self._require_current_schema(session.connection())
                yield session
            finally:
                # Leituras nao persistem mudancas acidentais do chamador.
                session.rollback()

    def close(self):
        self.engine.dispose()
