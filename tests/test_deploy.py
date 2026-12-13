"""Exercita implantacao sem Docker, SSH, VPS ou alteracoes nos dados reais."""

from io import BytesIO
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import deploy_vps as deploy


A = "a" * 40
B = "b" * 40


class FakeRunner:
    def __init__(self, fail_build=False):
        self.calls = []
        self.fail_build = fail_build
        self.images = set()

    def __call__(self, command, **options):
        self.calls.append((command, options))
        if command[:3] == ["docker", "image", "inspect"] and command[3] not in self.images:
            raise subprocess.CalledProcessError(1, command)
        if self.fail_build and "build" in command:
            raise subprocess.CalledProcessError(1, command)
        if "build" in command:
            self.images.add(f"eduorienta-api:{options['env']['APP_COMMIT']}")
        return subprocess.CompletedProcess(command, 0)


class TestDeploy(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / "eduorienta-homologacao"
        self.root.mkdir()
        self.patcher = patch.object(deploy, "DEPLOY_BASE", self.base)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.runner = FakeRunner()
        self.health_calls = []
        self.health_results = []
        self.deployment = deploy.Deployment(self.root, "homologacao", 8001,
                                            runner=self.runner, health=self.health)

    def health(self, port, commit, environment):
        self.health_calls.append((port, commit, environment))
        return self.health_results.pop(0) if self.health_results else True

    def release(self, commit):
        release = self.root / "releases" / commit
        (release / "deploy").mkdir(parents=True)
        (release / "deploy" / "compose.yml").write_text("services: {}\n", encoding="utf-8")
        return release

    def install(self, commit):
        return self.deployment.execute(self.release(commit), commit)

    def reset_calls(self):
        self.runner.calls.clear()
        self.health_calls.clear()

    def test_build_health_and_atomic_state_preserve_shared_files(self):
        data = self.root / "shared" / "data"
        data.mkdir(parents=True)
        (data / "sqlite.db").write_bytes(b"dados existentes")
        release = self.release(A)
        workflows = release / "workflows" / "n8n"
        workflows.mkdir(parents=True)
        (workflows / "coordenador.json").write_bytes(b'{"name":"coordenador"}')
        result = self.deployment.execute(release, A)
        self.assertEqual(A, result["current"]["commit"])
        self.assertIsNone(result["previous"])
        self.assertEqual(result, json.loads((self.root / "state.json").read_text(encoding="utf-8")))
        commands = [call[0] for call in self.runner.calls]
        self.assertEqual(["docker", "image", "inspect", f"eduorienta-api:{A}"], commands[0])
        self.assertEqual(["build", "api"], commands[1][-2:])
        self.assertEqual(["up", "-d", "--no-deps", "--no-build", "api"], commands[2][-5:])
        self.assertEqual([(8001, A, "homologacao")], self.health_calls)
        for _, options in self.runner.calls[1:]:
            self.assertTrue(options["check"])
            self.assertEqual(str(self.root / "shared"), options["env"]["SHARED_DIR"])
            self.assertEqual(A, options["env"]["APP_COMMIT"])
        self.assertEqual(b"dados existentes", (data / "sqlite.db").read_bytes())
        manifest = json.loads((release / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual([dict(path="workflows/n8n/coordenador.json",
                               sha256=hashlib.sha256(b'{"name":"coordenador"}').hexdigest())],
                         manifest["n8n_workflows"])
        self.assertFalse(list(self.root.glob(".state.json.*")))

    def test_failed_health_restores_current_release_and_preserves_state(self):
        old_state = self.install(A)
        self.reset_calls()
        self.health_results = [False, True]
        with self.assertRaisesRegex(deploy.DeployError, "versao anterior restaurada"):
            self.install(B)
        self.assertEqual(old_state, self.deployment.state())
        self.assertEqual([B, A], [call[1] for call in self.health_calls])
        commands = [call[0] for call in self.runner.calls]
        self.assertEqual(["build", "api"], commands[1][-2:])
        self.assertIn(str(self.root / "releases" / B / "deploy" / "compose.yml"), commands[2])
        self.assertEqual(["docker", "image", "inspect", f"eduorienta-api:{A}"], commands[3])
        self.assertIn(str(self.root / "releases" / A / "deploy" / "compose.yml"), commands[4])

    def test_initial_failure_stops_api_without_deleting_shared_storage(self):
        storage = self.root / "shared" / "logs"
        storage.mkdir(parents=True)
        (storage / "existing.log").write_bytes(b"preservar")
        self.health_results = [False]
        with self.assertRaisesRegex(deploy.DeployError, "API inicial parada"):
            self.install(A)
        self.assertEqual(["stop", "api"], self.runner.calls[-1][0][-2:])
        self.assertFalse((self.root / "state.json").exists())
        self.assertEqual(b"preservar", (storage / "existing.log").read_bytes())
        self.assertFalse(any("down" in call[0] or "-v" in call[0] for call in self.runner.calls))

    def test_build_failure_never_stops_or_replaces_running_api(self):
        old_state = self.install(A)
        self.reset_calls()
        self.runner.fail_build = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.install(B)
        self.assertEqual(2, len(self.runner.calls))
        self.assertEqual([], self.health_calls)
        self.assertEqual(old_state, self.deployment.state())

    def test_explicit_rollback_uses_previous_compose_and_existing_image(self):
        self.install(A)
        self.install(B)
        self.reset_calls()
        result = self.deployment.execute(rollback=True)
        self.assertEqual(A, result["current"]["commit"])
        self.assertEqual(B, result["previous"]["commit"])
        self.assertEqual(["docker", "image", "inspect", f"eduorienta-api:{A}"], self.runner.calls[0][0])
        self.assertFalse(any("build" in call[0] for call in self.runner.calls))
        self.assertIn(str(self.root / "releases" / A / "deploy" / "compose.yml"), self.runner.calls[1][0])
        self.assertEqual(str(self.root / "shared"), self.runner.calls[1][1]["env"]["SHARED_DIR"])

    def test_failed_rollback_restores_version_that_was_running(self):
        self.install(A)
        original = self.install(B)
        self.reset_calls()
        self.health_results = [False, True]
        with self.assertRaisesRegex(deploy.DeployError, "versao anterior restaurada"):
            self.deployment.execute(rollback=True)
        self.assertEqual([A, B], [call[1] for call in self.health_calls])
        self.assertEqual(original, self.deployment.state())

    def test_failed_restoration_reports_manual_intervention(self):
        self.install(A)
        self.health_results = [False, False]
        with self.assertRaisesRegex(deploy.DeployError, "Intervencao manual necessaria"):
            self.install(B)
        self.assertEqual(A, self.deployment.state()["current"]["commit"])

    def test_rollback_without_previous_does_not_run_docker(self):
        with self.assertRaisesRegex(deploy.DeployError, "versao anterior"):
            self.deployment.execute(rollback=True)
        self.assertEqual([], self.runner.calls)

    def test_rejects_unsafe_root_release_and_commit_before_docker(self):
        for root in (Path("relative"), self.base, self.root / "child"):
            with self.subTest(root=root), self.assertRaises(deploy.DeployError):
                deploy.Deployment(root, "homologacao", 8001)
        release = self.release(A)
        for path, commit in ((release, "abc"), (release, B), (self.base / A, A), (Path(A), A)):
            with self.subTest(path=path, commit=commit), self.assertRaises(deploy.DeployError):
                self.deployment.execute(path, commit)
        self.assertEqual([], self.runner.calls)

    def test_state_cannot_change_shared_port_or_point_outside_release_tree(self):
        record = self.deployment.record(self.release(A), A)
        for modification in ({"port": 9999}, {"release": str(self.base)}, {"environment": "producao"}):
            with self.subTest(modification=modification):
                deploy.atomic_json(self.root / "state.json", dict(schema_version=1,
                                   current=dict(record, **modification), previous=None))
                with self.assertRaises(deploy.DeployError):
                    self.deployment.execute(rollback=True)
        self.assertEqual([], self.runner.calls)

    def test_existing_manifest_cannot_be_silently_replaced(self):
        release = self.release(A)
        (release / "manifest.json").write_text('{"commit":"alterado"}', encoding="utf-8")
        with self.assertRaisesRegex(deploy.DeployError, "difere do seu manifesto"):
            self.deployment.execute(release, A)
        self.assertEqual([], self.runner.calls)

    def test_same_commit_rerun_and_promotion_reuse_approved_image(self):
        self.install(A)
        self.reset_calls()
        self.deployment.execute(self.root / "releases" / A, A)
        production = self.base / "eduorienta-producao"
        release = production / "releases" / A
        (release / "deploy").mkdir(parents=True)
        (release / "deploy" / "compose.yml").write_text("services: {}\n", encoding="utf-8")
        promotion = deploy.Deployment(production, "producao", 8002,
                                       runner=self.runner, health=self.health)
        result = promotion.execute(release, A)
        self.assertEqual(A, result["current"]["commit"])
        self.assertEqual("producao", result["current"]["environment"])
        self.assertEqual({f"eduorienta-api:{A}"}, self.runner.images)
        self.assertEqual(2, sum(call[0][:3] == ["docker", "image", "inspect"] for call in self.runner.calls))
        self.assertFalse(any("build" in call[0] for call in self.runner.calls))
        self.assertEqual([(8001, A, "homologacao"), (8002, A, "producao")], self.health_calls)

    def test_image_inspection_timeout_does_not_rebuild_or_replace_running_api(self):
        self.install(A)
        self.reset_calls()

        def timed_out(command, **options):
            self.runner.calls.append((command, options))
            raise subprocess.TimeoutExpired(command, options["timeout"])

        self.deployment.runner = timed_out
        with self.assertRaises(subprocess.TimeoutExpired):
            self.deployment.execute(self.root / "releases" / A, A)
        self.assertEqual(1, len(self.runner.calls))
        self.assertEqual([], self.health_calls)
        self.assertEqual(A, self.deployment.state()["current"]["commit"])

    def test_symlinked_shared_directory_is_rejected(self):
        target = self.base / "outside"
        target.mkdir()
        link = self.root / "shared"
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("Criacao de symlinks indisponivel neste sistema")
        try:
            with self.assertRaisesRegex(deploy.DeployError, "Link simbolico"):
                self.install(A)
            self.assertEqual([], self.runner.calls)
        finally:
            link.unlink()


class TestHealth(unittest.TestCase):
    def result(self, body):
        response = BytesIO(json.dumps(body).encode())
        response.status = 200
        return response

    def test_health_requires_commit_environment_and_ok(self):
        with patch.object(deploy, "urlopen", return_value=self.result(
                dict(status="ok", commit=A, ambiente="homologacao"))):
            self.assertTrue(deploy.wait_for_health(8001, A, "homologacao", timeout=1))
        for body in (dict(status="ok", commit=B, ambiente="homologacao"),
                     dict(status="ok", commit=A, ambiente="producao"),
                     dict(status="ok", ambiente="homologacao")):
            with self.subTest(body=body), patch.object(deploy, "urlopen", return_value=self.result(body)), \
                    patch.object(deploy.time, "monotonic", side_effect=[0, 0, 2]), \
                    patch.object(deploy.time, "sleep"):
                self.assertFalse(deploy.wait_for_health(8001, A, "homologacao", timeout=1))


if __name__ == "__main__":
    unittest.main()
