"""Leitura HTTP real, sem endpoint publico de gravacao de auditoria."""

import json
import socket
from threading import Thread
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request as HTTPRequest, urlopen

from fastapi import HTTPException, Request
import uvicorn

from app.main import create_app
from app.operational.audit import EtapaEntrada, ServicoAuditoria
from app.operational.router_audit import build_audit_router
from tests import test_repository as support
from tests.test_audit import CIDADAO, GESTOR, REVISOR


class AuditHTTPTests(unittest.TestCase):
    def test_leitura_exige_perfil_e_post_nao_existe(self):
        c = support.RepositorioTests()
        c.setUp()
        self.addCleanup(c.tearDown)
        pedido = c.pedido()
        ServicoAuditoria(c.db).executar_etapa(EtapaEntrada(
            execucao_id="RUN-HTTP", etapa="extrair", ferramenta="extracao",
            entrada_sha256="a" * 64, protocolo=pedido.protocolo,
        ), lambda session: None)
        app = create_app()

        def actor(request: Request):
            # Fixture explicita; producao deve injetar sessao server-side #8.
            result = {"Bearer R": REVISOR, "Bearer G": GESTOR, "Bearer A": CIDADAO}.get(request.headers.get("Authorization"))
            if result is None:
                raise HTTPException(401, detail={"codigo": "VALIDACAO_CONTRATO", "mensagem": "Autenticacao necessaria."})
            return result

        app.include_router(build_audit_router(actor, lambda: c.db))
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        server = uvicorn.Server(uvicorn.Config(app, log_level="critical", lifespan="off"))
        thread = Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
        thread.start()
        def stop():
            server.should_exit = True
            thread.join(timeout=5)
            listener.close()
        self.addCleanup(stop)
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(server.started)
        base = f"http://127.0.0.1:{listener.getsockname()[1]}/api/v1/auditoria/solicitacoes/{pedido.protocolo}"

        def request(token=None, method="GET", suffix=""):
            headers = {} if token is None else {"Authorization": "Bearer " + token}
            try:
                response = urlopen(HTTPRequest(base + suffix, headers=headers, method=method), timeout=5)
            except HTTPError as error:
                response = error
            with response:
                return response.status, json.loads(response.read())

        self.assertEqual(request()[0], 401)
        self.assertEqual(request("A")[0], 403)
        self.assertEqual(request("G")[0], 403)
        status, result = request("R")
        self.assertEqual(status, 200)
        self.assertEqual(result["eventos"][0]["detalhes"]["execucao_id"], "RUN-HTTP")
        self.assertNotIn("entrada", result["eventos"][0]["detalhes"])
        self.assertEqual(request("R", suffix="?limite=101")[0], 422)
        self.assertEqual(request("R", method="POST")[0], 405)


if __name__ == "__main__":
    unittest.main()
