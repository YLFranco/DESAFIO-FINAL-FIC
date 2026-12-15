"""Router API07 em HTTP real com dependencias de identidade de teste explicitas."""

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
from app.operational.review import ServicoProcessamento
from app.operational.router_review import build_review_router
from tests import test_repository as support
from tests.test_review import GESTOR, REVISOR


class ReviewHTTPTests(unittest.TestCase):
    def test_router_exige_identidade_humana_e_libera_versao_exata(self):
        c = support.RepositorioTests()
        c.setUp()
        self.addCleanup(c.tearDown)
        pedido = c.pedido()
        worker = ServicoProcessamento(c.db)
        worker.transicionar(pedido.protocolo, 1, "em_processamento")
        minuta = worker.salvar_minuta(c.minuta(pedido, criada_em=pedido.criada_em))
        app = create_app()

        def actor(request: Request):
            # Somente fixture; a aplicacao real deve usar a sessao server-side #8.
            result = {"Bearer test-revisor": REVISOR, "Bearer test-gestor": GESTOR}.get(request.headers.get("Authorization"))
            if result is None:
                raise HTTPException(401, detail={"codigo": "VALIDACAO_CONTRATO", "mensagem": "Autenticacao necessaria."})
            return result

        app.include_router(build_review_router(actor, lambda: c.db))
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
        base = f"http://127.0.0.1:{listener.getsockname()[1]}/api/v1/revisoes/individual/{pedido.protocolo}/{minuta.id}/1"

        def request(path="", body=None, token=None):
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = "Bearer " + token
            data = None if body is None else json.dumps(body).encode()
            try:
                response = urlopen(HTTPRequest(base + path, data=data, headers=headers), timeout=5)
            except HTTPError as error:
                response = error
            with response:
                return response.status, json.loads(response.read())

        self.assertEqual(request()[0], 401)
        self.assertEqual(request(token="test-gestor")[0], 403)
        status, consulta = request(token="test-revisor")
        self.assertEqual(status, 200)
        body = dict(esperado_sha256=consulta["sha256"], chave_idempotencia="http-decisao",
                    decisao="aprovada", justificativa="Conferencia humana ficticia HTTP")
        self.assertEqual(request("/decisao", dict(body, revisor_id="G"), "test-revisor")[0], 422)
        status, result = request("/decisao", body, "test-revisor")
        self.assertEqual(status, 200)
        self.assertEqual(result["dados"]["revisor_id"], "R")
        status, result = request("/liberacao", dict(esperado_sha256=consulta["sha256"],
                                                   chave_idempotencia="http-entrega"), "test-revisor")
        self.assertEqual(status, 200)
        self.assertEqual(result["dados"]["resposta"]["texto"], minuta.texto)
        self.assertNotIn("revisor_id", result["dados"]["resposta"])


if __name__ == "__main__":
    unittest.main()
