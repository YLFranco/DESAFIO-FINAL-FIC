"""Valida o recebimento de releases sem SSH, Docker ou VPS."""

import hashlib
import importlib.util
import io
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts/receive_release.py"
SPEC = importlib.util.spec_from_file_location("receive_release", MODULE_PATH)
receiver = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(receiver)
COMMIT = "a" * 40


class ReceiveReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "eduorienta-homologacao"
        (self.root / "incoming").mkdir(parents=True)
        (self.root / "shared").mkdir()
        self.shared = self.root / "shared" / "preservar.txt"
        self.shared.write_text("dados persistentes", encoding="utf-8")
        self.calls = []

    def archive(self, extra=()):
        path = self.root / "incoming" / "release.tar"
        with tarfile.open(path, "w") as archive:
            for name in receiver.REQUIRED_FILES:
                payload = f"fixture {name}\n".encode()
                item = tarfile.TarInfo(name)
                item.size = len(payload)
                archive.addfile(item, io.BytesIO(payload))
            for item, payload in extra:
                archive.addfile(item, io.BytesIO(payload) if payload is not None else None)
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def receive(self, archive, digest, **overrides):
        arguments = {
            "root": self.root, "commit": COMMIT, "environment": "homologacao",
            "port": 8001, "archive": archive, "archive_sha": digest,
            "expected_root": self.root,
            "runner": lambda command, **kwargs: self.calls.append((command, kwargs)),
        }
        arguments.update(overrides)
        return receiver.receive_release(**arguments)

    def assert_failure_preserved(self, archive):
        self.assertTrue(archive.exists())
        self.assertEqual(self.shared.read_text(encoding="utf-8"), "dados persistentes")
        self.assertEqual(self.calls, [])
        releases = self.root / "releases"
        if releases.exists():
            self.assertFalse(any(path.name.startswith(".receive-") for path in releases.iterdir()))

    def test_safe_archive_calls_deploy_and_removes_upload(self):
        archive, digest = self.archive()
        release = self.receive(archive, digest)
        self.assertEqual(release, self.root / "releases" / COMMIT)
        self.assertFalse(archive.exists())
        self.assertEqual((release / receiver.MARKER).read_text(encoding="ascii").strip(), digest)
        for name in receiver.REQUIRED_FILES:
            self.assertTrue((release / name).is_file())
        command, options = self.calls[0]
        self.assertEqual(command[1:], [
            str(release / "scripts/deploy_vps.py"), "--root", str(self.root),
            "--commit", COMMIT, "--release", str(release),
            "--environment", "homologacao", "--port", "8001",
        ])
        self.assertEqual(options, {"check": True})
        self.assertEqual(self.shared.read_text(encoding="utf-8"), "dados persistentes")

    def test_bad_hash_does_not_extract_or_deploy(self):
        archive, _ = self.archive()
        with self.assertRaisesRegex(ValueError, "não confere"):
            self.receive(archive, "0" * 64)
        self.assert_failure_preserved(archive)

    def test_traversal_and_host_paths_are_rejected(self):
        for name in ("../escape", "/escape", "a/../../escape", "C:/escape", "a\\escape"):
            with self.subTest(name=name):
                item = tarfile.TarInfo(name)
                item.size = 1
                archive, digest = self.archive(((item, b"x"),))
                with self.assertRaisesRegex(ValueError, "Entrada não permitida"):
                    self.receive(archive, digest)
                self.assert_failure_preserved(archive)

    def test_links_and_special_files_are_rejected(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE):
            with self.subTest(kind=kind):
                item = tarfile.TarInfo("unsafe")
                item.type = kind
                item.linkname = "../../shared/preservar.txt"
                archive, digest = self.archive(((item, None),))
                with self.assertRaisesRegex(ValueError, "Entrada não permitida"):
                    self.receive(archive, digest)
                self.assert_failure_preserved(archive)

    def test_duplicate_and_reserved_marker_are_rejected(self):
        for name in ("Dockerfile", receiver.MARKER):
            with self.subTest(name=name):
                item = tarfile.TarInfo(name)
                item.size = 1
                archive, digest = self.archive(((item, b"x"),))
                with self.assertRaisesRegex(ValueError, "duplicada ou reservada"):
                    self.receive(archive, digest)
                self.assert_failure_preserved(archive)

    def test_existing_release_is_reused_without_overwriting_files(self):
        archive, digest = self.archive()
        release = self.receive(archive, digest)
        retained = release / "Dockerfile"
        timestamp = retained.stat().st_mtime_ns
        archive, digest_again = self.archive()
        self.assertEqual(digest_again, digest)
        self.assertEqual(self.receive(archive, digest_again), release)
        self.assertEqual(retained.stat().st_mtime_ns, timestamp)
        self.assertEqual(len(self.calls), 2)

    def test_existing_release_with_different_marker_is_rejected(self):
        archive, digest = self.archive()
        release = self.receive(archive, digest)
        (release / receiver.MARKER).write_text("0" * 64, encoding="ascii")
        self.calls.clear()
        archive, digest = self.archive()
        with self.assertRaisesRegex(ValueError, "diverge"):
            self.receive(archive, digest)
        self.assert_failure_preserved(archive)

    def test_failed_deploy_preserves_upload_for_retry(self):
        archive, digest = self.archive()

        def fail(command, **kwargs):
            raise subprocess.CalledProcessError(1, command)

        with self.assertRaises(subprocess.CalledProcessError):
            self.receive(archive, digest, runner=fail)
        self.assert_failure_preserved(archive)
        release = self.receive(archive, digest)
        self.assertTrue(release.is_dir())
        self.assertFalse(archive.exists())

    def test_missing_essential_file_is_rejected(self):
        archive = self.root / "incoming" / "empty.tar"
        with tarfile.open(archive, "w"):
            pass
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "essencial ausente"):
            self.receive(archive, digest)
        self.assert_failure_preserved(archive)

    def test_invalid_arguments_and_outside_archive_are_rejected(self):
        archive, digest = self.archive()
        for values in ({"commit": "main"}, {"environment": "teste"}, {"port": 22}, {"archive_sha": "no"}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.receive(archive, digest, **values)
        outside = self.root / "outside.tar"
        outside.write_bytes(archive.read_bytes())
        with self.assertRaisesRegex(ValueError, "incoming"):
            self.receive(outside, digest)
        self.assert_failure_preserved(archive)

    def test_production_cli_helper_rejects_arbitrary_root(self):
        archive, digest = self.archive()
        with self.assertRaisesRegex(ValueError, "Raiz esperada"):
            receiver.receive_release(self.root, COMMIT, "homologacao", 8001, archive, digest)
        self.assert_failure_preserved(archive)


if __name__ == "__main__":
    unittest.main()
