"""Rotas de máquina e contratos humanos com HTTP real e perfis da API06."""

from datetime import timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
from threading import Thread
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import uvicorn

from app.contracts.v1.enums import Perfil
from app.core.config import Settings
from app.main import create_app
from app.persistence.models import utc_now
from tests.test_api06 import FIXTURES, SENHA_TESTE, preparar
from tests.test_workflows import Orientacoes, ROOT, catalogo


def requisicao(base, rota, dados=None, headers=None):
    cabecalhos = dict(headers or {})
    if isinstance(dados, dict):
        cabecalhos["Content-Type"] = "application/json"
        dados = json.dumps(dados).encode()
    try:
        resposta = urlopen(Request(base + rota, data=dados, headers=cabecalhos), timeout=40)
    except HTTPError as erro:
        resposta = erro
    with resposta:
        corpo = resposta.read()
        try:
            return resposta.status, json.loads(corpo)
        except json.JSONDecodeError:
            return resposta.status, None


def aguardar_http(base, rota, iniciar, segundos=20):
    limite = time.monotonic() + segundos
    while iniciar() and time.monotonic() < limite:
        try:
            with urlopen(base + rota, timeout=1) as resposta:
                if resposta.status == 200:
                    return
        except URLError:
            time.sleep(0.05)
    raise RuntimeError("Servidor local não ficou disponível.")


class BaseWorkflowHTTP:
    def setUp(self):
        temporario = tempfile.TemporaryDirectory()
        self.addCleanup(temporario.cleanup)
        self.pasta = Path(temporario.name)
        self.segredo_api = secrets.token_urlsafe(32)
        caminho_fontes = self.pasta / "orientacoes.json"
        caminho_fontes.write_text(Orientacoes(itens=catalogo().itens[:1]).model_dump_json(), encoding="utf-8")
        app = create_app(Settings(
            database_path=self.pasta / "operacional.sqlite3", private_path=self.pasta / "privado",
            workflow_token=self.segredo_api, workflow_orientacoes=caminho_fontes,
        ))
        database = app.state.operational_database
        self.addCleanup(database.close)
        database.migrate()
        self.a = preparar(database)
        self.gestor = preparar(database, "QA-ATOR-G", Perfil.GESTOR)
        self.revisor = preparar(database, "QA-ATOR-R", Perfil.REVISOR_INDIVIDUAL)

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        self.base = f"http://127.0.0.1:{listener.getsockname()[1]}"
        servidor = uvicorn.Server(uvicorn.Config(app, log_level="critical", lifespan="off", ws="none"))
        thread = Thread(target=lambda: servidor.run(sockets=[listener]), daemon=True)
        thread.start()

        def parar():
            servidor.should_exit = True
            thread.join(timeout=5)
            listener.close()

        self.addCleanup(parar)
        aguardar_http(self.base, "/health", thread.is_alive)
        self.acesso_api = {"X-EduOrienta-Workflow": self.segredo_api}

    def api(self, rota, dados=None, headers=None):
        return requisicao(self.base, "/api/v1" + rota, dados, headers)

    def login(self, ator):
        status, resultado = self.api("/auth/login", {"usuario_id": ator.id, "senha": SENHA_TESTE})
        self.assertEqual(status, 200)
        return {"Authorization": "Bearer " + resultado["access_token"]}

    def registrar(self, cidadao):
        status, pedido = self.api("/solicitacoes", {
            "titular_id": self.a.id, "solicitante_id": self.a.id, "vinculo": "estudante_maior",
            "mensagem": "DADO FICTÍCIO — execução dos workflows", "categoria": "SED10", "ano_letivo": 2027,
            "chave_idempotencia": secrets.token_hex(16),
        }, cidadao)
        self.assertEqual(status, 200)
        return pedido["protocolo"]

    def anexar(self, protocolo, cidadao):
        nome = "QA-ENT-06_entrada_estruturada.json"
        dados = (FIXTURES / nome).read_bytes()
        parametros = urlencode({"nome": nome, "formato": "json"})
        status, _ = self.api(f"/solicitacoes/{protocolo}/anexos?{parametros}", dados, {
            **cidadao, "X-Content-SHA256": sha256(dados).hexdigest(), "Idempotency-Key": secrets.token_hex(16),
        })
        self.assertEqual(status, 200)

    def pendente(self, fluxo):
        status, fila = self.api("/workflows/eventos?limite=20", headers=self.acesso_api)
        self.assertEqual(status, 200)
        return next(item["evento_id"] for item in fila["eventos"] if item["fluxo"] == fluxo)

    def solicitar_relatorio(self, gestor):
        instante = utc_now()
        consulta = urlencode({
            "inicio": (instante - timedelta(hours=1)).isoformat(),
            "fim": (instante + timedelta(hours=1)).isoformat(),
            "corte": (instante + timedelta(hours=1)).isoformat(),
        })
        status, dados = self.api("/indicadores?" + consulta, headers=gestor)
        self.assertEqual(status, 200)
        status, pedido = self.api("/workflows/gerencial/solicitacoes", {
            "recorte": dados["recorte"], "versao_dados": dados["versao_dados"], "chave_idempotencia": "QA-REL",
        }, gestor)
        self.assertEqual(status, 202)
        return pedido["evento_id"], dados


