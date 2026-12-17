"""Montagens reais precisam pertencer ao ambiente, mesmo sem escrever fixtures."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import os
import unittest
from unittest.mock import Mock, patch

from scripts import check_vps_runtime as runtime


CONTAINERS = {"api": "api-container", "ui": "ui-container", "n8n": "n8n-container"}
DESTINATIONS = {"api": {"/app/data": "data", "/app/logs": "logs",
                         "/app/private": "private", "/app/index": "chroma"},
                "n8n": {"/home/node/.n8n": "n8n"}}


def mounted(environment="homologacao"):
    mounts = {service: [{"Destination": destination, "Source": f"/srv/eduorienta-{environment}/shared/{name}",
                         "Type": "bind", "RW": True} for destination, name in destinations.items()]
              for service, destinations in DESTINATIONS.items()}
    mounts["ui"] = []
    return mounts


def checker(mounts, environment="homologacao"):
    check = runtime.RuntimeCheck.__new__(runtime.RuntimeCheck)
    check.environment = environment
    def inspect(identifier, field):
        if field != "Mounts":
            raise AssertionError("Teste permite somente inspecao de metadados Mounts.")
        service = next(name for name, container in CONTAINERS.items() if container == identifier)
        return deepcopy(mounts[service])
    check.inspect = Mock(side_effect=inspect)
    return check


class PersistentMountOriginTests(unittest.TestCase):
    def test_aceita_montagens_exatas_em_cada_ambiente_sem_ler_dados_host(self):
        for environment in ("homologacao", "producao"):
            with self.subTest(environment=environment), patch.dict(os.environ, {"SHARED_DIR": "/tmp/nao-confiavel"}):
                check = checker(mounted(environment), environment)
                check.require_mounts(CONTAINERS)
                self.assertEqual(check.inspect.call_args_list,
                                 [((CONTAINERS["api"], "Mounts"),), ((CONTAINERS["ui"], "Mounts"),),
                                  ((CONTAINERS["n8n"], "Mounts"),)])

    def test_recusa_qualquer_diretorio_de_outro_ambiente(self):
        for service, destinations in DESTINATIONS.items():
            for index, destination in enumerate(destinations):
                with self.subTest(service=service, destination=destination):
                    mounts = mounted()
                    mounts[service][index]["Source"] = mounts[service][index]["Source"].replace("homologacao", "producao")
                    with self.assertRaises(runtime.RuntimeCheckError):
                        checker(mounts).require_mounts(CONTAINERS)

    def test_recusa_troca_dos_diretorios_mesmo_com_fontes_distintas_e_gravaveis(self):
        mounts = mounted()
        mounts["api"][0]["Source"], mounts["api"][2]["Source"] = mounts["api"][2]["Source"], mounts["api"][0]["Source"]
        with self.assertRaises(runtime.RuntimeCheckError):
            checker(mounts).require_mounts(CONTAINERS)

    def test_recusa_aliases_lexicais_caminhos_externos_e_tipos_invalidos(self):
        expected = mounted()["api"][0]["Source"]
        for source in (expected + "/", expected.replace("/shared/", "//shared/"),
                       expected.replace("/shared/", "/shared/../shared/"),
                       expected.replace("/shared/", "/shared/./"), "/tmp/link-data", "/tmp/data", "data",
                       expected + "\x00", "", None, 123, {"path": expected}):
            with self.subTest(source=source):
                mounts = mounted()
                mounts["api"][0]["Source"] = source
                with self.assertRaises(runtime.RuntimeCheckError):
                    checker(mounts).require_mounts(CONTAINERS)

    def test_recusa_named_volume_ro_e_rw_que_nao_seja_booleano_true(self):
        for field, values in (("Type", ("volume", "tmpfs", None, "")), ("RW", (False, "true", 1, None, []))):
            for value in values:
                for service in DESTINATIONS:
                    with self.subTest(field=field, value=value, service=service):
                        mounts = mounted()
                        mounts[service][0][field] = value
                        with self.assertRaises(runtime.RuntimeCheckError):
                            checker(mounts).require_mounts(CONTAINERS)

    def test_recusa_montagem_faltante_destino_duplicado_e_origem_compartilhada(self):
        for service in DESTINATIONS:
            for mutation in ("missing", "duplicate", "shared"):
                with self.subTest(service=service, mutation=mutation):
                    mounts = mounted()
                    if mutation == "missing":
                        mounts[service].pop(0)
                    elif mutation == "duplicate":
                        mounts[service].append(deepcopy(mounts[service][0]))
                    else:
                        mounts[service][0]["Source"] = mounts["api"][2]["Source"]
                    with self.assertRaises(runtime.RuntimeCheckError):
                        checker(mounts).require_mounts(CONTAINERS)

    def test_recusa_montagem_extra_que_oculte_banco_anexos_ou_estado_n8n(self):
        for service, destination in (("api", "/app/data/operacional.sqlite3"), ("api", "/app/private/arquivo"),
                                     ("api", "/app"), ("n8n", "/home/node/.n8n/database.sqlite"),
                                     ("n8n", "/home/node")):
            for kind in ("bind", "volume", "tmpfs"):
                with self.subTest(service=service, destination=destination, kind=kind):
                    mounts = mounted()
                    mounts[service].append({"Type": kind, "Destination": destination,
                                            "Source": "/tmp/outro-banco-privado", "RW": True})
                    with self.assertRaises(runtime.RuntimeCheckError):
                        checker(mounts).require_mounts(CONTAINERS)

    def test_permite_apenas_tmpfs_tmp_opcional_sem_ocultar_diretorios_persistentes(self):
        mounts = mounted()
        for service in DESTINATIONS:
            mounts[service].append({"Type": "tmpfs", "Destination": "/tmp", "Source": "", "RW": True})
        checker(mounts).require_mounts(CONTAINERS)
        for field, value in (("Type", "bind"), ("Source", "/tmp/origem-externa"), ("RW", False)):
            with self.subTest(field=field):
                changed = deepcopy(mounts)
                changed["api"][-1][field] = value
                with self.assertRaises(runtime.RuntimeCheckError):
                    checker(changed).require_mounts(CONTAINERS)

    def test_ui_aceita_vazio_ou_tmpfs_tmp_e_recusa_montagens_que_sombreiem_aplicacao(self):
        for allowed in ([], [{"Type": "tmpfs", "Destination": "/tmp", "Source": "", "RW": True}]):
            with self.subTest(allowed=allowed):
                mounts = mounted()
                mounts["ui"] = allowed
                checker(mounts).require_mounts(CONTAINERS)
        for kind in ("bind", "volume", "tmpfs"):
            for destination in ("/app", "/app/ui", "/app/data", "/tmp/filho", "/tmp"):
                with self.subTest(kind=kind, destination=destination):
                    mounts = mounted()
                    mounts["ui"] = [{"Type": kind, "Destination": destination,
                                     "Source": "/tmp/fonte-externa", "RW": True}]
                    with self.assertRaises(runtime.RuntimeCheckError):
                        checker(mounts).require_mounts(CONTAINERS)

    def test_recusa_resposta_inspect_malformada_e_container_ausente(self):
        for value in ({}, None, "Mounts", [None], [42]):
            with self.subTest(value=value):
                mounts = mounted()
                mounts["api"] = value
                with self.assertRaises(runtime.RuntimeCheckError):
                    checker(mounts).require_mounts(CONTAINERS)
        for containers in ({}, {"api": "api-container"}, {"api": None, "n8n": "n8n-container"},
                           {"api": "api-container", "n8n": "n8n-container"}, None):
            with self.subTest(containers=containers), self.assertRaises(runtime.RuntimeCheckError):
                checker(mounted()).require_mounts(containers)

    def test_diagnostico_nao_expoe_origem_inesperada(self):
        mounts = mounted()
        mounts["n8n"][0]["Source"] = "/tmp/diretorio-privado-nao-publicar"
        with self.assertRaises(runtime.RuntimeCheckError) as result:
            checker(mounts).require_mounts(CONTAINERS)
        self.assertNotIn("diretorio-privado-nao-publicar", str(result.exception))


class RuntimeMountGateTests(unittest.TestCase):
    def run_main(self, check):
        with patch.object(runtime.sys, "platform", "linux"), patch.object(runtime, "RuntimeCheck", return_value=check), \
                redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            return runtime.main(["--project-name", "eduorienta-homologacao", "-f", "fixture.yml"])

    def test_verificacao_sem_exercise_exige_origem_real_antes_de_aceitar_stack(self):
        check = Mock()
        check.containers.return_value = CONTAINERS
        self.assertEqual(self.run_main(check), 0)
        check.require_mounts.assert_called_once_with(CONTAINERS)
        check.exercise.assert_not_called()

    def test_mount_incorreto_reprova_cli_mesmo_com_health_e_container_validos(self):
        mounts = mounted()
        mounts["api"][0]["Source"] = "/srv/eduorienta-producao/shared/data"
        check = checker(mounts)
        check.health = Mock()
        check.containers = Mock(return_value=CONTAINERS)
        check.exercise = Mock()
        self.assertEqual(self.run_main(check), 1)
        check.health.assert_called_once_with()
        check.exercise.assert_not_called()


if __name__ == "__main__":
    unittest.main()
