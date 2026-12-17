"""Prevencao de divergencias entre o up da VPS e o ensaio de persistencia."""

from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import check_vps_runtime as runtime
from tests.test_vps_runtime_mounts import CONTAINERS, mounted


class RuntimeEnvTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(runtime, "build_opener"))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.env = Path(directory.name) / "compose.env"
        self.env.write_text("# somente fixture", encoding="utf-8")
        self.files = [self.env, Path(__file__)]
        self.model = {}
        self.mounts = mounted()
        for i, (name, (target, _)) in enumerate(runtime.SERVICES.items()):
            self.model[name] = dict(
                image="ref-" + name, environment={"SYNTHETIC": "private-fixture"},
                ports=[dict(target=int(target.split("/")[0]), published=str(18001+i), host_ip="127.0.0.1")],
                volumes=[dict(type="bind", target=m["Destination"], source=m["Source"]) for m in self.mounts[name]])
        self.model["api"]["environment"].update(EDUORIENTA_APP_ENV="homologacao", EDUORIENTA_APP_COMMIT="a"*40)
        self.active = deepcopy(self.model)

    def make(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(runtime.RuntimeCheck, "model", return_value=self.model):
            check = runtime.RuntimeCheck("eduorienta-homologacao", [Path(__file__)], 10, self.files)
        check.containers = Mock(return_value=CONTAINERS)
        check.compose = Mock()
        check.inspect = self.inspect
        check.health = Mock()
        check.marker = Mock()
        return check

    def inspect(self, identifier, key):
        if key == "Id":
            return identifier
        name = identifier.split("-")[0]
        if key == "Mounts":
            return self.mounts[name]
        if key == "Image":
            return self.active[name]["image"]
        if key == "Config.Env":
            return [f"{k}={v}" for k, v in self.active[name]["environment"].items()]
        raise AssertionError(key)

    def test_arquivo_sem_exportar_e_ordem_preservada(self):
        check = self.make()
        self.assertEqual(check.commit, "a" * 40)
        self.assertEqual(check.ports, {"api": 18001, "ui": 18002, "n8n": 18003})
        self.assertEqual(check.base[4:8], ["--env-file", str(self.env.resolve()), "--env-file", str(Path(__file__).resolve())])

    def test_arquivo_ausente_ou_sobreposicao_do_terminal_interrompe(self):
        with self.assertRaisesRegex(runtime.RuntimeCheckError, "ausente"):
            runtime.RuntimeCheck("eduorienta-homologacao", [Path(__file__)], 10, [self.env.with_suffix(".missing")])
        with patch.object(runtime.RuntimeCheck, "model", side_effect=[self.model, {}]), self.assertRaisesRegex(
                runtime.RuntimeCheckError, "diverge"):
            runtime.RuntimeCheck("eduorienta-homologacao", [Path(__file__)], 10, self.files)

    def test_sem_arquivo_preserva_ambiente_explicito_do_engine(self):
        with patch.dict(os.environ, dict(APP_ENV="homologacao", APP_COMMIT="a"*40,
                                        API_PORT="18001", UI_PORT="18002", N8N_PORT="18003"), clear=True):
            check = runtime.RuntimeCheck("eduorienta-homologacao", [Path(__file__)], 10)
            self.assertNotIn("--env-file", check.base)
            with self.assertRaisesRegex(runtime.RuntimeCheckError, "Projeto"):
                runtime.RuntimeCheck("eduorienta-producao", [Path(__file__)], 10)

    def test_divergencia_interrompe_antes_de_marcadores_ou_reinicio(self):
        for kind in ("image", "port", "mount", "secret", "overlay"):
            with self.subTest(kind=kind):
                check = self.make()
                changed = deepcopy(self.model)
                if kind == "image":
                    changed["ui"]["image"] = "other"
                elif kind == "port":
                    changed["api"]["ports"][0]["published"] = "8800"
                elif kind == "mount":
                    changed["api"]["volumes"][0]["source"] = "/wrong"
                elif kind == "secret":
                    changed["n8n"]["environment"]["SYNTHETIC"] = "different"
                else:
                    self.active["api"]["environment"]["OPENAI_API_KEY"] = "private-fixture"
                check.model = Mock(return_value=changed)
                with self.assertRaisesRegex(runtime.RuntimeCheckError, "diverge") as result:
                    check.exercise(CONTAINERS)
                self.assertNotIn("private-fixture", str(result.exception))
                check.marker.assert_not_called()
                check.compose.assert_not_called()

    def test_revalida_depois_do_restart_e_impede_recriacao(self):
        check = self.make()
        changed = deepcopy(self.model)
        changed["ui"]["image"] = "other"
        check.model = Mock(side_effect=[self.model, changed])
        with self.assertRaisesRegex(runtime.RuntimeCheckError, "diverge"):
            check.exercise(CONTAINERS)
        self.assertEqual([c.args[0][0] for c in check.compose.call_args_list], ["restart"])
        self.assertEqual(check.marker.call_args.args[1], "clean")
