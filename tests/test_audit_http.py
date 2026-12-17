"""Leitura HTTP real, sem endpoint publico de gravacao de auditoria."""

import json
from pathlib import Path
import socket
from threading import Thread
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request as HTTPRequest, urlopen

from fastapi import FastAPI, HTTPException, Request
import uvicorn

from app.operational.audit import EtapaEntrada, ServicoAuditoria
from app.operational.router_audit import build_audit_router
from tests import test_repository as support
from tests.test_audit import CIDADAO, GESTOR, REVISOR


def servir(caso, app, *, porta=0):
    listener = socket.socket()
    if porta:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", porta))
    listener.listen(128)
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical", lifespan="off"))
    thread = Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    thread.start()
    def stop():
        server.should_exit = True
        thread.join(timeout=5)
        listener.close()
    caso.addCleanup(stop)
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.01)
    caso.assertTrue(server.started)
    return f"http://127.0.0.1:{listener.getsockname()[1]}"


class AuditHTTPTests(unittest.TestCase):
    def test_aplicacao_integrada_usa_sessoes_bearer_reais_e_isola_perfis(self):
        from app.core.config import Settings
        from app.main import create_app
        from app.operational.auth import provisionar

        c = support.RepositorioTests()
        c.setUp()
        self.addCleanup(c.tearDown)
        senha = "DADO-FICTICIO-auditoria-2026"
        for identifier, perfil in (("A", "cidadao"), ("R", "revisor_individual"), ("G", "gestor")):
            provisionar(c.db, identifier, "Pessoa ficticia " + identifier, [perfil], senha)
        pedido = c.pedido()
        relatorio = c.relatorio()
        c.repo.salvar_relatorio(relatorio)
        srv = ServicoAuditoria(c.db)
        srv.executar_etapa(EtapaEntrada(
            execucao_id="RUN-HTTP-REAL-I", etapa="extrair", ferramenta="extracao",
            entrada_sha256="a" * 64, protocolo=pedido.protocolo,
        ), lambda session: None)
        srv.executar_etapa(EtapaEntrada(
            execucao_id="RUN-HTTP-REAL-G", etapa="consolidar", ferramenta="relatorio",
            entrada_sha256="b" * 64, relatorio_id=relatorio.id, relatorio_versao=1, ator_id="G",
        ), lambda session: None)
        app = create_app(Settings(database_path=c.db.path, private_path=Path(c.directory.name) / "privado"))
        self.addCleanup(app.state.operational_database.close)
        base = servir(self, app) + "/api/v1"

        def chamada(rota, body=None, token=None, method=None):
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = "Bearer " + token
            dados = None if body is None else json.dumps(body).encode()
            try:
                response = urlopen(HTTPRequest(base + rota, data=dados, headers=headers, method=method), timeout=5)
            except HTTPError as error:
                response = error
            with response:
                return response.status, json.loads(response.read())

        tokens = {}
        for identifier in ("A", "R", "G"):
            status, result = chamada("/auth/login", dict(usuario_id=identifier, senha=senha))
            self.assertEqual(status, 200)
            tokens[identifier] = result["access_token"]
        individual = f"/auditoria/solicitacoes/{pedido.protocolo}"
        gerencial = f"/auditoria/relatorios/{relatorio.id}/1"
        self.assertEqual(chamada(individual)[0], 401)
        self.assertEqual(chamada(gerencial)[0], 401)
        self.assertEqual(chamada(individual, token=tokens["A"])[0], 403)
        self.assertEqual(chamada(gerencial, token=tokens["A"])[0], 403)
        self.assertEqual(chamada(individual, token=tokens["G"])[0], 403)
        self.assertEqual(chamada(gerencial, token=tokens["R"])[0], 403)
        status, result = chamada(individual, token=tokens["R"])
        self.assertEqual(status, 200)
        self.assertEqual([e["detalhes"]["execucao_id"] for e in result["eventos"]], ["RUN-HTTP-REAL-I"])
        status, result = chamada(gerencial, token=tokens["G"])
        self.assertEqual(status, 200)
        self.assertEqual([e["detalhes"]["execucao_id"] for e in result["eventos"]], ["RUN-HTTP-REAL-G"])
        self.assertEqual(result["eventos"][0]["ator_id"], "G")
        self.assertIsNone(result["eventos"][0]["protocolo"])
        self.assertEqual(chamada(individual, token=tokens["R"], method="POST")[0], 405)
        self.assertEqual(chamada(gerencial, token=tokens["G"], method="POST")[0], 405)
        self.assertEqual(set(app.openapi()["paths"]["/api/v1/auditoria/solicitacoes/{protocolo}"]), {"get"})

    def test_leitura_exige_perfil_e_post_nao_existe(self):
        c = support.RepositorioTests()
        c.setUp()
        self.addCleanup(c.tearDown)
        pedido = c.pedido()
        ServicoAuditoria(c.db).executar_etapa(EtapaEntrada(
            execucao_id="RUN-HTTP", etapa="extrair", ferramenta="extracao",
            entrada_sha256="a" * 64, protocolo=pedido.protocolo,
        ), lambda session: None)
        app = FastAPI()

        def actor(request: Request):
            # Fixture explicita; producao deve injetar sessao server-side #8.
            result = {"Bearer R": REVISOR, "Bearer G": GESTOR, "Bearer A": CIDADAO}.get(request.headers.get("Authorization"))
            if result is None:
                raise HTTPException(401, detail={"codigo": "VALIDACAO_CONTRATO", "mensagem": "Autenticacao necessaria."})
            return result

        app.include_router(build_audit_router(actor, lambda: c.db))
        base = servir(self, app) + f"/api/v1/auditoria/solicitacoes/{pedido.protocolo}"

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