class WorkflowsHTTPTests(BaseWorkflowHTTP, unittest.TestCase):
    def test_credenciais_independentes_e_contrato_fechado(self):
        """API06 e credencial de máquina têm papéis separados."""
        humano = self.login(self.a)
        self.registrar(humano)
        rota = "/workflows/atendimento/executar"
        evento = self.pendente("atendimento")
        self.assertEqual(self.api(rota, {"evento_id": evento}, humano)[0], 401)
        self.assertEqual(self.api(rota, {"evento_id": evento, "decisao": "aprovada"}, self.acesso_api)[0], 422)
        self.assertEqual(self.api("/auth/me", headers=self.acesso_api)[0], 401)
        self.assertEqual(self.api("/workflows/gerencial/solicitacoes", {}, self.acesso_api)[0], 401)
        self.assertEqual(self.api(rota, {"evento_id": evento}, self.acesso_api)[0], 200)


@unittest.skipUnless(os.getenv("EDUORIENTA_N8N_BIN"), "Binário n8n ausente. Defina EDUORIENTA_N8N_BIN.")
class WorkflowsN8nTests(BaseWorkflowHTTP, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.binario = os.environ["EDUORIENTA_N8N_BIN"]
        self.segredo_webhook = secrets.token_urlsafe(32)
        with socket.socket() as reserva, socket.socket() as broker:
            reserva.bind(("127.0.0.1", 0))
            broker.bind(("127.0.0.1", 0))
            porta = reserva.getsockname()[1]
            porta_broker = broker.getsockname()[1]
        self.base_n8n = f"http://127.0.0.1:{porta}"
        self.env_n8n = dict(
            os.environ, N8N_USER_FOLDER=str(self.pasta / "n8n"), N8N_HOST="127.0.0.1",
            N8N_LISTEN_ADDRESS="127.0.0.1", N8N_PORT=str(porta), N8N_PROTOCOL="http",
            N8N_RUNNERS_BROKER_PORT=str(porta_broker),
            N8N_DIAGNOSTICS_ENABLED="false", N8N_VERSION_NOTIFICATIONS_ENABLED="false",
            N8N_TEMPLATES_ENABLED="false", N8N_LOG_LEVEL="info", N8N_PERSONALIZATION_ENABLED="false",
        )
        credenciais = [
            {"id": "qa-api-workflow", "name": "EduOrienta API workflow", "type": "httpHeaderAuth",
             "data": {"name": "X-EduOrienta-Workflow", "value": self.segredo_api}},
            {"id": "qa-webhook-workflow", "name": "EduOrienta evento webhook", "type": "httpHeaderAuth",
             "data": {"name": "X-EduOrienta-Evento", "value": self.segredo_webhook}},
        ]
        cred_path = self.pasta / "credenciais-fixtures.json"
        cred_path.touch(mode=0o600)
        cred_path.write_text(json.dumps(credenciais), encoding="utf-8")
        try:
            self.cli_n8n("import:credentials", "--input=" + str(cred_path))
        finally:
            cred_path.unlink()
        pasta_exports = self.pasta / "exports"
        pasta_exports.mkdir()
        ids = {item["name"]: item["id"] for item in credenciais}
        for original in sorted((ROOT / "workflows/n8n").glob("*.json")):
            dados = json.loads(original.read_text(encoding="utf-8"))
            dados["id"] = "qa-" + original.stem
            for no in dados["nodes"]:
                for alvo in no.get("credentials", {}).values():
                    alvo["id"] = ids[alvo["name"]]
                if no["type"].endswith(".scheduleTrigger"):
                    no["parameters"]["rule"]["interval"] = [{"field": "seconds", "secondsInterval": 2}]
                if "url" in no["parameters"]:
                    no["parameters"]["url"] = no["parameters"]["url"].replace("http://127.0.0.1:8000", self.base)
            (pasta_exports / original.name).write_text(json.dumps(dados), encoding="utf-8")
        self.cli_n8n("import:workflow", "--separate", "--input=" + str(pasta_exports))
        for nome in ("atendimento", "retomada", "gerencial"):
            self.cli_n8n("publish:workflow", "--id=qa-" + nome)
        self.iniciar_n8n()

    def cli_n8n(self, *args):
        resultado = subprocess.run([self.binario, *args], env=self.env_n8n, capture_output=True, timeout=50)
        self.assertEqual(resultado.returncode, 0, resultado.stderr.decode(errors="replace")[-1600:])

    def iniciar_n8n(self):
        log = self.pasta / "n8n-start.log"
        with log.open("ab") as arquivo:
            self.n8n = subprocess.Popen([self.binario, "start"], env=self.env_n8n, stdout=arquivo,
                                        stderr=subprocess.STDOUT)
        self.addCleanup(self.parar_n8n)
        aguardar_http(self.base_n8n, "/healthz/readiness", lambda: self.n8n.poll() is None, segundos=35)
        # O n8n registra webhooks publicados de modo assíncrono após ficar pronto.
        limite = time.monotonic() + 20
        while time.monotonic() < limite:
            status, corpo = self.webhook("atendimento", 1, autenticar=False)
            if status == 403:
                return
            if status != 404:
                self.fail(f"Resposta inesperada ao registrar webhook: {status} {corpo!r}")
            time.sleep(0.1)
        self.fail("Webhook não foi registrado após iniciar o n8n.")

    def parar_n8n(self):
        if self.n8n.poll() is None:
            self.n8n.terminate()
            self.n8n.wait(timeout=15)

    def webhook(self, fluxo, evento, autenticar=True):
        return requisicao(self.base_n8n, "/webhook/eduorienta-" + fluxo, {"evento_id": evento},
                          {"X-EduOrienta-Evento": self.segredo_webhook} if autenticar else None)

    def test_exports_reais_atendimento_retomada_gerencial_e_reinicio(self):
        """n8n importa os quatro exports, atende três webhooks e retoma após reiniciar."""
        cidadao = self.login(self.a)
        revisor = self.login(self.revisor)
        gestor = self.login(self.gestor)
        protocolo = self.registrar(cidadao)
        evento = self.pendente("atendimento")
        self.assertEqual(self.webhook("atendimento", evento, autenticar=False)[0], 403)
        self.assertEqual(self.webhook("atendimento", evento)[0], 200)
        self.anexar(protocolo, cidadao)
        atual = self.pendente("atendimento")
        status, fila = self.webhook("atendimento", atual)
        self.assertEqual(status, 200)
        self.assertEqual(fila["etapa"], "aguardando_revisao")
        self.parar_n8n()
        self.iniciar_n8n()
        status, repetido = self.webhook("atendimento", atual)
        self.assertEqual(status, 200)
        self.assertTrue(repetido["repetida"])
        self.assertEqual(repetido["versao"], fila["versao"])
        rota = f"/revisoes/individual/{protocolo}/{fila['artefato_id']}/{fila['versao']}"
        status, consulta = self.api(rota, headers=revisor)
        self.assertEqual(status, 200)
        self.assertEqual(self.api(rota + "/decisao", {
            "esperado_sha256": consulta["sha256"], "chave_idempotencia": "QA-DECISAO-HTTP",
            "decisao": "aprovada", "justificativa": "Conferência fictícia via API06",
        }, revisor)[0], 200)
        status, retomada = self.webhook("retomada", self.pendente("retomada"))
        self.assertEqual((status, retomada["etapa"]), (200, "decisao_conferida"))
        self.assertEqual(self.api(f"/solicitacoes/{protocolo}/resposta", headers=cidadao)[0], 404)

        evento_relatorio, ind = self.solicitar_relatorio(gestor)
        status, gerencial = self.webhook("gerencial", evento_relatorio)
        self.assertEqual((status, gerencial["etapa"]), (200, "aguardando_revisao"))
        rota_gerencial = f"/revisoes/gerencial/{gerencial['artefato_id']}/{gerencial['versao']}"
        status, resultado = self.api(rota_gerencial, headers=gestor)
        self.assertEqual(status, 200)
        self.assertEqual(resultado["artefato"]["indicadores"]["versao_dados"], ind["versao_dados"])
        self.assertEqual(resultado["artefato"]["indicadores"]["recorte"], ind["recorte"])
        self.assertIsNone(resultado["artefato"]["revisao"])

        # O despachante consome um evento confirmado sem chamada manual ao webhook.
        self.parar_n8n()
        self.cli_n8n("publish:workflow", "--id=qa-despachante")
        segundo = self.registrar(cidadao)
        self.iniciar_n8n()
        limite = time.monotonic() + 15
        while time.monotonic() < limite:
            _, pedido = self.api(f"/solicitacoes/{segundo}", headers=cidadao)
            if pedido["situacao"] == "aguardando_complementacao":
                break
            time.sleep(0.25)
        else:
            self.fail("Despachante n8n não processou o evento registrado pela API06.")
