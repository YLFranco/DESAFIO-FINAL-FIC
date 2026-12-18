"""Contrato transacional da stack, sem Docker/VPS ou dados operacionais."""

from contextlib import nullcontext
from copy import deepcopy
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import deploy_stack as deploy


A, B, C = (letter * 40 for letter in "abc")
PIN = "n8nio/n8n:1.123.4"
SECRET = "fixture-secret-never-log"


def image_id(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class FakeClock:
    def __init__(self):
        self.now = 0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeDocker:
    def __init__(self):
        self.calls, self.images, self.active = [], {}, {}
        self.fail_build = self.fail_up = self.fail_schema = None
        self.fail_pull = False
        self.config_mutation = None
        self.source_mutation = self.effective_mutation = None
        self.expand_env_file = self.fail_reference = False
        self.reference_models = []
        self.private_environment = {"N8N_ENCRYPTION_KEY": SECRET}
        self.health_results, self.health_calls = [], []
        self.labels = {}
        self.api_keys = {}
        self.leak = False
        self.cadastro_commits = set()
        self.cadastro_key = ""
        self.active_cadastro = False

    def seed(self, commit):
        for service in ("api", "ui"):
            identifier = image_id(service + commit)
            self.images[f"eduorienta-{service}:{commit}"] = identifier
            self.images[f"eduorienta-homologacao-{service}:{commit}"] = identifier
            self.images[identifier] = identifier
        identifier = image_id(PIN)
        self.images[PIN] = self.images[identifier] = identifier

    def activate(self, commit):
        self.seed(commit)
        self.active = {service: self.images[PIN if service == "n8n" else f"eduorienta-{service}:{commit}"]
                       for service in deploy.SERVICES}

    def health(self, record):
        self.health_calls.append(record["commit"])
        return self.health_results.pop(0) if self.health_results else True

    def effective_compose(self, options):
        env, release = options["env"], options["cwd"]
        shared = Path(env["SHARED_DIR"])
        config = {"name": "eduorienta-" + env["APP_ENV"], "services": {},
                  "networks": {"default": {"name": "eduorienta-" + env["APP_ENV"] + "_default", "driver": "bridge"}}}
        mounts = {"api": {"/app/data": "data", "/app/logs": "logs", "/app/private": "private", "/app/index": "chroma"},
                  "ui": {}, "n8n": {"/home/node/.n8n": "n8n"}}
        environments = {
            "api": {"EDUORIENTA_APP_ENV": env["APP_ENV"], "EDUORIENTA_APP_COMMIT": env["APP_COMMIT"],
                    "EDUORIENTA_DATABASE_PATH": "/app/data/operacional.sqlite3", "EDUORIENTA_PRIVATE_PATH": "/app/private",
                    "EDUORIENTA_INDEX_PATH": "/app/index", "EDUORIENTA_ACERVO_FICTICIO": "",
                    "EDUORIENTA_N8N_ORIENTACAO_URL": "http://n8n:5678/webhook/eduorienta/orientacoes",
                    "OPENAI_API_KEY": "", "EDUORIENTA_N8N_CHAVE_API": "", "EDUORIENTA_N8N_CHAVE_EVENTO": ""},
            "ui": {"EDUORIENTA_APP_ENV": env["APP_ENV"], "EDUORIENTA_API_URL": "http://api:8000", "EDUORIENTA_API_TIMEOUT": "5",
                   "EDUORIENTA_UI_PERFIS_DEMO": "false", "HOME": "/tmp"},
            "n8n": {"TZ": "America/Cuiaba", "GENERIC_TIMEZONE": "America/Cuiaba", "N8N_ENFORCE_SETTINGS_FILE_PERMISSIONS": "true",
                    "N8N_LOG_LEVEL": "warn", "N8N_LOG_OUTPUT": "console", "N8N_DIAGNOSTICS_ENABLED": "false"},
        }
        if env["APP_COMMIT"] in self.cadastro_commits:
            for name in ("api", "ui"):
                environments[name][deploy.CADASTRO_KEY] = ""
        for service in deploy.SERVICES:
            config["services"][service] = {
                "image": env[service.upper() + "_IMAGE"],
                "user": "1000:1000" if service == "n8n" else "10001:10001", "restart": "unless-stopped",
                "environment": environments[service], "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"],
                "networks": {"default": None}, "tmpfs": ["/tmp"],
                "healthcheck": {"test": ["CMD", "health"], "interval": "10s", "retries": 6},
                "ports": [{"target": {"api": 8000, "ui": 8501, "n8n": 5678}[service],
                           "published": env[service.upper() + "_PORT"], "host_ip": "127.0.0.1", "protocol": "tcp", "mode": "ingress"}],
                "volumes": [{"type": "bind", "source": str(shared / name), "target": target,
                             "bind": {"create_host_path": True}} for target, name in mounts[service].items()],
            }
            if service == "n8n":
                config["services"][service].update(env_file=[{"path": env["N8N_ENV_FILE"], "required": True}],
                                                    logging={"driver": "local", "options": {"max-size": "10m", "max-file": "3"}})
            else:
                config["services"][service].update(read_only=True, build={"context": release,
                    "dockerfile": "Dockerfile" if service == "api" else "Dockerfile.ui"})
        config["services"]["ui"]["depends_on"] = {"api": {"condition": "service_healthy", "required": True}}
        if self.config_mutation:
            self.config_mutation(config)
        return config

    def __call__(self, command, **options):
        self.calls.append((command, options))
        commit = options["env"]["APP_COMMIT"]
        result, code = "", 0
        if command[:3] == ["docker", "image", "inspect"]:
            if "{{json .Config.Labels}}" in command:
                return subprocess.CompletedProcess(command, 0, stdout=json.dumps(self.labels))
            value = self.images.get(command[-1])
            code, result = (0, json.dumps(value)) if value else (1, SECRET)
        elif command[:2] == ["docker", "inspect"]:
            matches = [service for service in deploy.SERVICES if command[-1] == hashlib.sha256(service.encode()).hexdigest()]
            if "{{json .Config.Env}}" in command:
                name = matches[0]
                values = dict(self.api_keys) if name == "api" else {}
                if self.active_cadastro and name in ("api", "ui"):
                    values[deploy.CADASTRO_KEY] = self.cadastro_key
                result = json.dumps([k + "=" + v for k, v in values.items()])
            else:
                result = json.dumps(self.active[matches[0]])
        elif command[:2] == ["docker", "pull"]:
            if self.fail_pull:
                code, result = 1, SECRET
            else:
                identifier = image_id(command[-1])
                self.images[command[-1]] = self.images[identifier] = identifier
        elif "config" in command:
            if "--format" in command:
                compose_file = Path(command[command.index("--file") + 1])
                if compose_file.name.startswith(".stack-env-model."):
                    self.reference_models.append(compose_file.read_text(encoding="utf-8"))
                    result = json.dumps({"services": {"n8n": {"environment": dict(deploy.N8N_ENVIRONMENT, **self.private_environment)}}})
                    code = 1 if self.fail_reference else 0
                else:
                    config = self.effective_compose(options)
                    if command.count("--env-file") > 1:
                        config["services"]["api"]["environment"].update(self.api_keys)
                        if commit in self.cadastro_commits:
                            for name in ("api", "ui"):
                                config["services"][name]["environment"][deploy.CADASTRO_KEY] = self.cadastro_key
                        if self.leak:
                            config["services"]["ui"]["healthcheck"]["test"].append(SECRET)
                    if "--no-interpolate" in command:
                        if commit in self.cadastro_commits:
                            for name in ("api", "ui"):
                                config["services"][name]["environment"][deploy.CADASTRO_KEY] = "${" + deploy.CADASTRO_KEY + ":-}"
                        if not self.config_mutation:
                            config["services"]["n8n"]["env_file"] = [{"path": "${N8N_ENV_FILE:?required}", "required": True}]
                        if self.source_mutation:
                            self.source_mutation(config)
                    else:
                        if self.expand_env_file:
                            config["services"]["n8n"]["environment"].update(self.private_environment)
                            del config["services"]["n8n"]["env_file"]
                        if self.effective_mutation:
                            self.effective_mutation(config)
                    result = json.dumps(config)
        elif "build" in command:
            if self.fail_build == commit:
                code, result = 1, SECRET
            else:
                self.seed(commit)
        elif "run" in command:
            code = 1 if self.fail_schema == commit else 0
        elif "up" in command:
            self.active_cadastro = commit in self.cadastro_commits
            for service in deploy.SERVICES:
                self.active[service] = self.images[options["env"][service.upper() + "_IMAGE"]]
                if self.fail_up == commit:
                    code, result = 1, SECRET
                    break  # A falha pode ocorrer depois de trocar somente a API.
        elif "ps" in command:
            result = hashlib.sha256(command[-1].encode()).hexdigest() if command[-1] in self.active else ""
        elif "stop" in command:
            self.active.clear()
        return subprocess.CompletedProcess(command, code, stdout=result, stderr=SECRET)


class StackDeploymentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / "eduorienta-homologacao"
        secrets = self.root / "secrets"
        secrets.mkdir(parents=True)
        self.config = dict(api_port=18001, ui_port=18501, n8n_port=15678, n8n_image=PIN)
        self.write_config()
        (secrets / "n8n.env").write_text("N8N_ENCRYPTION_KEY=" + SECRET + "\n", encoding="utf-8")
        for name in ("data", "logs", "private", "chroma", "n8n"):
            (self.root / "shared" / name).mkdir(parents=True)
        self.database = self.root / "shared" / "data" / "operacional.sqlite3"
        self.database.write_bytes(b"fixture-preexisting-database")
        self.docker = FakeDocker()
        self.engine = self.new_engine()

    def write_config(self):
        (self.root / "secrets" / "deploy.json").write_text(json.dumps(self.config), encoding="utf-8")

    def new_engine(self, **options):
        return deploy.StackDeployment(self.root, "homologacao", expected_base=self.base,
                                      runner=self.docker, health=self.docker.health,
                                      check_permissions=False, **options)

    def release(self, commit):
        release = self.root / "releases" / commit
        for name in deploy.REQUIRED_FILES:
            path = release / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture:" + name, encoding="utf-8")
        workflow = release / "workflows" / "n8n" / "fixture.json"
        workflow.parent.mkdir(parents=True)
        workflow.write_text('{"active":false,"name":"fixture"}', encoding="utf-8")
        return release

    def install(self, commit):
        return self.engine.execute(self.release(commit), commit)

    def commands(self, word):
        return [(command, options) for command, options in self.docker.calls if word in command]

    def reset(self):
        self.docker.calls.clear()
        self.docker.health_calls.clear()

    def assert_no_switch(self):
        self.assertFalse(self.commands("up"))
        self.assertFalse(self.commands("stop"))

    def test_build_pull_schema_precede_switch_and_manifest_records_sources(self):
        state = self.install(A)
        words = [command for command, _ in self.docker.calls]
        indexes = {word: next(i for i, cmd in enumerate(words) if word in cmd)
                   for word in ("build", "pull", "run", "up")}
        self.assertLess(indexes["build"], indexes["pull"])
        self.assertLess(indexes["pull"], indexes["run"])
        self.assertLess(indexes["run"], indexes["up"])
        self.assertEqual(state["schema_version"], 2)
        self.assertIsNone(state["previous"])
        self.assertEqual(state, deploy.read_json(self.root / "stack-state.json"))
        manifest = deploy.read_json(Path(state["current"]["release"]) / "stack-manifest.json")
        self.assertEqual(manifest["api_commit"], A)
        self.assertEqual(manifest["ui_commit"], A)
        self.assertEqual(manifest["images"], state["current"]["images"])
        self.assertIn("Dockerfile.ui", manifest["files"])
        self.assertIn("deploy/compose.vps.yml", manifest["files"])
        self.assertEqual(manifest["n8n_exports"][0]["path"], "workflows/n8n/fixture.json")
        serialized = json.dumps(manifest)
        self.assertNotIn(str(self.root), serialized)
        self.assertNotIn(SECRET, serialized)
        self.assertNotIn("imported", serialized)
        self.assertEqual(self.database.read_bytes(), b"fixture-preexisting-database")
        self.assertFalse((self.root / "state.json").exists())
        build_environment = self.commands("build")[0][1]["env"]
        self.assertEqual(build_environment["API_IMAGE"], "eduorienta-homologacao-api:" + A)
        self.assertEqual(build_environment["UI_IMAGE"], "eduorienta-homologacao-ui:" + A)
        for _, options in self.commands("up") + self.commands("run"):
            self.assertEqual(options["env"]["API_IMAGE"], state["current"]["images"]["api"])
            self.assertEqual(options["env"]["UI_IMAGE"], state["current"]["images"]["ui"])

    def test_build_failure_never_switches_or_changes_state(self):
        old = self.install(A)
        self.reset()
        self.docker.fail_build = B
        with self.assertRaises(deploy.DeployError) as error:
            self.install(B)
        self.assertNotIn(SECRET, str(error.exception))
        self.assert_no_switch()
        self.assertEqual(old, self.engine.state())
        self.assertFalse((self.root / "releases" / B / "stack-manifest.json").exists())

    def test_pull_failure_never_switches(self):
        self.install(A)
        self.reset()
        self.docker.fail_pull = True
        with self.assertRaises(deploy.DeployError):
            self.install(B)
        self.assert_no_switch()

    def test_partial_up_failure_restores_all_services_and_health_then_still_fails(self):
        old = self.install(A)
        self.reset()
        self.docker.fail_up = B
        with self.assertRaisesRegex(deploy.DeployError, "estado preservado"):
            self.install(B)
        self.assertEqual([options["env"]["APP_COMMIT"] for _, options in self.commands("up")], [B, A])
        self.assertEqual(self.docker.health_calls, [A])
        self.assertEqual(self.docker.active, old["current"]["images"])
        self.assertEqual(self.engine.state(), old)

    def test_failed_health_restores_current_and_failed_restore_is_explicit(self):
        old = self.install(A)
        self.reset()
        self.docker.health_results = [False, False]
        with self.assertRaisesRegex(deploy.DeployError, "restauracao falharam"):
            self.install(B)
        self.assertEqual(self.docker.health_calls, [B, A])
        self.assertEqual(self.engine.state(), old)

    def test_first_failure_stops_only_three_services_never_deletes_data(self):
        self.docker.health_results = [False]
        with self.assertRaises(deploy.DeployError):
            self.install(A)
        stops = self.commands("stop")
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0][0][-3:], list(deploy.SERVICES))
        for command, _ in self.docker.calls:
            self.assertNotIn("down", command)
            self.assertNotIn("volume", command)
            self.assertNotIn("rm", command)
        self.assertFalse((self.root / "stack-state.json").exists())
        self.assertTrue(self.database.exists())

    def test_atomic_state_write_failure_restores_runtime_and_preserves_previous_bytes(self):
        old = self.install(A)
        state_path = self.root / "stack-state.json"
        before = state_path.read_bytes()
        self.reset()
        with patch.object(deploy.os, "replace", side_effect=OSError(SECRET)):
            with self.assertRaises(deploy.DeployError) as error:
                self.install(B)
        self.assertNotIn(SECRET, str(error.exception))
        self.assertEqual(state_path.read_bytes(), before)
        self.assertEqual(self.docker.active, old["current"]["images"])
        self.assertEqual(self.docker.health_calls, [B, A])
        self.assertFalse(list(self.root.glob(".stack-state.json.*")))

    def test_fsync_failure_after_replace_reconciles_old_state_and_runtime(self):
        old = self.install(A)
        before = (self.root / "stack-state.json").read_bytes()
        self.reset()
        actual_fsync = deploy.fsync_directory
        failed = []
        def once(path):
            if path == self.root and not failed:
                failed.append(True)
                # A falha e posterior ao commit point, nao antes de os.replace.
                self.assertEqual(deploy.read_json(self.root / "stack-state.json")["current"]["commit"], B)
                raise OSError(SECRET)
            actual_fsync(path)
        with patch.object(deploy, "fsync_directory", side_effect=once):
            with self.assertRaisesRegex(deploy.DeployError, "estado preservado"):
                self.install(B)
        self.assertEqual((self.root / "stack-state.json").read_bytes(), before)
        self.assertEqual(self.docker.active, old["current"]["images"])
        self.assertEqual(self.docker.health_calls, [B, A])

    def test_first_state_fsync_failure_removes_only_own_state_and_stops_services(self):
        actual_fsync = deploy.fsync_directory
        failed = []
        def once(path):
            if path == self.root and not failed:
                failed.append(True)
                raise OSError(SECRET)
            actual_fsync(path)
        with patch.object(deploy, "fsync_directory", side_effect=once):
            with self.assertRaisesRegex(deploy.DeployError, "estado preservado"):
                self.install(A)
        self.assertFalse((self.root / "stack-state.json").exists())
        self.assertFalse(self.docker.active)
        self.assertTrue(self.database.exists())

    def test_failed_state_reconciliation_reports_manual_intervention_without_claim(self):
        self.install(A)
        actual_fsync = deploy.fsync_directory
        def failure(path):
            if path == self.root:
                raise OSError(SECRET)
            actual_fsync(path)
        with patch.object(deploy, "fsync_directory", side_effect=failure):
            with self.assertRaises(deploy.DeployError) as error:
                self.install(B)
        self.assertIn("intervencao manual", str(error.exception))
        self.assertNotIn("estado preservado", str(error.exception))
        self.assertNotIn(SECRET, str(error.exception))

    def test_reconciliation_never_overwrites_unknown_state(self):
        original = self.install(A)
        unknown = dict(original, arbitrary="fixture")
        deploy.atomic_json(self.root / "stack-state.json", unknown)
        before = (self.root / "stack-state.json").read_bytes()
        with self.assertRaisesRegex(deploy.DeployError, "inesperado"):
            self.engine.restore_state(original, original["current"])
        self.assertEqual((self.root / "stack-state.json").read_bytes(), before)

    def test_manifest_atomic_creation_never_overwrites_an_existing_release(self):
        path = self.root / "fixture-manifest.json"
        deploy.atomic_json(path, {"original": True}, immutable=True)
        before = path.read_bytes()
        with self.assertRaises(FileExistsError):
            deploy.atomic_json(path, {"original": False}, immutable=True)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(list(self.root.glob(".fixture-manifest.json.*")))

    @unittest.skipUnless(os.name != "nt", "Lock flock Linux")
    def test_real_lock_refuses_concurrent_deploy_and_releases_after_error(self):
        with deploy.deployment_lock(self.root):
            with self.assertRaisesRegex(deploy.DeployError, "andamento"):
                with deploy.deployment_lock(self.root):
                    self.fail("Segundo lock nao pode ser adquirido")
        with self.assertRaises(ValueError):
            with deploy.deployment_lock(self.root):
                raise ValueError("fixture")
        with deploy.deployment_lock(self.root):
            pass

    def test_private_api_env_survives_rollback_without_leaking_to_build_or_manifest(self):
        key = "SYNTHETIC-" + "a"*36
        for name, filename in deploy.API_KEYS.items():
            (self.root / "secrets" / filename).write_text(name+"="+key+name+"\n", encoding="ascii")
            self.docker.api_keys[name] = key + name
        self.engine = self.new_engine()
        self.install(A)
        self.install(B)
        state = self.engine.execute(rollback=True)
        self.assertEqual(state["current"]["commit"], A)
        for command, options in self.docker.calls:
            self.assertNotIn(key, str((command, options["env"])))
            if "up" in command:
                self.assertEqual(command.count("--env-file"), 4)
            if "build" in command or "run" in command:
                self.assertEqual(command.count("--env-file"), 1)
        self.assertNotIn(key, json.dumps(state))
        for p in (self.root / "releases").glob("*/stack-manifest.json"):
            self.assertNotIn(key, p.read_text(encoding="utf-8"))
        (self.root / "secrets" / "openai.env").unlink()
        self.reset()
        with self.assertRaises(deploy.DeployError):
            self.new_engine().execute(rollback=True)
        self.assert_no_switch()

    def test_cadastro_adota_chave_privada_compartilhada_e_restaura_release_anterior(self):
        self.install(A)
        self.docker.cadastro_commits.add(B)
        key = "SYNTHETIC-cadastro-" + "c" * 32
        secret = self.root / "secrets" / "cadastro-origem.env"
        secret.write_text(f"{deploy.CADASTRO_KEY}={key}\n", encoding="ascii")
        self.docker.cadastro_key = key
        self.engine = self.new_engine()
        result = self.install(B)
        self.assertEqual(result["current"]["commit"], B)
        self.assertTrue(self.docker.active_cadastro)
        result = self.engine.execute(rollback=True)
        self.assertEqual(result["current"]["commit"], A)
        self.assertFalse(self.docker.active_cadastro)
        for command, options in self.docker.calls:
            self.assertNotIn(key, str((command, options["env"])))
            if "build" in command or "run" in command:
                self.assertNotIn(str(secret), command)

    def test_cadastro_sem_chave_para_antes_do_build_e_da_troca(self):
        self.docker.cadastro_commits.add(A)
        with self.assertRaisesRegex(deploy.DeployError, "cadastro-origem.env"):
            self.install(A)
        self.assert_no_switch()
        self.assertFalse(self.commands("build"))

    def test_cadastro_recusa_declaracao_unilateral_antes_do_build(self):
        self.docker.cadastro_commits.add(A)
        key = "SYNTHETIC-cadastro-" + "d" * 32
        secret = self.root / "secrets" / "cadastro-origem.env"
        secret.write_text(f"{deploy.CADASTRO_KEY}={key}\n", encoding="ascii")
        self.docker.source_mutation = lambda model: model["services"]["ui"]["environment"].pop(deploy.CADASTRO_KEY)
        self.engine = self.new_engine()
        with self.assertRaises(deploy.DeployError):
            self.install(A)
        self.assert_no_switch()
        self.assertFalse(self.commands("build"))

    def test_chat_requires_different_inbound_and_service_credentials(self):
        private = self.root / "secrets"
        value = "SYNTHETIC-" + "b"*36
        (private / "n8n-evento.env").write_text("EDUORIENTA_N8N_CHAVE_EVENTO="+value, encoding="ascii")
        with self.assertRaisesRegex(deploy.DeployError, "distintas"):
            self.new_engine()
        (private / "n8n-api.env").write_text("EDUORIENTA_N8N_CHAVE_API="+value, encoding="ascii")
        with self.assertRaisesRegex(deploy.DeployError, "distintas"):
            self.new_engine()
        self.assert_no_switch()

    def test_refuse_extra_settings_and_interpolation_outside_api(self):
        path = self.root / "secrets" / "openai.env"
        for value in ("", "x\nCOMPOSE_FILE=other", "abc$HOME", "a b", "x"*1500):
            path.write_text("OPENAI_API_KEY="+value, encoding="ascii")
            with self.assertRaises(deploy.DeployError):
                self.new_engine()
        path.write_text("OPENAI_API_KEY=fake", encoding="ascii")
        self.docker.api_keys["OPENAI_API_KEY"] = "fake"
        self.docker.leak = True
        with self.assertRaises(deploy.DeployError):
            self.new_engine().execute(self.release(A), A)
        self.assert_no_switch()
        self.assertFalse(self.commands("build"))

    def test_manual_ui_revision_from_image_label(self):
        self.docker.activate(A)
        self.docker.labels["org.opencontainers.image.revision"] = B
        path = self.release(A)
        self.engine.execute(path, A, adopt=True)
        manifest = deploy.read_json(path / "stack-manifest.json")
        self.assertEqual((manifest["api_commit"], manifest["ui_commit"]), (A, B))

    def test_rollback_requires_original_images_and_never_builds_or_pulls(self):
        self.install(A)
        self.install(B)
        self.reset()
        result = self.engine.execute(rollback=True)
        self.assertEqual(result["current"]["commit"], A)
        self.assertEqual(result["previous"]["commit"], B)
        self.assertFalse(self.commands("build"))
        self.assertFalse(self.commands("pull"))
        self.assertEqual(self.docker.health_calls, [A])
        self.assertEqual(self.commands("up")[0][0][-3:], list(deploy.SERVICES))
        self.assertIn("--no-build", self.commands("up")[0][0])
        self.assertIn("--wait", self.commands("up")[0][0])

    def test_redeploy_same_sha_reuses_immutable_manifest_and_images(self):
        old = self.install(A)
        path = self.root / "releases" / A / "stack-manifest.json"
        before = path.read_bytes()
        self.reset()
        result = self.engine.execute(path.parent, A)
        self.assertEqual(result, old)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.commands("build"))
        self.assertFalse(self.commands("pull"))

    def test_schema_refusal_before_switch_or_state_change(self):
        old = self.install(A)
        self.reset()
        self.docker.fail_schema = B
        with self.assertRaises(deploy.DeployError):
            self.install(B)
        self.assert_no_switch()
        self.assertEqual(self.engine.state(), old)
        schema_command = next(command for command, options in self.commands("run") if options["env"]["APP_COMMIT"] == B)
        self.assertIn("-T", schema_command)
        self.assertIn("--no-deps", schema_command)
        self.assertIn("Database", schema_command[-1])
        self.assertIn("LATEST_SCHEMA_VERSION", schema_command[-1])
        self.assertNotIn(".migrate(", schema_command[-1])

    def test_current_schema_refusal_prevents_candidate_switch_even_if_candidate_compatible(self):
        old = self.install(A)
        active = dict(self.docker.active)
        before = (self.root / "stack-state.json").read_bytes()
        self.reset()
        self.docker.fail_schema = A
        with self.assertRaises(deploy.DeployError):
            self.install(B)
        self.assert_no_switch()
        self.assertEqual(self.engine.state(), old)
        self.assertEqual(self.docker.active, active)
        self.assertEqual((self.root / "stack-state.json").read_bytes(), before)
        self.assertFalse(self.engine.restoring)
        self.assertEqual([options["env"]["APP_COMMIT"] for _, options in self.commands("run")], [A])

    def test_rollback_schema_refusal_never_switches(self):
        self.install(A)
        old = self.install(B)
        self.reset()
        self.docker.fail_schema = A
        with self.assertRaises(deploy.DeployError):
            self.engine.execute(rollback=True)
        self.assert_no_switch()
        self.assertEqual(self.engine.state(), old)

    def test_missing_original_image_id_fails_closed(self):
        self.install(A)
        old = self.install(B)
        self.reset()
        del self.docker.images[old["previous"]["images"]["api"]]
        with self.assertRaises(deploy.DeployError):
            self.engine.execute(rollback=True)
        self.assert_no_switch()
        self.assertFalse(self.commands("build"))
        self.assertEqual(self.engine.state(), old)

    def test_retagging_from_another_environment_cannot_change_rollback_images(self):
        self.install(A)
        old = self.install(B)
        for service in ("api", "ui"):
            for prefix in ("eduorienta-", "eduorienta-homologacao-", "eduorienta-producao-"):
                self.docker.images[prefix + service + ":" + A] = image_id("retagged-" + service)
        self.reset()
        result = self.engine.execute(rollback=True)
        self.assertEqual(result["current"]["images"], old["previous"]["images"])
        self.assertEqual(self.docker.active, old["previous"]["images"])
        self.assertEqual(self.commands("up")[0][1]["env"]["API_IMAGE"], old["previous"]["images"]["api"])
        production = dict(result["current"], environment="producao", images={})
        self.assertEqual(self.engine.image_reference(production, "api"), "eduorienta-producao-api:" + A)

    def test_n8n_pinned_id_is_reused_even_if_original_tag_moves(self):
        self.install(A)
        self.install(B)
        self.docker.images[PIN] = image_id("moving-registry-tag")
        self.reset()
        state = self.engine.execute(rollback=True)
        self.assertEqual(self.commands("up")[0][1]["env"]["N8N_IMAGE"], state["current"]["images"]["n8n"])
        self.assertFalse(self.commands("pull"))

    def test_changed_n8n_version_is_refused_before_commands(self):
        self.install(A)
        self.config["n8n_image"] = "n8nio/n8n:2.0.0"
        self.write_config()
        engine = self.new_engine()
        self.reset()
        with self.assertRaisesRegex(deploy.DeployError, "migracao manual"):
            engine.execute(self.release(B), B)
        self.assertFalse(self.docker.calls)

    def test_changed_content_of_same_n8n_pin_is_refused_before_switch(self):
        old = self.install(A)
        self.reset()
        original = self.docker.__class__.__call__
        def runner(command, **options):
            result = original(self.docker, command, **options)
            if command[:2] == ["docker", "pull"]:
                identifier = image_id("different-n8n-binary-same-version-tag")
                self.docker.images[PIN] = self.docker.images[identifier] = identifier
            return result
        self.engine.runner = runner
        with self.assertRaisesRegex(deploy.DeployError, "Mudanca de imagem n8n"):
            self.install(B)
        self.assert_no_switch()
        self.assertEqual(self.engine.state(), old)

    def test_adopt_checks_three_services_without_build_pull_up_or_stop(self):
        release = self.release(A)
        self.docker.activate(A)
        for service in ("api", "ui"):
            del self.docker.images[f"eduorienta-homologacao-{service}:{A}"]
        result = self.engine.execute(release, A, adopt=True)
        self.assertEqual(result["current"]["commit"], A)
        self.assertEqual(self.docker.health_calls, [A])
        self.assertEqual(len(self.commands("ps")), 6)
        self.assert_no_switch()
        self.assertFalse(self.commands("build"))
        self.assertFalse(self.commands("pull"))
        self.assertTrue((release / "stack-manifest.json").exists())

    def test_failed_adoption_preserves_manual_stack_and_has_no_state(self):
        release = self.release(A)
        self.docker.activate(A)
        active = dict(self.docker.active)
        self.docker.active["ui"] = image_id("unknown")
        with self.assertRaises(deploy.DeployError):
            self.engine.execute(release, A, adopt=True)
        self.assert_no_switch()
        self.assertEqual(self.docker.active["api"], active["api"])
        self.assertFalse((release / "stack-manifest.json").exists())
        self.assertFalse((self.root / "stack-state.json").exists())

    def test_adoption_missing_images_and_existing_state_are_rejected(self):
        release = self.release(A)
        with self.assertRaises(deploy.DeployError):
            self.engine.execute(release, A, adopt=True)
        self.assert_no_switch()
        self.docker.activate(A)
        self.engine.execute(release, A, adopt=True)
        self.reset()
        with self.assertRaises(deploy.DeployError):
            self.engine.execute(release, A, adopt=True)
        self.assertFalse(self.docker.calls)

    def test_bad_config_keys_ports_and_image_pin_are_rejected(self):
        cases = [dict(extra=SECRET), dict(api_port=True), dict(ui_port=18001),
                 dict(n8n_port=1023), dict(n8n_port=65536), dict(n8n_image="n8nio/n8n:latest"),
                 dict(n8n_image="n8nio/n8n:1"), dict(n8n_image="n8nio/n8n:stable")]
        original = dict(self.config)
        for change in cases:
            with self.subTest(change=change):
                self.config = dict(original, **change)
                self.write_config()
                with self.assertRaises(deploy.DeployError) as error:
                    self.new_engine()
                self.assertNotIn(SECRET, str(error.exception))
        self.assertFalse(self.docker.calls)

    def test_config_is_private_and_process_environment_cannot_override_it(self):
        with patch.dict(os.environ, {"APP_ENV": "producao", "API_PORT": "19999", "COMPOSE_FILE": "/host/evil",
                                     "DOCKER_HOST": "tcp://untrusted", "N8N_ENCRYPTION_KEY": SECRET}):
            state = self.install(A)
        for command, options in self.docker.calls:
            self.assertEqual(options["env"]["APP_ENV"], "homologacao")
            self.assertEqual(options["env"]["API_PORT"], "18001")
            self.assertNotIn("DOCKER_HOST", options["env"])
            self.assertNotIn("COMPOSE_FILE", options["env"])
            self.assertNotIn(SECRET, json.dumps(options["env"]))
            self.assertEqual(options["stdout"], subprocess.PIPE)
            self.assertEqual(options["stderr"], subprocess.PIPE)
            if command[:2] == ["docker", "compose"]:
                self.assertEqual(command[command.index("--env-file") + 1], os.devnull)
        result = deploy.public_result(state, "deploy")
        self.assertEqual(set(result), {"environment", "commit", "previous", "mode"})
        self.assertNotIn("ports", json.dumps(result))

    def test_state_invalid_unknown_keys_and_tampered_release_are_rejected(self):
        state = self.install(A)
        state_path = self.root / "stack-state.json"
        cases = [dict(state, schema_version=1), dict(state, unexpected=True), dict(state, current=None)]
        wrong_ports = deepcopy(state)
        wrong_ports["current"]["ports"]["api"] = 19999
        cases.append(wrong_ports)
        wrong_environment = deepcopy(state)
        wrong_environment["current"]["environment"] = "producao"
        cases.append(wrong_environment)
        for invalid in cases:
            with self.subTest(invalid=invalid):
                deploy.atomic_json(state_path, invalid)
                self.reset()
                with self.assertRaises(deploy.DeployError):
                    self.engine.execute(rollback=True)
                self.assertFalse(self.docker.calls)
        deploy.atomic_json(state_path, state)
        (Path(state["current"]["release"]) / "Dockerfile.ui").write_text("tampered", encoding="utf-8")
        with self.assertRaisesRegex(deploy.DeployError, "manifesto diverge"):
            self.engine.state()

    def test_json_duplicate_keys_and_manifest_tampering_are_rejected(self):
        config = self.root / "secrets" / "deploy.json"
        config.write_text('{"api_port":18001,"api_port":18002}', encoding="utf-8")
        with self.assertRaises(deploy.DeployError):
            self.new_engine()
        self.write_config()
        state = self.install(A)
        path = Path(state["current"]["release"]) / "stack-manifest.json"
        manifest = deploy.read_json(path)
        manifest["ui_commit"] = B
        deploy.atomic_json(path, manifest)
        self.reset()
        with self.assertRaises(deploy.DeployError):
            self.engine.execute(Path(state["current"]["release"]), A)
        self.assertFalse(self.docker.calls)

    def test_missing_data_is_not_created_or_migrated(self):
        self.database.unlink()
        self.reset()
        with self.assertRaises(deploy.DeployError):
            self.install(A)
        self.assertFalse(self.database.exists())
        self.assertFalse(self.docker.calls)

    def test_paths_commit_and_release_escape_are_rejected(self):
        release = self.release(A)
        for path, commit in ((release, B), (release, "short"), (self.root / "outside", A)):
            with self.subTest(path=path, commit=commit), self.assertRaises(deploy.DeployError):
                self.engine.execute(path, commit)
        with self.assertRaises(deploy.DeployError):
            deploy.validate_root(self.root, "producao", self.base)
        self.assertFalse(self.docker.calls)

    def test_symlinks_state_secrets_release_and_data_are_refused(self):
        if os.name == "nt":
            self.skipTest("Criacao de symlink requer privilegio Windows; exercitado no CI Linux")
        release = self.release(A)
        target = self.root / "fixture"
        target.write_text("fixture", encoding="utf-8")
        for path in (self.root / "stack-state.json", self.root / "secrets" / "deploy.json",
                     release / "extra-link", self.database):
            with self.subTest(path=path):
                original = path.read_bytes() if path.exists() else None
                if path.exists():
                    path.unlink()
                path.symlink_to(target)
                with self.assertRaises(deploy.DeployError):
                    if path.name == "deploy.json":
                        self.new_engine()
                    else:
                        self.engine.execute(release, A)
                path.unlink()
                if original is not None:
                    path.write_bytes(original)
        self.assertFalse(self.docker.calls)

    @unittest.skipUnless(os.name != "nt", "Permissoes POSIX")
    def test_private_permissions_require_root_owner_and_exact_modes(self):
        secrets = self.root / "secrets"
        secrets.chmod(0o700)
        for path in secrets.iterdir():
            path.chmod(0o600)
        if os.geteuid() == 0:
            deploy.StackDeployment(self.root, "homologacao", expected_base=self.base, check_permissions=True)
        (secrets / "n8n.env").chmod(0o644)
        with self.assertRaisesRegex(deploy.DeployError, "dono root"):
            deploy.StackDeployment(self.root, "homologacao", expected_base=self.base, check_permissions=True)

    def test_compose_privilege_mount_network_and_build_escapes_are_refused_before_build(self):
        mutations = [
            lambda c: c["services"]["api"].update(privileged=True),
            lambda c: c["services"]["api"]["environment"].update(EDUORIENTA_N8N_ORIENTACAO_URL="https://example.org"),
            lambda c: c["services"]["ui"]["environment"].update(EDUORIENTA_N8N_CHAVE_EVENTO=SECRET),
            lambda c: c["services"]["api"].update(command=["unexpected"]),
            lambda c: c["services"]["api"].update(entrypoint=["unexpected"]),
            lambda c: c["services"]["api"].update(user="0:0"),
            lambda c: c["services"]["api"].update(cap_add=["SYS_ADMIN"]),
            lambda c: c["services"]["api"].update(network_mode="host"),
            lambda c: c["services"]["api"].update(pid="host"),
            lambda c: c["services"]["api"].update(devices=["/dev/sda"]),
            lambda c: c["services"]["api"]["volumes"][0].update(source="/var/run/docker.sock"),
            lambda c: c["services"]["api"]["build"].update(context="/etc"),
            lambda c: c["services"]["api"]["build"].update(ssh=["default"]),
            lambda c: c["services"]["api"]["ports"][0].update(host_ip="0.0.0.0"),
            lambda c: c["services"]["n8n"].update(env_file=[{"path": "/etc/shadow", "required": True}]),
            lambda c: c["services"]["ui"].update(read_only=False),
            lambda c: c["networks"]["default"].update(external=True),
            lambda c: c["networks"]["default"].update(ipam={"driver": "external"}),
            lambda c: c.update(secrets={"private": {"file": "/etc/shadow"}}),
            lambda c: c["services"].update(extra=deepcopy(c["services"]["api"])),
        ]
        release = self.release(A)
        for index, mutation in enumerate(mutations):
            with self.subTest(index=index):
                self.docker.config_mutation = mutation
                self.reset()
                with self.assertRaisesRegex(deploy.DeployError, "contrato restrito"):
                    self.engine.execute(release, A)
                self.assertFalse(self.commands("build"))
                self.assert_no_switch()
        self.assertFalse((self.root / "stack-state.json").exists())

    def test_compose_v5_observed_defaults_are_accepted_without_relaxing_policy(self):
        def normalize(config):
            config["networks"]["default"]["ipam"] = {}
            for service in config["services"].values():
                service.update(command=None, entrypoint=None)
            del config["services"]["n8n"]["env_file"][0]["required"]
        self.docker.config_mutation = normalize
        self.assertEqual(self.install(A)["current"]["commit"], A)

    def test_compose_v2_expanded_private_environment_matches_native_trusted_model(self):
        self.docker.expand_env_file = True
        self.docker.private_environment["N8N_HOST"] = "fixture.example.invalid"
        state = self.install(A)
        self.assertEqual(state["current"]["commit"], A)
        self.assertTrue(self.docker.reference_models)
        for raw in self.docker.reference_models:
            model = json.loads(raw)
            self.assertEqual(set(model["services"]), {"n8n"})
            self.assertEqual(model["services"]["n8n"]["environment"], deploy.N8N_ENVIRONMENT)
            self.assertEqual(model["services"]["n8n"]["env_file"],
                             [{"path": str(self.root / "secrets" / "n8n.env"), "required": True}])
            self.assertNotIn(SECRET, raw)
            self.assertNotIn("fixture.example.invalid", raw)
        source_commands = self.commands("--no-interpolate")
        self.assertTrue(source_commands)
        for command, _ in source_commands:
            self.assertIn("--no-normalize", command)
            self.assertIn("--no-env-resolution", command)
            self.assertIn("--no-path-resolution", command)
        self.assertFalse(list((self.root / "secrets").glob(".stack-env-model.*")))
        self.assertNotIn(SECRET, json.dumps(state))
        self.assertNotIn(SECRET, (self.root / "releases" / A / "stack-manifest.json").read_text(encoding="utf-8"))

    def test_expanded_environment_extra_keys_and_changed_values_are_refused(self):
        release = self.release(A)
        self.docker.expand_env_file = True
        mutations = [lambda c: c["services"]["n8n"]["environment"].update(UNEXPECTED=SECRET),
                     lambda c: c["services"]["n8n"]["environment"].update(N8N_ENCRYPTION_KEY="different"),
                     lambda c: c["services"]["n8n"]["environment"].pop("N8N_ENCRYPTION_KEY")]
        for index, mutation in enumerate(mutations):
            with self.subTest(index=index):
                self.docker.effective_mutation = mutation
                self.reset()
                with self.assertRaises(deploy.DeployError) as error:
                    self.engine.execute(release, A)
                self.assertNotIn(SECRET, str(error.exception))
                self.assertFalse(self.commands("build"))
                self.assert_no_switch()
                self.assertFalse(list((self.root / "secrets").glob(".stack-env-model.*")))

    def test_env_file_source_override_extra_file_and_environment_override_are_refused(self):
        release = self.release(A)
        self.docker.expand_env_file = True
        mutations = [
            lambda c: c["services"]["n8n"]["env_file"][0].update(path="/etc/untrusted.env"),
            lambda c: c["services"]["n8n"]["env_file"].append({"path": "/etc/untrusted.env"}),
            lambda c: c["services"]["n8n"]["env_file"][0].update(required=False),
            lambda c: c["services"]["n8n"]["env_file"][0].update(format="raw"),
            lambda c: c["services"]["n8n"]["environment"].update(N8N_ENCRYPTION_KEY=SECRET),
            lambda c: c["services"]["n8n"]["environment"].update(TZ="unexpected"),
            lambda c: c["services"]["api"].update(env_file=[{"path": "/etc/untrusted.env"}]),
        ]
        for index, mutation in enumerate(mutations):
            with self.subTest(index=index):
                self.docker.source_mutation = mutation
                self.reset()
                with self.assertRaises(deploy.DeployError) as error:
                    self.engine.execute(release, A)
                self.assertNotIn(SECRET, str(error.exception))
                self.assertFalse(self.commands("build"))
                self.assert_no_switch()
                self.assertFalse(self.commands("--quiet"))
                self.assertEqual(len(self.commands("--no-interpolate")), 1)
        self.assertFalse(self.docker.reference_models)

    def test_trusted_environment_reference_failure_cleans_its_file_and_keeps_stack(self):
        old = self.install(A)
        self.docker.expand_env_file = True
        self.docker.fail_reference = True
        self.reset()
        with self.assertRaises(deploy.DeployError) as error:
            self.install(B)
        self.assertNotIn(SECRET, str(error.exception))
        self.assertFalse(list((self.root / "secrets").glob(".stack-env-model.*")))
        self.assert_no_switch()
        self.assertEqual(self.engine.state(), old)

    def test_global_deadline_limits_each_command_and_refuses_new_work_after_expiry(self):
        clock = FakeClock()
        engine = self.new_engine(clock=clock, normal_budget=10, recovery_budget=5)
        record = engine.record(self.release(A), A)
        engine.run(["docker", "pull", PIN], record, timeout=60)
        self.assertEqual(self.docker.calls[-1][1]["timeout"], 10)
        clock.advance(4)
        engine.run(["docker", "pull", PIN], record, timeout=60)
        self.assertEqual(self.docker.calls[-1][1]["timeout"], 6)
        engine.run(["docker", "pull", PIN], record, timeout=3)
        self.assertEqual(self.docker.calls[-1][1]["timeout"], 3)
        clock.advance(6)
        count = len(self.docker.calls)
        with self.assertRaisesRegex(deploy.DeployError, "Prazo global"):
            engine.run(["docker", "pull", PIN], record)
        self.assertEqual(len(self.docker.calls), count)

    def test_deadline_exhausted_during_build_preserves_stack_without_opening_reserve(self):
        old = self.install(A)
        self.reset()
        clock = FakeClock()
        engine = self.new_engine(clock=clock, normal_budget=10, recovery_budget=5)
        def runner(command, **options):
            result = self.docker(command, **options)
            if "build" in command:
                clock.advance(11)
            return result
        engine.runner = runner
        with self.assertRaisesRegex(deploy.DeployError, "Prazo global"):
            engine.execute(self.release(B), B)
        self.assertFalse(engine.restoring)
        self.assert_no_switch()
        self.assertEqual(engine.state(), old)

    def test_deadline_during_switch_opens_separate_bounded_recovery_reserve(self):
        old = self.install(A)
        self.reset()
        clock = FakeClock()
        engine = self.new_engine(clock=clock, normal_budget=10, recovery_budget=7)
        def runner(command, **options):
            result = self.docker(command, **options)
            if "up" in command and options["env"]["APP_COMMIT"] == B:
                clock.advance(11)
            return result
        engine.runner = runner
        with self.assertRaisesRegex(deploy.DeployError, "estado preservado"):
            engine.execute(self.release(B), B)
        self.assertTrue(engine.restoring)
        self.assertEqual(engine.deadline, 18)
        switch_index = next(index for index, (command, options) in enumerate(self.docker.calls)
                            if "up" in command and options["env"]["APP_COMMIT"] == B)
        restores = [(command, options) for command, options in self.docker.calls[switch_index + 1:]
                    if options["env"]["APP_COMMIT"] == A]
        self.assertTrue(restores)
        self.assertTrue(all(options["timeout"] <= 7 for _, options in restores))
        self.assertEqual(engine.state(), old)
        self.assertEqual(self.docker.active, old["current"]["images"])

    def test_exhausted_recovery_budget_reports_manual_intervention(self):
        old = self.install(A)
        self.reset()
        clock = FakeClock()
        engine = self.new_engine(clock=clock, normal_budget=10, recovery_budget=7)
        def runner(command, **options):
            result = self.docker(command, **options)
            if "up" in command and options["env"]["APP_COMMIT"] == B:
                clock.advance(11)
            elif engine.restoring:
                clock.advance(8)
            return result
        engine.runner = runner
        with self.assertRaises(deploy.DeployError) as error:
            engine.execute(self.release(B), B)
        self.assertIn("intervencao manual", str(error.exception))
        self.assertNotIn("estado preservado", str(error.exception))
        self.assertEqual(engine.state(), old)

    def test_signal_during_switch_restores_and_repeated_signal_cannot_reenter_recovery(self):
        old = self.install(A)
        self.reset()
        previous = signal.getsignal(signal.SIGTERM)
        seen = []
        def runner(command, **options):
            result = self.docker(command, **options)
            if "up" in command:
                seen.append(self.engine.restoring)
                signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
            return result
        self.engine.runner = runner
        with deploy.recoverable_signals(self.engine):
            with self.assertRaisesRegex(deploy.DeployError, "estado preservado"):
                self.install(B)
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)
        self.assertEqual(seen, [False, True])
        self.assertEqual(self.engine.state(), old)
        self.assertEqual(self.docker.active, old["current"]["images"])

    def test_signal_before_switch_leaves_stack_running_without_recovery(self):
        old = self.install(A)
        self.reset()
        def runner(command, **options):
            if "build" in command:
                signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
            return self.docker(command, **options)
        self.engine.runner = runner
        with deploy.recoverable_signals(self.engine):
            with self.assertRaisesRegex(deploy.DeployError, "sinal operacional"):
                self.install(B)
        self.assert_no_switch()
        self.assertFalse(self.engine.restoring)
        self.assertEqual(self.engine.state(), old)

    def test_cli_output_contains_only_public_summary_and_sanitizes_failures(self):
        release = self.release(A)
        with patch.object(deploy.sys, "platform", "linux"), patch.object(deploy, "validate_root"), \
                patch.object(deploy, "deployment_lock", return_value=nullcontext()), \
                patch.object(deploy, "StackDeployment", return_value=self.engine):
            out, err = StringIO(), StringIO()
            args = ["--root", str(self.root), "--environment", "homologacao", "--release", str(release), "--commit", A]
            with patch("sys.stdout", out), patch("sys.stderr", err):
                self.assertEqual(deploy.main(args), 0)
            self.assertEqual(json.loads(out.getvalue()), {"environment": "homologacao", "commit": A, "previous": None, "mode": "deploy"})
            self.assertEqual(err.getvalue(), "")
            self.docker.fail_build = B
            release_b = self.release(B)
            args[args.index("--release") + 1] = str(release_b)
            args[-1] = B
            out, err = StringIO(), StringIO()
            with patch("sys.stdout", out), patch("sys.stderr", err):
                self.assertEqual(deploy.main(args), 1)
            self.assertEqual(out.getvalue(), "")
            self.assertNotIn(SECRET, err.getvalue())
            self.assertIn("saida privada omitida", err.getvalue())

    def test_checker_is_trusted_sibling_with_explicit_environment_and_no_persistence(self):
        release = self.release(A)
        self.docker.activate(A)
        original_health = self.engine.health
        self.engine.health = None
        try:
            self.engine.execute(release, A, adopt=True)
        finally:
            self.engine.health = original_health
        checker = [(cmd, opts) for cmd, opts in self.docker.calls if cmd[0] == deploy.sys.executable]
        self.assertEqual(len(checker), 1)
        command, options = checker[0]
        self.assertEqual(Path(command[2]), Path(deploy.__file__).with_name("check_vps_runtime.py"))
        self.assertNotIn(str(release / "scripts" / "check_vps_runtime.py"), command)
        self.assertNotIn("--exercise-persistence", command)
        self.assertEqual(options["env"]["N8N_ENV_FILE"], str(self.root / "secrets" / "n8n.env"))
        self.assertEqual(Path(command[command.index("--timeout") - 1]), Path(deploy.__file__).with_name("deploy_stack.images.yml"))


if __name__ == "__main__":
    unittest.main()
