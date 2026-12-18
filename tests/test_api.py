"""Testes HTTP reais com unittest, subprocess e urllib da biblioteca padrao."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID

from app.contracts.v1 import CONTRACTS, CONTRACT_VERSION

ROOT = Path(__file__).resolve().parents[1]


class ApiHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Cada suite tem processo, porta e configuracao proprios.
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        cls.base_url = f"http://127.0.0.1:{port}"
        cls.output = tempfile.TemporaryFile()
        env = os.environ.copy()
        env["EDUORIENTA_APP_ENV"] = "homologacao"
        env["EDUORIENTA_APP_NAME"] = "API01 - teste ficticio"
        env["EDUORIENTA_APP_COMMIT"] = "a" * 40
        cls.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
            cwd=ROOT,
            env=env,
            stdout=cls.output,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                with urlopen(cls.base_url + "/health", timeout=0.5) as response:
                    if response.status == 200:
                        return
            except (URLError, TimeoutError, ConnectionError):
                pass
            if cls.process.poll() is not None:
                break
            time.sleep(0.05)
        cls.process.terminate()
        cls.process.wait(timeout=5)
        cls.output.seek(0)
        log = cls.output.read().decode("utf-8", errors="replace")
        cls.output.close()
        raise RuntimeError("API de teste nao iniciou: " + log)

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        cls.process.wait(timeout=5)
        cls.output.close()

    def request(self, path, payload=None, *, raw=None, method=None):
        data = raw if raw is not None else json.dumps(payload).encode() if payload is not None else None
        request = Request(
            self.base_url + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method=method,
        )
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read()), response.headers

    def test_health_check_usa_configuracao_externa(self):
        status, body, headers = self.request("/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["servico"], "API01 - teste ficticio")
        self.assertEqual(body["ambiente"], "homologacao")
        self.assertEqual(body["commit"], "a" * 40)
        self.assertEqual(body["versao_contratos"], CONTRACT_VERSION)
        UUID(headers["X-Correlation-ID"])

    def test_catalogo_publica_todos_os_contratos(self):
        status, body, _ = self.request("/api/v1/contratos")
        self.assertEqual(status, 200)
        self.assertEqual({item["nome"] for item in body["contratos"]}, set(CONTRACTS))

    def test_exemplos_publicados_validam_e_passam_pelo_http(self):
        for name, model in CONTRACTS.items():
            with self.subTest(contrato=name):
                status, example, _ = self.request(f"/api/v1/contratos/{name}/exemplo")
                self.assertEqual(status, 200)
                model.model_validate(example)
                status, body, _ = self.request(f"/api/v1/contratos/{name}/validar", example)
                self.assertEqual(status, 200)
                self.assertTrue(body["valido"])
                self.assertEqual(body["dados"], model.model_validate(example).model_dump(mode="json"))

    def test_schema_e_openapi_expoem_modelos_versionados(self):
        status, openapi, _ = self.request("/openapi.json")
        self.assertEqual(status, 200)
        for name, model in CONTRACTS.items():
            with self.subTest(contrato=name):
                status, schema, _ = self.request(f"/api/v1/contratos/{name}/schema")
                self.assertEqual(status, 200)
                self.assertEqual(schema["title"], model.__name__)
                self.assertIn(model.__name__, openapi["components"]["schemas"])

    def test_erro_422_padronizado_sem_eco_do_payload(self):
        secret = "SEGREDO-FICTICIO-QUE-NAO-DEVE-VOLTAR"
        status, body, headers = self.request(
            "/api/v1/contratos/solicitacao_criar/validar", {"campo_desconhecido": secret}
        )
        self.assertEqual(status, 422)
        self.assertEqual(body["codigo"], "VALIDACAO_CONTRATO")
        self.assertNotIn(secret, json.dumps(body))
        self.assertEqual(body["correlacao_id"], headers["X-Correlation-ID"])
        self.assertTrue(body["detalhes"])

    def test_json_invalido_tem_erro_padronizado(self):
        status, body, _ = self.request("/api/v1/contratos/solicitacao_criar/validar", raw=b'{"incompleto":')
        self.assertEqual(status, 422)
        self.assertEqual(body["codigo"], "JSON_INVALIDO")

    def test_corpo_deve_ser_objeto(self):
        status, body, _ = self.request("/api/v1/contratos/solicitacao_criar/validar", raw=b'[]')
        self.assertEqual(status, 422)
        self.assertEqual(body["codigo"], "VALIDACAO_CONTRATO")

    def test_contrato_e_rota_ausentes_nao_vazam_excecao(self):
        for path, code in [
            ("/api/v1/contratos/inexistente/schema", "CONTRATO_NAO_ENCONTRADO"),
            ("/inexistente", "ROTA_NAO_ENCONTRADA"),
        ]:
            with self.subTest(path=path):
                status, body, _ = self.request(path)
                self.assertEqual(status, 404)
                self.assertEqual(body["codigo"], code)

    def test_metodo_nao_permitido(self):
        status, body, headers = self.request("/health", {}, method="POST")
        self.assertEqual(status, 405)
        self.assertEqual(body["codigo"], "METODO_NAO_PERMITIDO")
        self.assertIn("GET", headers["Allow"])

    def test_rotas_de_contratos_continuam_disponiveis(self):
        status, body, _ = self.request("/openapi.json")
        self.assertEqual(status, 200)
        self.assertTrue({
            "/health", "/api/v1/contratos", "/api/v1/contratos/{nome}/schema",
            "/api/v1/contratos/{nome}/exemplo", "/api/v1/contratos/{nome}/validar",
        }.issubset(body["paths"]))


if __name__ == "__main__":
    unittest.main()
