"""Importa os exports no n8n local e valida o agendamento com a API em loopback."""

import json
import os
from secrets import token_urlsafe
import socket
import subprocess
import time
import unittest
from urllib.error import URLError
from urllib.request import urlopen

from pydantic import SecretStr
from sqlalchemy import select

from app.contracts.v1.enums import Perfil
from app.operational.audit import TIPO_EVENTO
from app.operational.retomada import ETAPA, execucao_da_retomada
from app.persistence.models import Evento
from app.services.indice.embeddings import EmbeddingSimulado
from app.services.indice.indice import IndiceAcervo
from app.services.rag import OrientacaoRAG
from tests.test_compat_workflows import AmbienteWorkflows, ROOT
from tests.test_ia04_indice import PoliticaFicticia, documento, fonte
from tests.test_ui04 import PERGUNTA_COR_DOCUMENTOS, TEM_STREAMLIT, roteiro_tela, sem_escape
from ui.config import UISettings
from ui.sessao import CHAVE_SESSAO_API, SessaoAPI, Usuario


@unittest.skipUnless(os.getenv("EDUORIENTA_N8N_BIN"), "Defina EDUORIENTA_N8N_BIN para executar o n8n local.")
class DespachanteN8nTests(AmbienteWorkflows, unittest.TestCase):
    def setUp(self):
        self.binario = os.environ["EDUORIENTA_N8N_BIN"]
        with socket.socket() as reserva, socket.socket() as broker:
            reserva.bind(("127.0.0.1", 0))
            broker.bind(("127.0.0.1", 0))
            porta = reserva.getsockname()[1]
            porta_broker = broker.getsockname()[1]
        self.base_n8n = f"http://127.0.0.1:{porta}"
        self.chave_evento = token_urlsafe(32)
        super().setUp()
        self.env_n8n = dict(
            os.environ, N8N_USER_FOLDER=str(self.pasta / "n8n"), N8N_HOST="127.0.0.1",
            N8N_LISTEN_ADDRESS="127.0.0.1", N8N_PORT=str(porta), N8N_PROTOCOL="http",
            N8N_RUNNERS_BROKER_PORT=str(porta_broker), N8N_DIAGNOSTICS_ENABLED="false",
            N8N_VERSION_NOTIFICATIONS_ENABLED="false", N8N_TEMPLATES_ENABLED="false",
            N8N_PERSONALIZATION_ENABLED="false", N8N_DYNAMIC_BANNERS_ENABLED="false",
            N8N_COMMUNITY_PACKAGES_ENABLED="false", N8N_LICENSE_AUTO_RENEW_ENABLED="false", N8N_LOG_LEVEL="warn",
        )

    def iniciar_api(self, *, conector_rag=None):
        super().iniciar_api(conector_rag=conector_rag, n8n_chave_evento=self.chave_evento,
                            n8n_orientacao_url=self.base_n8n + "/webhook/eduorienta/orientacoes")

    def cli(self, *args):
        resposta = subprocess.run([self.binario, *args], env=self.env_n8n, capture_output=True, timeout=55)
        self.assertEqual(0, resposta.returncode, resposta.stderr.decode(errors="replace")[-1400:])

    def importar_exports(self):
        credenciais = [
            {"id": "qa-api-workflow", "name": "EduOrienta · Serviço de atendimento", "type": "httpHeaderAuth",
             "data": {"name": "X-EduOrienta-Workflow-Key", "value": self.chave_api}},
            {"id": "qa-webhook-workflow", "name": "EduOrienta · Entrada de eventos", "type": "httpHeaderAuth",
             "data": {"name": "X-EduOrienta-Evento", "value": self.chave_evento}},
        ]
        arquivo = self.pasta / "qa-credenciais.json"
        arquivo.touch(mode=0o600)
        arquivo.write_text(json.dumps(credenciais, ensure_ascii=False), encoding="utf-8")
        try:
            self.cli("import:credentials", "--input=" + str(arquivo))
        finally:
            arquivo.unlink()
        ids = {c["name"]: c["id"] for c in credenciais}
        destino = self.pasta / "exports"
        destino.mkdir()
        for original in sorted((ROOT / "workflows" / "n8n").glob("*.json")):
            dados = json.loads(original.read_text(encoding="utf-8"))
            dados["id"] = "qa-" + original.stem
            for no in dados["nodes"]:
                for credencial in no.get("credentials", {}).values():
                    credencial["id"] = ids[credencial["name"]]
                parametros = no["parameters"]
                if no["type"].endswith(".scheduleTrigger"):
                    parametros["rule"]["interval"] = [{"field": "seconds", "secondsInterval": 2}]
                if "url" in parametros:
                    parametros["url"] = parametros["url"].replace("http://api:8000", self.base)
            (destino / original.name).write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
        self.cli("import:workflow", "--separate", "--input=" + str(destino))
        for export in sorted(destino.glob("*.json")):
            self.cli("publish:workflow", "--id=qa-" + export.stem)

    def iniciar_n8n(self):
        with (self.pasta / "n8n.log").open("ab") as saida:
            self.n8n = subprocess.Popen([self.binario, "start"], env=self.env_n8n, stdout=saida,
                                        stderr=subprocess.STDOUT)
        self.addCleanup(self.parar_n8n, self.n8n)

        def pronto():
            try:
                with urlopen(self.base_n8n + "/healthz/readiness", timeout=2) as resposta:
                    return resposta.status == 200
            except (URLError, TimeoutError):
                return False

        self.aguardar(pronto, "n8n pronto", limite=42)

    @staticmethod
    def parar_n8n(processo):
        if processo.poll() is None:
            processo.terminate()
            try:
                processo.wait(timeout=15)
            except subprocess.TimeoutExpired:
                processo.kill()
                processo.wait(timeout=5)

    def aguardar(self, condicao, descricao, limite=25):
        fim = time.monotonic() + limite
        while self.n8n.poll() is None and time.monotonic() < fim:
            if condicao():
                return
            time.sleep(0.2)
        log = (self.pasta / "n8n.log").read_text(encoding="utf-8", errors="replace")
        self.fail(f"Tempo excedido aguardando {descricao}. Log local do n8n\n{log[-2000:]}")

    def decisao_conferida(self, protocolo):
        with self.db.session() as session:
            evento = session.scalar(select(Evento.id).where(
                Evento.protocolo == protocolo, Evento.tipo == "decisao_humana_individual"))
            return evento is not None and session.scalar(select(Evento.id).where(
                Evento.tipo == TIPO_EVENTO, Evento.detalhes["execucao_id"].as_string() == execucao_da_retomada(evento),
                Evento.detalhes["etapa"].as_string() == ETAPA, Evento.detalhes["resultado"].as_string() == "concluida",
            )) is not None

    @unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes da interface")
    def test_chat_autenticado_consulta_fontes_pelo_webhook_e_reconhece_falha(self):
        from streamlit.testing.v1 import AppTest

        alfa = "DADO FICTÍCIO. Nos documentos da matrícula, o valor do marcador QA-COR é ALFA."
        beta = "DADO FICTÍCIO. Nos documentos da matrícula, o valor do marcador QA-COR é BETA."
        origem = fonte("QA-FONTE-01", alfa)
        alternativa = fonte("QA-FONTE-02", beta)
        politica = PoliticaFicticia(origem, alternativa)
        indice = IndiceAcervo(self.pasta / "indice-chat", EmbeddingSimulado(), politica)
        self.addCleanup(indice.fechar)
        indice.sincronizar([documento(origem, alfa), documento(alternativa, beta)])
        indice.revogar(alternativa.id, "Curador fictício", "Retirada no ensaio")
        self.servidor.doCleanups()
        self.iniciar_api(conector_rag=OrientacaoRAG(indice))
        self.importar_exports()
        self.iniciar_n8n()

        app = AppTest.from_function(roteiro_tela, default_timeout=20)
        app.session_state["usuario"] = Usuario("A", "Cidadão fictício", Perfil.CIDADAO, "api")
        app.session_state[CHAVE_SESSAO_API] = SessaoAPI(SecretStr(self.tokens["A"]), self.base, "A")
        app.session_state["_config"] = UISettings(app_env="homologacao", api_url=self.base)
        app.run()
        self.assertEqual(len(app.selectbox), 0)
        app.chat_input[0].set_value(PERGUNTA_COR_DOCUMENTOS)
        app.run()
        self.assertFalse(app.exception)
        self.assertFalse(app.error, "\n".join(item.value for item in app.error) + "\n" +
                         (self.pasta / "n8n.log").read_text(encoding="utf-8", errors="replace")[-2000:])
        resposta = sem_escape(" ".join(item.value for item in app.chat_message[-1].markdown))
        self.assertIn("QA-COR é ALFA", resposta)
        self.assertIn("p. 1", resposta)
        self.assertNotIn("BETA", resposta)
        self.assertIn("Orientação geral · com fonte", [item.value for item in app.caption])

        app.chat_input[0].set_value(PERGUNTA_COR_DOCUMENTOS.replace("QA-COR", "QA-SEM-FONTE"))
        app.run()
        self.assertFalse(app.error)
        self.assertIn("Orientação geral · sem fonte autorizada", [item.value for item in app.caption])
        self.assertIn("análise humana", app.info[-1].value)

        self.parar_n8n(self.n8n)
        app.chat_input[0].set_value(PERGUNTA_COR_DOCUMENTOS)
        app.run()
        self.assertFalse(app.exception)
        self.assertIn("orientação geral está indisponível", app.error[-1].value)
        self.assertTrue(any(botao.label == "Tentar novamente" for botao in app.button))
        self.iniciar_n8n()
        next(botao for botao in app.button if botao.label == "Tentar novamente").click().run()
        self.assertFalse(app.error)
        self.assertIn("QA-COR é ALFA", sem_escape(" ".join(item.value for item in app.chat_message[-1].markdown)))

    def test_despacha_atendimento_complemento_retomada_e_minuta_apos_reinicio(self):
        self.importar_exports()
        protocolo = self.solicitar()
        self.assertEqual("recebida", self.situacao_pedido(protocolo))
        self.iniciar_n8n()
        self.aguardar(lambda: self.situacao_pedido(protocolo) == "aguardando_complementacao", "pendência documental")
        self.anexar(protocolo)
        self.aguardar(lambda: len(self.versoes_individuais(protocolo)) == 1, "minuta individual")
        (serie, versao), = self.versoes_individuais(protocolo)
        self.decidir_complementacao(protocolo, serie, versao)
        self.aguardar(lambda: self.decisao_conferida(protocolo), "retomada da decisão humana")

        self.parar_n8n(self.n8n)
        self.anexar(protocolo, "csv")
        referencia, indicadores = self.aceitar_minuta()
        self.assertEqual("pendente", self.andamento(referencia)["estado"])
        self.assertEqual([(serie, 1)], self.versoes_individuais(protocolo))
        self.iniciar_n8n()
        self.aguardar(lambda: self.versoes_individuais(protocolo) == [(serie, 1), (serie, 2)], "complemento após reinício")
        self.aguardar(lambda: self.andamento(referencia)["estado"] == "aguardando_revisao", "minuta após reinício")
        self.assertEqual([], self.pendentes())
        self.assertEqual(404, self.api(f"/solicitacoes/{protocolo}/resposta", ator="A")[0])
        self.conferir_revisao_gerencial(self.andamento(referencia)["minuta"], indicadores)
