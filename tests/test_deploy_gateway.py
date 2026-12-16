"""Protocolo SSH e recepção do stack sem Docker, SSH ou dados privados."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from scripts import deploy_gateway as gateway
from scripts import receive_release as receiver


COMMIT = "a" * 40
SECRET = "PRIVATE_VALUE_SHOULD_NEVER_APPEAR"


def archive_bytes(*, extra=(), required=None):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for name in receiver.REQUIRED_STACK_FILES if required is None else required:
            body = f"fixture {name}\n".encode()
            member = tarfile.TarInfo(name)
            member.size = len(body)
            archive.addfile(member, io.BytesIO(body))
        for member, body in extra:
            archive.addfile(member, io.BytesIO(body) if body is not None else None)
    return output.getvalue()


class GatewayTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "eduorienta-homologacao"
        (self.root / "incoming").mkdir(parents=True)
        (self.root / "stack-state.json").write_text("{}", encoding="ascii")
        self.payload = archive_bytes()
        self.digest = hashlib.sha256(self.payload).hexdigest()
        self.command = f"deploy {COMMIT} {self.digest} 123456-1"
        self.calls = []

    def receive(self, **arguments):
        archive = arguments["archive"]
        self.assertEqual(archive.read_bytes(), self.payload)
        self.assertEqual(archive.parent, self.root / "incoming")
        self.assertEqual(archive.stat().st_nlink, 1)
        if os.name != "nt":
            self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
        self.calls.append(arguments)

    def serve(self, **overrides):
        arguments = dict(environment="homologacao", command=self.command,
                         stream=io.BytesIO(self.payload), expected_root=self.root,
                         receive=self.receive)
        arguments.update(overrides)
        return gateway.serve(**arguments)

    def assert_incoming_empty(self):
        self.assertEqual(list((self.root / "incoming").iterdir()), [])

    def test_remote_deploy_requires_previous_adoption_before_receiving_archive(self):
        (self.root / "stack-state.json").unlink()
        stream = io.BytesIO(self.payload)
        with self.assertRaisesRegex(gateway.GatewayError, "host_not_prepared"):
            self.serve(stream=stream)
        self.assertEqual(stream.tell(), 0)
        self.assertFalse(self.calls)
        self.assert_incoming_empty()

    def test_exact_protocol_returns_only_public_metadata_and_installed_receiver_contract(self):
        result = self.serve()
        self.assertEqual(result, {"status": "ok", "environment": "homologacao", "commit": COMMIT})
        self.assertEqual(len(self.calls), 1)
        arguments = self.calls[0]
        self.assertTrue(arguments["stack"])
        self.assertIsNone(arguments["port"])
        self.assertEqual(arguments["root"], self.root)
        self.assertEqual(arguments["commit"], COMMIT)
        self.assertEqual(arguments["archive_sha"], self.digest)
        self.assert_incoming_empty()

    def test_injection_options_shell_and_noncanonical_requests_are_rejected_before_read(self):
        invalid = (
            "", "sh", "bash -s", "scp -t incoming", "rollback", "deploy --help",
            self.command + "\n", self.command + "; id", self.command + " extra",
            self.command.replace("deploy ", "deploy\t", 1), " " + self.command,
            self.command.replace(COMMIT, COMMIT.upper()),
            self.command.replace("123456-1", "0-1"),
            self.command.replace("123456-1", "1-0"),
            self.command.replace("123456-1", "1-1\nwhoami"),
            self.command.replace("123456-1", "1-$(id)"),
            f"deploy {COMMIT} {self.digest} homologacao",
            f"deploy {COMMIT} {self.digest} 1-1 producao", None,
        )
        for command in invalid:
            with self.subTest(command=command):
                stream = io.BytesIO(self.payload)
                with self.assertRaisesRegex(gateway.GatewayError, "request_rejected"):
                    self.serve(command=command, stream=stream)
                self.assertEqual(stream.tell(), 0)
                self.assert_incoming_empty()
        self.assertEqual(self.calls, [])

    def test_cli_exposes_only_environment_and_no_test_root_or_rollback_options(self):
        for arguments in ([], ["teste"], ["homologacao", "--root", str(self.root)],
                          ["homologacao", "--rollback"], ["producao", "homologacao"]):
            with self.subTest(arguments=arguments), patch.object(gateway, "serve") as serve:
                stderr = io.StringIO()
                with redirect_stderr(stderr):
                    self.assertEqual(gateway.main(arguments), 1)
                self.assertEqual(json.loads(stderr.getvalue()), {"status": "failed", "code": "request_rejected"})
                serve.assert_not_called()

    def test_cli_binds_environment_from_forced_command_and_reads_original_command(self):
        stdout = io.StringIO()
        expected = {"status": "ok", "environment": "homologacao", "commit": COMMIT}
        stdin = io.TextIOWrapper(io.BytesIO(self.payload))
        with patch.dict(os.environ, {"SSH_ORIGINAL_COMMAND": self.command}), \
                patch.object(gateway.sys, "stdin", stdin), \
                patch.object(gateway, "serve", return_value=expected) as serve, redirect_stdout(stdout):
            self.assertEqual(gateway.main(["homologacao"]), 0)
        serve.assert_called_once_with("homologacao", self.command, stdin.buffer)
        self.assertEqual(json.loads(stdout.getvalue()), expected)

    def test_bad_hash_is_rejected_before_receiver_and_upload_is_cleaned(self):
        with self.assertRaisesRegex(gateway.GatewayError, "payload_hash_mismatch"):
            self.serve(command=self.command.replace(self.digest, "0" * 64))
        self.assertEqual(self.calls, [])
        self.assert_incoming_empty()

    def test_size_limit_is_checked_during_streaming(self):
        with patch.object(gateway, "MAX_ARCHIVE_BYTES", len(self.payload) - 1):
            with self.assertRaisesRegex(gateway.GatewayError, "payload_too_large"):
                self.serve()
        self.assertEqual(self.calls, [])
        self.assert_incoming_empty()

    def test_idle_timeout_does_not_leave_partial_upload(self):
        with patch.object(gateway, "_read_chunk", side_effect=[b"partial", gateway.GatewayError("payload_timeout")]):
            with self.assertRaisesRegex(gateway.GatewayError, "payload_timeout"):
                self.serve()
        self.assert_incoming_empty()

    def test_total_upload_deadline_rejects_continuous_slow_stream(self):
        with patch.object(gateway.time, "monotonic", side_effect=[0, 0, 121]), \
                patch.object(gateway, "_read_chunk", return_value=b"partial"):
            with self.assertRaisesRegex(gateway.GatewayError, "payload_timeout"):
                self.serve()
        self.assertEqual(self.calls, [])
        self.assert_incoming_empty()

    def test_read_wait_is_bounded_by_remaining_total_upload_time(self):
        with patch.object(gateway.time, "monotonic", side_effect=[10, 10, 11, 129, 129]), \
                patch.object(gateway, "_read_chunk", side_effect=[self.payload, b""]) as read:
            self.serve()
        self.assertEqual(read.call_args_list[0].kwargs["timeout"], gateway.IDLE_TIMEOUT_SECONDS)
        self.assertEqual(read.call_args_list[1].kwargs["timeout"], 1)
        self.assert_incoming_empty()

    def test_read_timeout_uses_select_before_os_read(self):
        stream = type("Stream", (), {"fileno": lambda self: 7})()
        with patch.object(gateway.select, "select", return_value=([], [], [])) as wait, \
                patch.object(gateway.os, "read") as read:
            with self.assertRaisesRegex(gateway.GatewayError, "payload_timeout"):
                gateway._read_chunk(stream)
        wait.assert_called_once_with([7], [], [], gateway.IDLE_TIMEOUT_SECONDS)
        read.assert_not_called()

    def test_empty_payload_is_rejected(self):
        command = f"deploy {COMMIT} {hashlib.sha256(b'').hexdigest()} 1-1"
        with self.assertRaisesRegex(gateway.GatewayError, "payload_rejected"):
            self.serve(command=command, stream=io.BytesIO())
        self.assert_incoming_empty()

    def test_subprocess_and_filesystem_errors_are_sanitized(self):
        for error in (subprocess.CalledProcessError(1, [SECRET], output=SECRET, stderr=SECRET),
                      OSError(SECRET), RuntimeError(SECRET)):
            with self.subTest(error=type(error)), \
                    patch.object(gateway, "_root", side_effect=error):
                with self.assertRaisesRegex(gateway.GatewayError, "^deploy_failed$") as caught:
                    self.serve()
                self.assertNotIn(SECRET, str(caught.exception))
        self.assert_incoming_empty()

    def test_same_request_uses_exclusive_uploads_and_preserves_existing_files(self):
        existing = self.root / "incoming" / "upload-123456-1.tar"
        existing.write_bytes(b"preserve")
        self.serve()
        self.serve()
        self.assertNotEqual(self.calls[0]["archive"], self.calls[1]["archive"])
        self.assertEqual(existing.read_bytes(), b"preserve")

    def test_cleanup_does_not_unlink_substituted_file(self):
        replacement = self.root / "replacement"
        replacement.write_bytes(b"preserve")
        captured = []

        def replace(**arguments):
            captured.append(arguments["archive"])
            replacement.replace(arguments["archive"])
            raise OSError(SECRET)

        with self.assertRaisesRegex(gateway.GatewayError, "deploy_failed"):
            self.serve(receive=replace)
        self.assertEqual(captured[0].read_bytes(), b"preserve")

    def test_unprepared_and_linked_incoming_are_rejected(self):
        incoming = self.root / "incoming"
        incoming.rmdir()
        with self.assertRaisesRegex(gateway.GatewayError, "host_not_prepared"):
            self.serve()
        outside = self.root / "outside"
        outside.mkdir()
        try:
            incoming.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks indisponíveis")
        self.addCleanup(incoming.unlink)
        with self.assertRaises(gateway.GatewayError):
            self.serve()
        self.assertEqual(list(outside.iterdir()), [])

    def test_real_gateway_root_has_no_caller_path_override(self):
        with patch.object(receiver, "_validate_root", side_effect=ValueError("reject")) as validate:
            with self.assertRaisesRegex(gateway.GatewayError, "deploy_failed"):
                gateway.serve("producao", self.command, io.BytesIO(self.payload))
        validate.assert_called_once_with(Path("/srv/eduorienta-producao"), "producao", None)


class StackReceiverTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "eduorienta-homologacao"
        (self.root / "incoming").mkdir(parents=True)
        (self.root / "shared").mkdir()
        self.shared = self.root / "shared" / "preserve"
        self.shared.write_bytes(b"persistent")
        self.calls = []
        self.deployer = Path(receiver.__file__).absolute().with_name("deploy_stack.py")
        patcher = patch.object(receiver, "_stack_deployer", return_value=self.deployer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def upload(self, payload=None):
        payload = archive_bytes() if payload is None else payload
        path = self.root / "incoming" / "release.tar"
        path.write_bytes(payload)
        return path, hashlib.sha256(payload).hexdigest()

    def receive(self, archive, digest, **overrides):
        arguments = dict(root=self.root, commit=COMMIT, environment="homologacao", archive=archive,
                         archive_sha=digest, expected_root=self.root, stack=True,
                         runner=lambda command, **kwargs: self.calls.append((command, kwargs)))
        arguments.update(overrides)
        return receiver.receive_release(**arguments)

    def assert_preserved(self):
        self.assertEqual(self.calls, [])
        self.assertEqual(self.shared.read_bytes(), b"persistent")
        self.assertFalse(list((self.root / "releases").glob(".receive-*")))

    def test_stack_uses_only_installed_engine_and_no_caller_port(self):
        upload, digest = self.upload()
        release = self.receive(upload, digest)
        command, options = self.calls[0]
        self.assertEqual(command[1:], ["-E", "-s", str(self.deployer), "--root", str(self.root), "--commit", COMMIT,
                                      "--release", str(release), "--environment", "homologacao"])
        self.assertNotIn(str(release / "scripts/deploy_stack.py"), command)
        self.assertNotIn("--port", command)
        self.assertEqual(options, {"check": True, "stdout": subprocess.DEVNULL,
                                   "stderr": subprocess.DEVNULL, "timeout": 2400,
                                   "env": {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}})
        self.assertFalse(upload.exists())

    def test_stack_child_does_not_inherit_python_docker_or_compose_environment(self):
        upload, digest = self.upload()
        poisoned = {"PYTHONPATH": SECRET, "PYTHONHOME": SECRET, "PYTHONUSERBASE": SECRET,
                    "DOCKER_HOST": SECRET, "DOCKER_CONFIG": SECRET, "COMPOSE_FILE": SECRET,
                    "COMPOSE_PROFILES": SECRET, "PATH": SECRET}
        with patch.dict(os.environ, poisoned):
            self.receive(upload, digest)
        command, options = self.calls[0]
        self.assertEqual(command[1:3], ["-E", "-s"])
        self.assertEqual(options["env"], {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
                                          "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertNotIn(SECRET, repr(options))

    def test_stack_rejects_port_override(self):
        upload, digest = self.upload()
        with self.assertRaisesRegex(ValueError, "configuração privada"):
            self.receive(upload, digest, port=8001)
        self.assert_preserved()

    def test_stack_requires_overlay_ui_and_runtime_helpers(self):
        for missing in set(receiver.REQUIRED_STACK_FILES) - set(receiver.REQUIRED_FILES):
            with self.subTest(missing=missing):
                required = tuple(name for name in receiver.REQUIRED_STACK_FILES if name != missing)
                upload, digest = self.upload(archive_bytes(required=required))
                with self.assertRaisesRegex(ValueError, "essencial ausente"):
                    self.receive(upload, digest)
                self.assertTrue(upload.exists())
                self.assert_preserved()

    def test_duplicate_release_keeps_original_files_but_checks_content(self):
        upload, digest = self.upload()
        release = self.receive(upload, digest)
        timestamp = (release / "Dockerfile").stat().st_mtime_ns
        upload, digest = self.upload()
        self.assertEqual(self.receive(upload, digest), release)
        self.assertEqual((release / "Dockerfile").stat().st_mtime_ns, timestamp)
        (release / "Dockerfile").write_bytes(b"changed")
        self.calls.clear()
        upload, digest = self.upload()
        with self.assertRaisesRegex(ValueError, "existente diverge"):
            self.receive(upload, digest)
        self.assertTrue(upload.exists())
        self.assert_preserved()

    def test_stack_rejects_injected_root_control_metadata_before_deploy(self):
        forged = json.dumps({"schema_version": 2, "commit": COMMIT,
                             "images": {name: "sha256:" + "a" * 64 for name in ("api", "ui", "n8n")}}).encode()
        for name in receiver.STACK_RESERVED_FILES:
            for path in (name, f"./{name}", f"{name}/nested"):
                with self.subTest(path=path):
                    member = tarfile.TarInfo(path)
                    member.size = len(forged)
                    upload, digest = self.upload(archive_bytes(extra=((member, forged),)))
                    with self.assertRaisesRegex(ValueError, "reservada"):
                        self.receive(upload, digest)
                    self.assertTrue(upload.exists())
                    self.assertFalse((self.root / "releases" / COMMIT).exists())
                    self.assert_preserved()

    def test_stack_allows_legitimate_nested_manifests(self):
        extras = []
        for name in (*receiver.STACK_RESERVED_FILES, receiver.MARKER):
            member = tarfile.TarInfo(f"fixtures/nested/{name}")
            member.size = 2
            extras.append((member, b"{}"))
        upload, digest = self.upload(archive_bytes(extra=extras))
        release = self.receive(upload, digest)
        self.assertEqual(len(self.calls), 1)
        for member, payload in extras:
            self.assertEqual((release / member.name).read_bytes(), payload)

    def test_archive_byte_entry_and_extracted_limits_apply_before_deploy(self):
        for limit, value in (("MAX_ARCHIVE_BYTES", 10), ("MAX_ARCHIVE_ENTRIES", 2),
                             ("MAX_EXTRACTED_BYTES", 10)):
            with self.subTest(limit=limit), patch.object(receiver, limit, value):
                upload, digest = self.upload()
                with self.assertRaisesRegex(ValueError, "Limite"):
                    self.receive(upload, digest)
                self.assertTrue(upload.exists())
                self.assert_preserved()

    def test_tar_rejects_links_sparse_archives_and_duplicates(self):
        for kind, name in ((tarfile.SYMTYPE, "unsafe"), (tarfile.LNKTYPE, "unsafe"),
                           (tarfile.FIFOTYPE, "unsafe"), (tarfile.REGTYPE, "../escape"),
                           (tarfile.REGTYPE, "Dockerfile")):
            with self.subTest(kind=kind, name=name):
                member = tarfile.TarInfo(name)
                member.type = kind
                member.linkname = "../../shared/preserve"
                member.size = 0
                upload, digest = self.upload(archive_bytes(extra=((member, b""),)))
                with self.assertRaises(ValueError):
                    self.receive(upload, digest)
                self.assert_preserved()
        sparse = tarfile.TarInfo("sparse")
        sparse.sparse = [(0, 0)]
        with self.assertRaisesRegex(ValueError, "Entrada não permitida"):
            receiver._safe_members([sparse])

    def test_replaced_upload_is_not_removed_after_deploy(self):
        upload, digest = self.upload()

        def replace(command, **options):
            replacement = self.root / "incoming" / "other.tar"
            replacement.write_bytes(b"replacement")
            replacement.replace(upload)

        with self.assertRaisesRegex(ValueError, "substituído"):
            self.receive(upload, digest, runner=replace)
        self.assertEqual(upload.read_bytes(), b"replacement")

    def test_symlinked_archive_never_reaches_deployer(self):
        upload, digest = self.upload()
        target = self.root / "outside.tar"
        upload.replace(target)
        try:
            upload.symlink_to(target)
        except OSError:
            self.skipTest("Symlinks indisponíveis")
        with self.assertRaisesRegex(ValueError, "simbólico"):
            self.receive(upload, digest)
        self.assert_preserved()

    def test_cli_errors_do_not_reveal_subprocess_output_or_arguments(self):
        stderr = io.StringIO()
        failure = subprocess.CalledProcessError(1, [SECRET], output=SECRET, stderr=SECRET)
        with patch.object(receiver, "receive_release", side_effect=failure), redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as caught:
                receiver.main(["--root", str(self.root), "--environment", "homologacao", "--stack",
                               "--commit", COMMIT, "--archive", "unused", "--archive-sha", "0" * 64])
        self.assertEqual(caught.exception.code, 1)
        self.assertNotIn(SECRET, stderr.getvalue())
        self.assertIn("Recebimento falhou", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
