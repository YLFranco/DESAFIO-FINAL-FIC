"""Rotas reais em servidor isolado; dependência de identidade simulada no teste."""

from datetime import datetime
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fastapi import FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.contracts.v1.enums import Perfil
from app.core.errors import http_error_handler, request_validation_handler
from app.indicators.router import build_indicators_router
from app.persistence.database import Database
from app.persistence.repository import RepositorioOperacional
from app.contracts.v1.models import SolicitacaoCriarV1
from test_api09 import preparar_banco


def create_test_app():
    # Exclusivo do processo de teste, nunca importado por app/main.py.
    app = FastAPI()
    db = Database(Path(os.environ["API09_TEST_DB"]))

    def identidade(x_test_actor: str | None = Header(default=None)):
        if x_test_actor not in {"A", "G", "R"}:
            raise HTTPException(401)
        perfil = {"A": Perfil.CIDADAO, "G": Perfil.GESTOR, "R": Perfil.REVISOR_INDIVIDUAL}[x_test_actor]
        return SimpleNamespace(id=x_test_actor, perfis=frozenset({perfil}))

    app.add_exception_handler(StarletteHTTPException, http_error_handler)
    app.add_exception_handler(RequestValidationError, request_validation_handler)
    app.include_router(build_indicators_router(identidade, lambda: db))
    return app


class Api09HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporario = tempfile.TemporaryDirectory()
        caminho = Path(cls.temporario.name) / "api09.sqlite3"
        db, _ = preparar_banco(caminho)
        # Um registro legado fora da coorte principal: não presumir receipt.
        with patch("app.persistence.repository.agora", return_value=datetime.fromisoformat("2025-03-01T08:00:00-04:00")):
            RepositorioOperacional(db).criar_solicitacao(SolicitacaoCriarV1(
                titular_id="A", solicitante_id="A", vinculo="estudante_maior", mensagem="LEGADO FICTÍCIO",
                categoria="SED09", ano_letivo=None, chave_idempotencia="LEGADO"))
        db.close()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            porta = sock.getsockname()[1]
        cls.url = f"http://127.0.0.1:{porta}"
        env = os.environ.copy()
        env["API09_TEST_DB"] = str(caminho)
        cls.log = tempfile.TemporaryFile()
        cls.processo = subprocess.Popen([sys.executable, "-m", "uvicorn", "test_api09_http:create_test_app", "--factory",
                                         "--app-dir", "tests", "--host", "127.0.0.1", "--port", str(porta), "--log-level", "warning"],
                                        cwd=Path(__file__).resolve().parents[1], env=env, stdout=cls.log, stderr=subprocess.STDOUT)
        for _ in range(150):
            try:
                with urlopen(cls.url + "/openapi.json", timeout=0.2):
                    return
            except (URLError, TimeoutError):
                if cls.processo.poll() is not None:
                    break
                time.sleep(0.05)
        cls.processo.terminate()
        cls.processo.wait(timeout=5)
        cls.log.seek(0)
        raise RuntimeError(cls.log.read().decode("utf-8", errors="replace"))

    @classmethod
    def tearDownClass(cls):
        cls.processo.terminate()
        cls.processo.wait(timeout=5)
        cls.log.close()
        cls.temporario.cleanup()

    def request(self, path="", ator="G", method="GET", **filtros):
        parametros = dict(inicio="2026-12-11T00:00:00-04:00", fim="2026-12-13T00:00:00-04:00",
                          corte="2026-12-13T00:00:00-04:00")
        parametros.update(filtros)
        headers = {"X-Test-Actor": ator} if ator else {}
        req = Request(self.url + "/api/v1/indicadores" + path + "?" + urlencode(parametros), headers=headers, method=method)
        try:
            resposta = urlopen(req, timeout=5)
        except HTTPError as erro:
            resposta = erro
        with resposta:
            return resposta.status, json.loads(resposta.read()), resposta.headers

    def test_apenas_gestor_acessa_ambas_visoes(self):
        for caminho in ("", "/visoes"):
            for ator, esperado in ((None, 401), ("A", 403), ("R", 403), ("G", 200)):
                with self.subTest(caminho=caminho, ator=ator):
                    status, dados, headers = self.request(caminho, ator)
                    self.assertEqual(status, esperado)
                    self.assertNotIn("MENSAGEM PRIVADA", json.dumps(dados))
                    if status == 200:
                        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_rotas_somente_get_e_intervalos_invalidos(self):
        self.assertEqual(self.request(method="POST")[0], 405)
        self.assertEqual(self.request(inicio="2026-12-11T00:00:00")[0], 422)
        self.assertEqual(self.request(fim="2026-12-10T00:00:00-04:00")[0], 422)
        self.assertEqual(self.request(categoria="desconhecida")[0], 422)

    def test_filtros_e_cinco_pares_http_congelados(self):
        status, dados, headers = self.request("/visoes", categoria="SED10", situacao="recebida")
        self.assertEqual(status, 200)
        self.assertEqual(dados["indicadores"]["protocolos_distintos"], 1)
        self.assertEqual(len(dados["visoes"]), 5)
        self.assertEqual(headers["X-Indicadores-Versao"], dados["indicadores"]["versao_dados"])
        for visao in dados["visoes"]:
            self.assertEqual(visao["tabela"], visao["grafico"]["data"]["values"])

    def test_historico_incompleto_tem_diagnostico_sem_numeros_inventados(self):
        status, dados, _ = self.request(inicio="2025-03-01T00:00:00-04:00", fim="2025-03-02T00:00:00-04:00",
                                       corte="2025-03-02T00:00:00-04:00", categoria="SED09")
        self.assertEqual(status, 409)
        self.assertEqual(dados["codigo"], "EXTRACAO_INCOMPLETA")
        self.assertIn("recebimentos_nao_instrumentados", dados["mensagem"])
        self.assertNotIn("protocolos_distintos", dados)


if __name__ == "__main__":
    unittest.main()
