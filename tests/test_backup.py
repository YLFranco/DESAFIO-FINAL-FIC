"""Backup em arquivos reais: WAL/concorrencia, restauracao e fronteiras privadas."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.contracts.v1 import AnexoV1, MinutaIndividualV1, RevisaoIndividualV1, SolicitacaoCriarV1
from app.contracts.v1.enums import Perfil, Vinculo
from app.operations import backup
from app.persistence.database import Database
from app.persistence.repository import RepositorioOperacional
from tests.test_repository import exemplo


ROOT = Path(__file__).resolve().parents[1]


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.live = self.root / "ativo"
        self.private = self.live / "private"
        (self.private / "anexos").mkdir(parents=True)
        self.storage = self.root / "backups"
        self.recoveries = self.root / "recuperacoes"
        for directory in (self.storage, self.recoveries):
            directory.mkdir(mode=0o700)
            directory.chmod(0o700)
        self.package = self.storage / "snapshot"
        self.destination = self.recoveries / "restaurado"
        self.database = self.live / "operacional.sqlite3"
        self.db = Database(self.database)
        self.addCleanup(self.db.close)
        self.db.migrate()
        self.repo = RepositorioOperacional(self.db)
        self.repo.registrar_usuario("A", "Pessoa ficticia A", [Perfil.CIDADAO])
        self.repo.registrar_usuario("R", "Pessoa ficticia R", [Perfil.REVISOR_INDIVIDUAL])
        self.repo.registrar_vinculo("A", "A", Vinculo.ESTUDANTE_MAIOR, verificado=True)
        self.request = self.repo.criar_solicitacao(SolicitacaoCriarV1(
            titular_id="A", solicitante_id="A", vinculo=Vinculo.ESTUDANTE_MAIOR,
            mensagem="DADO FICTICIO PRIVADO", categoria="SED10", ano_letivo=2027,
            chave_idempotencia="pedido-ficticio",
        )).dados
        self.content = b"DADO FICTICIO: anexo particular preservado"
        self.attachment = self.add_attachment(self.content)
        draft = exemplo("minuta_individual")
        draft.update(protocolo=self.request.protocolo, criada_em=self.request.criada_em + timedelta(seconds=2))
        self.draft = MinutaIndividualV1.model_validate(draft)
        self.repo.salvar_minuta(self.draft)
        self.repo.salvar_revisao_individual(RevisaoIndividualV1(
            artefato_id=self.draft.id, versao=1, protocolo=self.request.protocolo,
            revisor_id="R", decisao="aprovada", instante=self.draft.criada_em + timedelta(seconds=1),
            justificativa="Conferencia ficticia preservada no backup.",
        ))

    def add_attachment(self, content):
        identifier = str(uuid4())
        # Mesmo protocolo da API06: arquivo exclusivo e persistido antes do metadado.
        with (self.private / "anexos" / (identifier + ".bin")).open("xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        data = exemplo("anexo")
        data.update(id=identifier, protocolo=self.request.protocolo, tamanho_bytes=len(content),
                    sha256=sha256(content).hexdigest(), recebido_em=self.request.criada_em + timedelta(seconds=1))
        return self.repo.adicionar_anexo(AnexoV1.model_validate(data))

    def create(self, destination=None):
        return backup.create_backup(self.database, self.private, destination or self.package,
                                    allowed_root=self.storage, commit="a" * 40)

    def restore(self):
        return backup.restore_backup(self.package, self.destination, allowed_root=self.recoveries)

    def test_restaura_protocolo_anexo_historico_e_decisao_sem_alterar_origem(self):
        before = self.repo.listar_eventos(self.request.protocolo)
        manifest = self.create()
        self.assertEqual(manifest["escopo"], "parcial_banco_anexos")
        self.assertIn("dados_configuracoes_n8n", manifest["componentes_pendentes"])
        self.assertEqual(backup.verify_backup(self.package), manifest)
        result = self.restore()
        self.assertEqual(result["sessoes_invalidadas"], 0)
        restored = Database(self.destination / "operacional.sqlite3")
        self.addCleanup(restored.close)
        repo = RepositorioOperacional(restored)
        self.assertEqual(repo.obter_solicitacao(self.request.protocolo), self.repo.obter_solicitacao(self.request.protocolo))
        self.assertEqual(repo.obter_anexo(self.attachment.id), self.attachment)
        self.assertEqual(repo.listar_eventos(self.request.protocolo), before)
        self.assertEqual(repo.obter_minuta(self.draft.id, 1).revisao.decisao, "aprovada")
        self.assertEqual((self.destination / "private" / "anexos" / (self.attachment.id + ".bin")).read_bytes(),
                         self.content)
        self.assertEqual(self.repo.listar_eventos(self.request.protocolo), before)

    def test_copia_somente_referencias_do_snapshot_e_nao_le_db_vivo_depois(self):
        original = backup._snapshot_database
        later = []

        def snapshot_then_new_commit(source, destination):
            original(source, destination)
            later.append(self.add_attachment(b"Metadado confirmado depois do snapshot"))

        # Arquivos soltos e segredos externos nunca fazem parte do pacote.
        (self.private / "anexos" / (str(uuid4()) + ".bin")).write_bytes(b"orfao")
        (self.private / ".env").write_text("DADO FICTICIO", encoding="utf-8")
        with patch.object(backup, "_snapshot_database", side_effect=snapshot_then_new_commit):
            manifest = self.create()
        self.assertEqual([item["id"] for item in manifest["anexos"]], [self.attachment.id])
        self.assertIsNotNone(self.repo.obter_anexo(later[0].id))
        self.assertFalse((self.package / "private" / "anexos" / (later[0].id + ".bin")).exists())
        self.assertFalse((self.package / "private" / ".env").exists())
        self.assertEqual(len(backup.verify_backup(self.package)["anexos"]), 1)

    def test_backup_com_writer_concorrente_em_wal_preserva_transacao_integral(self):
        with closing(sqlite3.connect(self.database)) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            with connection:
                connection.execute("UPDATE usuarios SET nome='0'")
        started, stop = Event(), Event()

        def writer():
            with closing(sqlite3.connect(self.database, timeout=10)) as connection:
                counter = 0
                while not stop.is_set():
                    counter += 1
                    with connection:
                        connection.execute("UPDATE usuarios SET nome=? WHERE id='A'", (str(counter),))
                        connection.execute("UPDATE usuarios SET nome=? WHERE id='R'", (str(counter),))
                    started.set()
                return counter

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(writer)
            try:
                self.assertTrue(started.wait(5))
                self.create()
            finally:
                stop.set()
            self.assertGreater(future.result(timeout=10), 0)
        with closing(sqlite3.connect(self.package / "operacional.sqlite3")) as connection:
            names = connection.execute("SELECT nome FROM usuarios WHERE id IN ('A','R')").fetchall()
            self.assertEqual(names[0], names[1])
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_wal_varias_etapas_nao_reinicia_com_commits_entre_paginas(self):
        # O callback do SQLite abre uma janela deterministica entre blocos reais.
        # A segunda conexao confirma gravacoes mesmo enquanto ha paginas pendentes.
        progressos = []
        with closing(sqlite3.connect(self.database, timeout=1)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
            page = writer.execute("PRAGMA page_size").fetchone()[0]
            with writer:
                writer.execute("CREATE TABLE teste_wal (lote INTEGER, conteudo BLOB)")
                writer.execute("INSERT INTO teste_wal VALUES (0, zeroblob(?))", (page * 1024,))

            class Interleaved(sqlite3.Connection):
                def backup(inner, destination, *, progress, **options):
                    def on_step(status, remaining, total):
                        progress(status, remaining, total)
                        progressos.append((remaining, total))
                        if remaining and len(progressos) <= 4:
                            with writer:
                                writer.execute("UPDATE teste_wal SET lote=?", (len(progressos),))
                    return super().backup(destination, progress=on_step, **options)

            real = backup._readonly

            def reader(path):
                if path == self.database.resolve():
                    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, factory=Interleaved)
                return real(path)

            with patch.object(backup, "_readonly", side_effect=reader):
                self.create()
            self.assertEqual(writer.execute("SELECT lote FROM teste_wal").fetchone()[0], 4)
        self.assertGreaterEqual(len(progressos), 5)
        self.assertEqual(progressos[-1][0], 0)
        self.assertTrue(all(a[0] > b[0] for a, b in zip(progressos, progressos[1:])))
        self.restore()
        with closing(sqlite3.connect(self.destination / backup.DATABASE_FILE)) as restored:
            self.assertEqual(restored.execute("SELECT lote FROM teste_wal").fetchone(), (0,))
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_prazo_expirado_exige_destino_novo_e_preserva_origem(self):
        with patch.object(backup, "monotonic", side_effect=[0, 61]):
            with self.assertRaisesRegex(backup.BackupError, "60 segundos"):
                self.create()
        self.assertFalse((self.package / backup.MANIFEST_FILE).exists())
        with self.assertRaises(backup.BackupError):
            self.create()
        self.assertEqual(self.create(self.storage / "nova-tentativa")["anexos"][0]["id"], self.attachment.id)

    def test_preparo_do_uid_nao_modifica_o_pacote_nem_permite_usuario_comum(self):
        self.create()
        with patch.object(backup.sys, "platform", "linux"), patch.object(backup.os, "geteuid", return_value=10001, create=True):
            with self.assertRaisesRegex(backup.BackupError, "root"):
                backup.restore_backup(self.package, self.destination, allowed_root=self.recoveries, prepare_api=True)
        self.assertFalse(self.destination.exists())
        with patch.object(backup.sys, "platform", "linux"), patch.object(backup.os, "geteuid", return_value=0, create=True), \
                patch.object(backup.os, "chown", create=True) as chown:
            result = backup.restore_backup(self.package, self.destination, allowed_root=self.recoveries, prepare_api=True)
        self.assertEqual(result["uid_api"], 10001)
        expected = {self.destination / backup.DATABASE_FILE, self.destination / "private",
                    self.destination / "private/anexos", self.destination / result["anexos"][0]["caminho"]}
        self.assertEqual({call.args[0] for call in chown.call_args_list}, {p.resolve() for p in expected})
        for call in chown.call_args_list:
            self.assertEqual(call.args[1:], (10001, 10001))
            self.assertFalse(call.kwargs["follow_symlinks"])
        backup.verify_backup(self.package)

    def test_restauracao_invalida_sessoes_na_copia_e_atualiza_hash_final(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS sessoes_autenticadas "
                "(token_sha256 TEXT PRIMARY KEY, usuario_id TEXT, criada_em TEXT, expira_em TEXT)"
            )
            connection.execute(
                "INSERT INTO sessoes_autenticadas (token_sha256, usuario_id, criada_em, expira_em) VALUES (?, ?, ?, ?)",
                ("b" * 64, "A", "2026-12-14T12:00:00+00:00", "2026-12-14T13:00:00+00:00"),
            )
        manifest = self.create()
        result = self.restore()
        self.assertEqual(result["sessoes_invalidadas"], 1)
        self.assertNotEqual(result["banco"]["sha256"], manifest["banco"]["sha256"])
        self.assertEqual(result["banco"]["sha256"], sha256((self.destination / "operacional.sqlite3").read_bytes()).hexdigest())
        for path, expected in ((self.database, 1), (self.package / "operacional.sqlite3", 1),
                               (self.destination / "operacional.sqlite3", 0)):
            with closing(sqlite3.connect(path)) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM sessoes_autenticadas").fetchone()[0], expected)
        self.assertEqual(backup.verify_backup(self.package), manifest)

    def test_anexo_ausente_ou_alterado_impede_manifesto_de_sucesso(self):
        attachment = self.private / "anexos" / (self.attachment.id + ".bin")
        for case in ("ausente", "alterado"):
            with self.subTest(case=case):
                if case == "ausente":
                    attachment.unlink()
                else:
                    attachment.write_bytes(b"ALTERADO")
                destination = self.storage / case
                with self.assertRaises(backup.BackupError):
                    self.create(destination)
                self.assertFalse((destination / "manifesto.json").exists())
                with self.assertRaises(backup.BackupError):
                    backup.verify_backup(destination)

    def test_tamper_banco_anexo_e_manifesto_bloqueia_restore_antes_do_destino(self):
        self.create()
        files = (self.package / "operacional.sqlite3", self.package / "private" / "anexos" / (self.attachment.id + ".bin"))
        for path in files:
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(original + b"TAMPER")
                with self.assertRaises(backup.BackupError):
                    self.restore()
                self.assertFalse(self.destination.exists())
                path.write_bytes(original)
        manifest = self.package / "manifesto.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        for bad in ("../fora.bin", "/fora.bin", "private/anexos/../../fora.bin"):
            with self.subTest(path=bad):
                data["anexos"][0]["caminho"] = bad
                manifest.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(backup.BackupError):
                    self.restore()
                self.assertFalse(self.destination.exists())

    def test_rejeita_manifesto_com_chave_repetida_e_arquivo_extra(self):
        self.create()
        manifest = self.package / "manifesto.json"
        original = manifest.read_text(encoding="utf-8")
        manifest.write_text(original.replace('"versao": 1', '"versao": 1, "versao": 1'), encoding="utf-8")
        with self.assertRaises(backup.BackupError):
            backup.verify_backup(self.package)
        manifest.write_text(original, encoding="utf-8")
        extra = self.package / "extra.txt"
        extra.write_text("nao esperado", encoding="utf-8")
        with self.assertRaises(backup.BackupError):
            backup.verify_backup(self.package)

    def test_destino_exige_filho_direto_novo_fora_da_origem_e_do_git(self):
        self.create()
        original = (self.package / "operacional.sqlite3").read_bytes()
        for destination in (self.package, self.storage / "nested" / "snapshot", self.root / "fora",
                            self.storage / ".." / "fora"):
            with self.subTest(destination=destination):
                with self.assertRaises(backup.BackupError):
                    self.create(destination)
        self.assertEqual((self.package / "operacional.sqlite3").read_bytes(), original)
        for root in (self.live, self.private):
            root.chmod(0o700)
            with self.assertRaises(backup.BackupError):
                backup.restore_backup(self.package, root / "novo", allowed_root=root)
            self.assertFalse((root / "novo").exists())
        git = self.root / "checkout"
        git.mkdir(mode=0o700)
        git.chmod(0o700)
        (git / ".git").write_text("gitdir: marcador ficticio", encoding="utf-8")
        with self.assertRaises(backup.BackupError):
            backup.restore_backup(self.package, git / "novo", allowed_root=git)
        self.restore()
        with self.assertRaises(backup.BackupError):
            self.restore()

    def test_banco_estranho_e_referencia_orfa_sao_recusados(self):
        other = self.live / "outro.sqlite3"
        with closing(sqlite3.connect(other)) as connection:
            connection.execute("CREATE TABLE dados (id INTEGER)")
        with self.assertRaises(backup.BackupError):
            backup.create_backup(other, self.private, self.package, allowed_root=self.storage)
        self.assertFalse(self.package.exists())
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("UPDATE anexos SET protocolo='LAB-EDU-9999'")
        with self.assertRaises(backup.BackupError):
            self.create()
        self.assertFalse(self.package.exists())

    def test_links_na_origem_pacote_e_destino_sao_recusados(self):
        link = self.root / "link"
        try:
            link.symlink_to(self.private, target_is_directory=True)
        except OSError:
            self.skipTest("Criacao de symlink exige permissao local indisponivel")
        with self.assertRaises(backup.BackupError):
            backup.create_backup(self.database, link, self.package, allowed_root=self.storage)
        self.create()
        link.unlink()
        link.symlink_to(self.recoveries, target_is_directory=True)
        with self.assertRaises(backup.BackupError):
            backup.restore_backup(self.package, link / "novo", allowed_root=link)
        attachment = self.package / "private" / "anexos" / (self.attachment.id + ".bin")
        attachment.unlink()
        attachment.symlink_to(self.private / "anexos" / (self.attachment.id + ".bin"))
        with self.assertRaises(backup.BackupError):
            backup.verify_backup(self.package)

    @unittest.skipUnless(os.name == "posix", "chmod no Windows nao valida ACL NTFS")
    def test_modos_privados_e_recusa_permissoes_publicas(self):
        self.create()
        self.restore()
        for root in (self.package, self.destination):
            for path in (root, *root.rglob("*")):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700 if path.is_dir() else 0o600)
        (self.package / "manifesto.json").chmod(0o644)
        with self.assertRaises(backup.BackupError):
            backup.verify_backup(self.package)

    def test_cli_criar_verificar_restaurar_e_erro_sanitizado(self):
        cli = [sys.executable, "-B", str(ROOT / "scripts" / "backup_operacional.py")]
        commands = (
            ["criar", "--database", str(self.database), "--private-root", str(self.private),
             "--destinos-root", str(self.storage), "--destino", str(self.package)],
            ["verificar", "--backup", str(self.package)],
            ["restaurar", "--backup", str(self.package), "--destinos-root", str(self.recoveries),
             "--destino", str(self.destination)],
        )
        for command in commands:
            result = subprocess.run(cli + command, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            output = json.loads(result.stdout)
            self.assertEqual(output["quantidade_anexos"], 1)
            self.assertEqual(output["escopo"], "parcial_banco_anexos")
            self.assertNotIn(self.request.protocolo, result.stdout)
            self.assertNotIn("Pessoa ficticia", result.stdout)
        result = subprocess.run(cli + commands[-1], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn(str(self.database), result.stderr)
