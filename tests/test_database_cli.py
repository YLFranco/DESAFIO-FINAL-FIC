"""Comando de migracao: inicializacao explicita e copia consistente anterior."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from sqlalchemy import select

from app.persistence.database import Database
from app.persistence.models import Usuario

ROOT = Path(__file__).resolve().parents[1]


class DatabaseCLITests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "dados privados" / "operacional.sqlite3"

    def run_cli(self, command):
        return subprocess.run([sys.executable, str(ROOT / "scripts/manage_database.py"), command,
                               "--database", str(self.path)], capture_output=True, text=True, timeout=15)

    def test_status_nao_cria_arquivo_e_migrate_e_explicito_e_repetivel(self):
        status = self.run_cli("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual(json.loads(status.stdout)["versao"], 0)
        self.assertFalse(self.path.exists())
        for _ in range(2):
            result = self.run_cli("migrate")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["atual"])
            self.assertIsNone(json.loads(result.stdout)["backup"])

    def test_upgrade_preserva_dados_e_cria_copia_anterior_integral(self):
        db = Database(self.path)
        db.migrate(1)
        with db.engine.begin() as connection:
            connection.execute(Usuario.__table__.insert().values(id="A", nome="Dado ficticio anterior"))
        db.close()
        result = self.run_cli("migrate")
        self.assertEqual(result.returncode, 0, result.stderr)
        backup = Path(json.loads(result.stdout)["backup"])
        self.assertTrue(backup.is_file())
        with closing(sqlite3.connect(backup)) as connection:
            self.assertEqual(connection.execute("SELECT MAX(versao) FROM schema_migrations").fetchone(), (1,))
            self.assertEqual(connection.execute("SELECT nome FROM usuarios WHERE id='A'").fetchone(),
                             ("Dado ficticio anterior",))
        db = Database(self.path)
        try:
            with db.session() as session:
                self.assertEqual(session.scalar(select(Usuario.nome).where(Usuario.id == "A")),
                                 "Dado ficticio anterior")
        finally:
            db.close()

    def test_banco_nao_gerenciado_e_recusado_sem_erase_ou_adocao(self):
        self.path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("CREATE TABLE anterior (valor TEXT)")
            connection.execute("INSERT INTO anterior VALUES ('preservar')")
        original = self.path.read_bytes()
        result = self.run_cli("migrate")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.path.read_bytes(), original)
