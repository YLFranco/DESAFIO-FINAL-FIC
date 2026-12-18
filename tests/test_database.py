"""Integridade real SQLite, transacoes e evolucao de esquema da API05."""

from dataclasses import replace
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError, OperationalError, StatementError

from app.contracts.v1.enums import Categoria, FormatoEntrada, Perfil, Situacao, Vinculo
from app.persistence import database as database_module
from app.persistence.database import Database, DatabaseBusy, DatabaseError, SchemaError, LATEST_SCHEMA_VERSION
from app.persistence.models import (
    Anexo, Base, Evento, Extracao, PapelUsuario, RevisaoIndividual, SchemaMigration,
    Solicitacao, Usuario, VersaoIndividual, VinculoUsuario,
)


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name) / "operacional.sqlite"
        self.database = Database(self.path, timeout=0.1)

    def tearDown(self):
        self.database.close()
        self.temporary.cleanup()

    def seed_request(self, session, *, number=1, key=None):
        if session.get(Usuario, "titular") is None:
            session.add(Usuario(id="titular", nome="Pessoa ficticia"))
            session.flush()
            session.add(VinculoUsuario(titular_id="titular", solicitante_id="titular",
                                      vinculo=Vinculo.ESTUDANTE_MAIOR, verificado=True))
            session.flush()
        request = Solicitacao(protocolo=f"LAB-EDU-{number:04d}", numero=number,
                              titular_id="titular", solicitante_id="titular", vinculo=Vinculo.ESTUDANTE_MAIOR,
                              categoria=Categoria.SED04, ano_letivo=None, mensagem="Teste ficticio",
                              chave_idempotencia=key or f"reenvio-{number}", situacao=Situacao.RECEBIDA)
        session.add(request)
        session.flush()
        return request

    def test_constructor_does_not_initialize_and_operations_require_migration(self):
        self.assertFalse(self.path.exists())
        for method in (self.database.transaction, self.database.session):
            with self.assertRaises(SchemaError), method():
                pass
        self.assertFalse(self.path.exists())

    def test_migrate_empty_database_and_repeat_preserves_rows(self):
        self.assertEqual(self.database.migrate(), LATEST_SCHEMA_VERSION)
        with self.database.transaction() as session:
            session.add(Usuario(id="persistente", nome="Nome ficticio"))
        self.assertEqual(self.database.migrate(), LATEST_SCHEMA_VERSION)
        with self.database.session() as session:
            self.assertEqual(session.get(Usuario, "persistente").nome, "Nome ficticio")
            self.assertEqual(session.scalar(select(func.count()).select_from(SchemaMigration)), LATEST_SCHEMA_VERSION)
        names = inspect(self.database.engine).get_table_names()
        self.assertEqual(set(names), set(Base.metadata.tables))
        self.assertFalse(any("fonte" in name or "acervo" in name for name in names))

    def test_upgrade_one_to_two_preserves_existing_data(self):
        self.database.migrate(target_version=1)
        with self.database.engine.begin() as connection:
            connection.execute(Usuario.__table__.insert().values(id="anterior", nome="Dado anterior"))
        self.assertNotIn("ix_eventos_protocolo_instante", {
            item["name"] for item in inspect(self.database.engine).get_indexes("eventos")
        })
        with self.assertRaises(SchemaError), self.database.session():
            pass
        self.database.migrate()
        with self.database.session() as session:
            self.assertEqual(session.get(Usuario, "anterior").nome, "Dado anterior")
        self.assertIn("ix_eventos_protocolo_instante", {
            item["name"] for item in inspect(self.database.engine).get_indexes("eventos")
        })

    def test_migration_failure_rolls_back_ddl_and_history_atomically(self):
        self.database.migrate(1)
        with self.database.engine.begin() as connection:
            connection.execute(Usuario.__table__.insert().values(id="seguro", nome="Preservado"))

        def failing_migration(connection):
            connection.exec_driver_sql("CREATE TABLE tabela_transitoria (id INTEGER PRIMARY KEY)")
            connection.exec_driver_sql("CREATE INDEX ix_eventos_protocolo_instante ON eventos (protocolo, instante)")
            raise RuntimeError("Falha injetada depois do DDL")

        migrations = database_module.MIGRATIONS
        with patch.object(database_module, "MIGRATIONS", (migrations[0], replace(migrations[1], apply=failing_migration))):
            with self.assertRaisesRegex(RuntimeError, "Falha injetada"):
                self.database.migrate()
        self.assertNotIn("tabela_transitoria", inspect(self.database.engine).get_table_names())
        self.assertEqual(inspect(self.database.engine).get_indexes("eventos"), [])
        with self.database.engine.connect() as connection:
            self.assertEqual(connection.scalar(select(func.count()).select_from(SchemaMigration)), 1)
            self.assertEqual(connection.scalar(select(Usuario.nome).where(Usuario.id == "seguro")), "Preservado")
        self.database.migrate()

    def test_unmanaged_database_is_not_adopted_or_modified(self):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("CREATE TABLE legado (valor TEXT)")
            connection.execute("INSERT INTO legado VALUES ('preservar')")
        with self.assertRaisesRegex(SchemaError, "nao gerenciado"):
            self.database.migrate()
        with closing(sqlite3.connect(self.path)) as connection, connection:
            self.assertEqual(connection.execute("SELECT valor FROM legado").fetchall(), [("preservar",)])
            self.assertEqual(connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [("legado",)])

    def test_view_without_managed_tables_is_not_treated_as_an_empty_database(self):
        with self.database.engine.begin() as connection:
            connection.exec_driver_sql("CREATE VIEW legado AS SELECT 'preservar' AS valor")
        for operation in (self.database.schema_version, self.database.migrate):
            with self.assertRaisesRegex(SchemaError, "nao gerenciado"):
                operation()
        with self.database.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("SELECT valor FROM legado").scalar(), "preservar")
            self.assertEqual(connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).all(), [])

    def test_managed_history_does_not_hide_schema_changes_or_repair_them(self):
        changes = {
            "table": ("DROP TABLE entregas_individuais",),
            "column": ("ALTER TABLE usuarios DROP COLUMN criado_em",),
            "missing_index": ("DROP INDEX ix_eventos_protocolo_instante",),
            "extra_index": ("CREATE INDEX indice_manual ON usuarios (nome)",),
            "view": ("CREATE VIEW visao_manual AS SELECT nome FROM usuarios",),
            "trigger": (
                "CREATE TRIGGER gatilho_manual AFTER INSERT ON usuarios "
                "BEGIN UPDATE usuarios SET nome = nome WHERE id = NEW.id; END",
            ),
            "checks": (
                "DROP TABLE contadores_protocolo",
                "CREATE TABLE contadores_protocolo (nome VARCHAR(128) PRIMARY KEY, valor INTEGER NOT NULL)",
            ),
            "history_column": ("ALTER TABLE schema_migrations ADD COLUMN coluna_manual INTEGER",),
        }
        for label, statements in changes.items():
            with self.subTest(change=label):
                database = Database(Path(self.temporary.name) / f"{label}.sqlite")
                try:
                    database.migrate()
                    with database.transaction() as session:
                        session.add(Usuario(id="seguro", nome="Dado preservado"))
                    with database.engine.begin() as connection:
                        for statement in statements:
                            connection.exec_driver_sql(statement)
                    with database.engine.connect() as connection:
                        before = connection.exec_driver_sql(
                            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
                        ).all()
                    for operation in (database.schema_version, database.migrate):
                        with self.assertRaisesRegex(SchemaError, "divergente"):
                            operation()
                    for context in (database.session, database.transaction):
                        with self.assertRaisesRegex(SchemaError, "divergente"), context():
                            pass
                    with database.engine.connect() as connection:
                        self.assertEqual(connection.exec_driver_sql(
                            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
                        ).all(), before)
                        self.assertEqual(connection.exec_driver_sql(
                            "SELECT nome FROM usuarios WHERE id='seguro'"
                        ).scalar(), "Dado preservado")
                        self.assertEqual(connection.exec_driver_sql(
                            "SELECT versao FROM schema_migrations ORDER BY versao"
                        ).scalars().all(), list(range(1, LATEST_SCHEMA_VERSION + 1)))
                finally:
                    database.close()

    def test_migration_that_omits_its_ddl_is_rejected_and_rolled_back(self):
        self.database.migrate(1)
        with self.database.engine.begin() as connection:
            connection.execute(Usuario.__table__.insert().values(id="seguro", nome="Preservado"))
        migrations = database_module.MIGRATIONS
        with patch.object(database_module, "MIGRATIONS", (migrations[0], replace(migrations[1], apply=lambda conn: None))):
            with self.assertRaisesRegex(SchemaError, "divergente"):
                self.database.migrate()
        self.assertEqual(self.database.schema_version(), 1)
        with self.database.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql(
                "SELECT versao FROM schema_migrations ORDER BY versao"
            ).scalars().all(), [1])
            self.assertEqual(connection.scalar(select(Usuario.nome).where(Usuario.id == "seguro")), "Preservado")
        self.database.migrate()
        self.assertEqual(self.database.schema_version(), LATEST_SCHEMA_VERSION)

    def test_schema_sql_normalization_preserves_case_and_quoted_values(self):
        normalize = database_module._normalized_schema_sql
        self.assertEqual(normalize("CREATE  TABLE\nexemplo (valor TEXT)"),
                         normalize("CREATE TABLE exemplo (valor TEXT)"))
        self.assertNotEqual(normalize("CHECK (valor = 'PENDENTE')"),
                            normalize("CHECK (valor = 'pendente')"))
        self.assertNotEqual(normalize("CHECK (valor = 'dois  espacos')"),
                            normalize("CHECK (valor = 'dois espacos')"))

    def test_downgrade_future_schema_and_checksum_divergence_are_rejected(self):
        self.database.migrate()
        with self.assertRaisesRegex(SchemaError, "Downgrade"):
            self.database.migrate(1)
        with self.database.engine.begin() as connection:
            connection.execute(SchemaMigration.__table__.update().where(SchemaMigration.versao == 1).values(checksum="0" * 64))
        with self.assertRaisesRegex(SchemaError, "Checksum"):
            self.database.migrate()
        with self.database.engine.begin() as connection:
            connection.execute(SchemaMigration.__table__.update().where(SchemaMigration.versao == 1).values(
                checksum=database_module.MIGRATIONS[0].checksum))
            connection.execute(SchemaMigration.__table__.insert().values(versao=LATEST_SCHEMA_VERSION + 1, checksum="a" * 64))
        with self.assertRaisesRegex(SchemaError, "futura"):
            self.database.migrate()
        with self.assertRaises(SchemaError), self.database.transaction():
            pass

    def test_partial_operation_rolls_back_and_reopening_retains_committed_data(self):
        self.database.migrate()
        with self.assertRaisesRegex(RuntimeError, "interrompida"):
            with self.database.transaction() as session:
                self.seed_request(session)
                session.add(Evento(protocolo="LAB-EDU-0001", ator_id="titular", tipo="entrada", detalhes={}))
                session.flush()
                raise RuntimeError("Operacao interrompida")
        with self.database.session() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Usuario)), 0)
            self.assertEqual(session.scalar(select(func.count()).select_from(Solicitacao)), 0)
            self.assertEqual(session.scalar(select(func.count()).select_from(Evento)), 0)
        with self.database.transaction() as session:
            self.seed_request(session)
        self.database.close()
        self.database = Database(self.path)
        with self.database.session() as session:
            self.assertEqual(session.get(Solicitacao, "LAB-EDU-0001").mensagem, "Teste ficticio")

    def test_foreign_keys_enabled_on_each_connection_and_restrict_deletion(self):
        self.database.migrate()
        for _ in range(2):
            self.database.engine.dispose()
            with self.database.engine.connect() as connection:
                self.assertEqual(connection.exec_driver_sql("PRAGMA foreign_keys").scalar(), 1)
            with self.assertRaises(IntegrityError), self.database.transaction() as session:
                session.add(PapelUsuario(usuario_id="inexistente", perfil=Perfil.CIDADAO))
        with self.database.transaction() as session:
            self.seed_request(session)
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.delete(session.get(Usuario, "titular"))
        with self.database.session() as session:
            self.assertIsNotNone(session.get(Usuario, "titular"))

    def test_same_file_hash_is_allowed_in_distinct_requests(self):
        self.database.migrate()
        with self.database.transaction() as session:
            first = self.seed_request(session)
            second = self.seed_request(session, number=2)
            for identifier, request in (("anexo-a", first), ("anexo-b", second)):
                session.add(Anexo(id=identifier, protocolo=request.protocolo, formato=FormatoEntrada.TEXTO,
                                 sha256="a" * 64, tamanho_bytes=1, payload={"ficticio": True}))
        with self.database.session() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Anexo)), 2)

    def test_extraction_cannot_change_its_attachment_format(self):
        self.database.migrate()
        with self.database.transaction() as session:
            self.seed_request(session)
            session.add(Anexo(id="anexo", protocolo="LAB-EDU-0001", formato=FormatoEntrada.TEXTO,
                             sha256="a" * 64, tamanho_bytes=1, payload={}))
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.add(Extracao(id="extracao", anexo_id="anexo", formato=FormatoEntrada.PDF_TEXTUAL,
                                versao=1, payload={}))

    def test_review_must_match_artifact_version_protocol_and_reviewer_role(self):
        self.database.migrate()
        with self.database.transaction() as session:
            self.seed_request(session)
            self.seed_request(session, number=2)
            session.add(Usuario(id="revisor", nome="Revisor ficticio"))
            session.flush()
            session.add(PapelUsuario(usuario_id="revisor", perfil=Perfil.REVISOR_INDIVIDUAL))
            session.add(VersaoIndividual(id="minuta", versao=1, protocolo="LAB-EDU-0001",
                                        categoria=Categoria.SED04, ano_letivo=None, payload={}))
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.add(RevisaoIndividual(artefato_id="minuta", versao=1, protocolo="LAB-EDU-0002",
                                          revisor_id="revisor", decisao="aprovada", payload={}))
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.add(RevisaoIndividual(artefato_id="minuta", versao=1, protocolo="LAB-EDU-0001",
                                          revisor_id="titular", decisao="aprovada", payload={}))

    def test_datetime_roundtrip_normalizes_utc_and_rejects_naive(self):
        self.database.migrate()
        instant = datetime(2026, 12, 13, 10, 0, tzinfo=timezone(timedelta(hours=-4)))
        with self.database.transaction() as session:
            session.add(Usuario(id="com-fuso", nome="Pessoa ficticia", criado_em=instant))
        with self.database.session() as session:
            restored = session.get(Usuario, "com-fuso").criado_em
            self.assertEqual(restored.utcoffset(), timedelta(0))
            self.assertEqual(restored.hour, 14)
            self.assertEqual(restored, instant)
        with self.assertRaises(StatementError), self.database.transaction() as session:
            session.add(Usuario(id="sem-fuso", nome="Pessoa ficticia", criado_em=datetime(2026, 12, 13)))

    def test_busy_timeout_has_explicit_error_without_partial_write(self):
        self.database.migrate()
        other = Database(self.path, timeout=0.05)
        try:
            with self.database.transaction() as first:
                first.add(Usuario(id="primeiro", nome="Pessoa ficticia"))
                first.flush()
                with self.assertRaises(DatabaseBusy), other.transaction() as second:
                    second.add(Usuario(id="segundo", nome="Outra pessoa ficticia"))
            with other.session() as session:
                self.assertIsNone(session.get(Usuario, "segundo"))
                self.assertIsNotNone(session.get(Usuario, "primeiro"))
        finally:
            other.close()

    def test_non_busy_operational_error_is_not_disguised(self):
        self.database.migrate()
        with self.assertRaises(OperationalError), self.database.transaction() as session:
            session.connection().exec_driver_sql("SELECT * FROM tabela_inexistente")

    def test_invalid_timeout_migration_target_and_identifiers_are_rejected(self):
        for timeout in (0, -1, 61, float("nan"), float("inf"), True):
            with self.subTest(timeout=timeout), self.assertRaises(DatabaseError):
                Database(self.path, timeout=timeout)
        for target in (0, LATEST_SCHEMA_VERSION + 1, True, "1"):
            with self.subTest(target=target), self.assertRaises(SchemaError):
                self.database.migrate(target)
        self.database.migrate()
        with self.assertRaises(IntegrityError), self.database.transaction() as session:
            session.add(Usuario(id="   ", nome="Nome ficticio"))


if __name__ == "__main__":
    unittest.main()
