"""Integração local do Dashboard e do despachante com HTTP, sessões e SQLite reais."""

from datetime import date, timedelta
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
from secrets import token_urlsafe
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import UUID

import httpx
from pydantic import SecretStr
from sqlalchemy import func, select

from app.contracts.v1.enums import Perfil
from app.contracts.v1.models import IndicadoresV1
from app.core.config import Settings
from app.main import create_app
from app.operational.auth import provisionar
from app.operational.fila_workflows import MINUTAS, Despacho, buscar_registro, registrar_progresso
from app.persistence.database import DatabaseBusy
from app.persistence.models import EntregaGerencial, RevisaoGerencial, RevisaoIndividual, VersaoGerencial, VersaoIndividual
from app.persistence.repository import RepositorioOperacional, agora
from tests.test_api09 import preparar_banco, recorte
from tests.test_audit_http import servir
from tests import test_ia03_docx, test_ui06
from ui import dashboard as dsh
from ui.config import UISettings
from ui.sessao import CHAVE_SESSAO_API, SessaoAPI, Usuario

ROOT = Path(__file__).resolve().parents[1]
FILA = "/interno/workflows/despachos"
MINUTA = "/workflows/minutas-gerenciais"
SENHA_FICTICIA = "DADO-FICTICIO-fluxos-integrados"


class AmbienteWorkflows:
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        self.db, _ = preparar_banco(self.pasta / "operacional.sqlite3")
        self.addCleanup(self.db.close)
        self.chave_api = token_urlsafe(32)
        atores = {"A": ("Cidadão fictício", Perfil.CIDADAO), "B": ("Outro cidadão fictício", Perfil.CIDADAO),
                  "R": ("Revisor fictício", Perfil.REVISOR_INDIVIDUAL),
                  "G": ("Gestor fictício", Perfil.GESTOR), "G2": ("Outro gestor fictício", Perfil.GESTOR)}
        for id_, (nome, perfil) in atores.items():
            provisionar(self.db, id_, nome, [perfil], SENHA_FICTICIA)
        RepositorioOperacional(self.db).registrar_vinculo("B", "B", "estudante_maior", verificado=True)
        self.iniciar_api()
        self.tokens = {}
        for id_ in atores:
            status, dados = self.api("/auth/login", {"usuario_id": id_, "senha": SENHA_FICTICIA})
            self.assertEqual(200, status)
            self.tokens[id_] = dados["access_token"]

    def iniciar_api(self, *, conector_rag=None, **configuracao):
        app = create_app(Settings(database_path=self.db.path, private_path=self.pasta / "privado",
                                  index_path=self.pasta / "indice", n8n_chave_api=self.chave_api, **configuracao),
                         conector_rag=conector_rag)
        self.servidor = unittest.TestCase()
        self.addCleanup(self.servidor.doCleanups)
        self.servidor.addCleanup(app.state.operational_database.close)
        self.servidor.addCleanup(app.state.acervo.fechar)
        self.base = servir(self.servidor, app)

    def api(self, rota, dados=None, *, ator=None, interno=False, headers=None):
        cabecalhos = {"Content-Type": "application/json", **(headers or {})}
        if ator is not None:
            cabecalhos["Authorization"] = "Bearer " + self.tokens[ator]
        if interno:
            cabecalhos["X-EduOrienta-Workflow-Key"] = self.chave_api
        corpo = dados if dados is None or isinstance(dados, bytes) else json.dumps(dados).encode()
        try:
            resposta = urlopen(Request(self.base + "/api/v1" + rota, corpo, headers=cabecalhos), timeout=10)
        except HTTPError as erro:
            resposta = erro
        with resposta:
            return resposta.status, json.load(resposta)

    def solicitar(self, chave="QA-NOVA", categoria="SED10"):
        status, pedido = self.api("/solicitacoes", {
            "titular_id": "A", "solicitante_id": "A", "vinculo": "estudante_maior",
            "mensagem": "Conteúdo particular fictício. Confira a documentação.",
            "categoria": categoria, "ano_letivo": 2027, "chave_idempotencia": chave,
        }, ator="A")
        self.assertEqual(200, status, pedido)
        return pedido["protocolo"]

    def enviar_anexo(self, protocolo, formato, *, chave=None, dados=None, ator="A"):
        nome, mime = {
            "json": ("QA-ENT-06_entrada_estruturada.json", "application/json"),
            "csv": ("QA-ENT-08_registros.csv", "text/csv"),
            "pdf_digitalizado": ("QA-ENT-09_pdf_digitalizado_ilegivel.pdf", "application/pdf"),
            "docx": ("QA-ENT-05_documento.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            "audio": ("QA-ENT-12_audio_sintetico.wav", "audio/wav"),
        }[formato]
        if dados is None:
            dados = (ROOT / "tests" / "qa01" / "originais" / nome).read_bytes()
        consulta = urlencode({"nome": nome, "formato": formato})
        return self.api(f"/solicitacoes/{protocolo}/anexos?{consulta}", dados, ator=ator, headers={
            "Idempotency-Key": chave or "QA-ANEXO-" + formato, "X-Content-SHA256": sha256(dados).hexdigest(),
            "Content-Type": mime,
        })

    def anexar(self, protocolo, formato="json", *, chave=None, dados=None):
        status, anexo = self.enviar_anexo(protocolo, formato, chave=chave, dados=dados)
        self.assertEqual(200, status, anexo)
        return anexo["id"]

    def pendentes(self):
        status, fila = self.api(FILA + "?limite=20", interno=True)
        self.assertEqual(200, status, fila)
        return fila["eventos"]

    def despachar(self, referencia):
        status, recibo = self.api(FILA, referencia, interno=True)
        self.assertEqual(200, status, recibo)
        return recibo

    def situacao_pedido(self, protocolo):
        status, pedido = self.api(f"/solicitacoes/{protocolo}", ator="A")
        self.assertEqual(200, status, pedido)
        return pedido["situacao"]

    def decidir_complementacao(self, protocolo, id_minuta, versao):
        rota = f"/revisoes/individual/{protocolo}/{id_minuta}/{versao}"
        status, artefato = self.api(rota, ator="R")
        self.assertEqual(200, status, artefato)
        status, revisao = self.api(rota + "/decisao", {
            "esperado_sha256": artefato["sha256"], "chave_idempotencia": f"QA-DECISAO-{versao}",
            "decisao": "solicitar_complementacao", "justificativa": "Conferência humana fictícia.",
        }, ator="R")
        self.assertEqual(200, status, revisao)

    def versoes_individuais(self, protocolo):
        with self.db.session() as session:
            return list(session.execute(select(VersaoIndividual.id, VersaoIndividual.versao)
                        .where(VersaoIndividual.protocolo == protocolo).order_by(VersaoIndividual.versao)))

    def comando_minuta(self):
        selecao = recorte(categoria="SED10", situacao="recebida").model_dump(mode="json")
        status, dados = self.api("/indicadores?" + urlencode(selecao), ator="G")
        self.assertEqual(200, status, dados)
        return {"recorte": dados["recorte"], "versao_dados": dados["versao_dados"],
                "chave_idempotencia": "QA-RELATORIO-HTTP"}, dados

    def aceitar_minuta(self):
        comando, indicadores = self.comando_minuta()
        status, referencia = self.api(MINUTA, comando, ator="G")
        self.assertEqual((202, {"execucao_id"}), (status, set(referencia)), referencia)
        self.assertEqual((202, referencia), self.api(MINUTA, comando, ator="G"))
        return referencia, indicadores

    def andamento(self, referencia, *, ator="G"):
        status, dados = self.api(f"{MINUTA}/{referencia['execucao_id']}", ator=ator)
        self.assertEqual(200, status, dados)
        return dados

    def conferir_revisao_gerencial(self, minuta, indicadores):
        rota = f"/revisoes/gerencial/{minuta['id']}/{minuta['versao']}"
        self.assertEqual(403, self.api(rota, ator="R")[0])
        status, resposta = self.api(rota, ator="G")
        self.assertEqual(200, status, resposta)
        relatorio = resposta["artefato"]
        self.assertEqual(("aguardando_revisao", None), (relatorio["situacao"], relatorio["revisao"]))
        publicacao = {"esperado_sha256": resposta["sha256"], "chave_idempotencia": "QA-SEM-APROVACAO"}
        self.assertEqual(409, self.api(rota + "/liberacao", publicacao, ator="G")[0])
        exibido = IndicadoresV1.model_validate(indicadores).model_dump(exclude={"gerados_em"})
        salvo = IndicadoresV1.model_validate(relatorio["indicadores"]).model_dump(exclude={"gerados_em"})
        self.assertEqual(exibido, salvo)
        with self.db.session() as session:
            for tabela, quantidade in ((VersaoGerencial, 1), (RevisaoGerencial, 0), (EntregaGerencial, 0)):
                self.assertEqual(quantidade, session.scalar(select(func.count()).select_from(tabela)))


class OrientacaoHTTPTests(AmbienteWorkflows, unittest.TestCase):
    rota = "/assistente/orientacoes"
    pergunta = {"pergunta": "Qual o marcador QA-COR?", "categoria": "SED10", "ano_letivo": 2027}

    def preparar_webhook(self, responder):
        self.servidor.doCleanups()
        self.chave_evento = token_urlsafe(32)
        self.iniciar_api(n8n_orientacao_url="http://n8n:5678/webhook/eduorienta/orientacoes",
                         n8n_chave_evento=self.chave_evento)
        transporte = httpx.MockTransport(responder)
        self.enterContext(patch("app.operational.router_orientacao.httpx.AsyncClient",
                                partial(httpx.AsyncClient, transport=transporte)))

    @staticmethod
    def exemplo():
        return json.loads((ROOT / "app" / "examples" / "v1" / "resposta_rag.json").read_text(encoding="utf-8"))

    def test_encaminha_somente_pergunta_e_recorte_e_exige_sessao_de_cidadao(self):
        enviados = []

        def webhook(pedido):
            enviados.append(pedido)
            return httpx.Response(200, json=self.exemplo())

        self.preparar_webhook(webhook)
        self.assertEqual(401, self.api(self.rota, self.pergunta)[0])
        self.assertEqual(403, self.api(self.rota, self.pergunta, ator="G")[0])
        self.assertEqual(403, self.api("/interno/workflows/orientacoes", self.pergunta, ator="A")[0])
        self.assertEqual(422, self.api(self.rota, {**self.pergunta, "usuario_id": "B"}, ator="A")[0])
        status, resposta = self.api(self.rota, self.pergunta, ator="A")
        self.assertEqual(200, status)
        self.assertEqual(self.exemplo(), resposta)
        [pedido] = enviados
        self.assertEqual(self.pergunta, json.loads(pedido.content))
        self.assertNotIn("Authorization", pedido.headers)
        self.assertEqual(self.chave_evento, pedido.headers["X-EduOrienta-Evento"])

    def test_preserva_abstencao_sem_encaminhar_ciclo_historico_ou_dado_individual(self):
        self.preparar_webhook(lambda pedido: self.fail("O workflow recebeu pergunta fora do recorte."))
        entradas = [
            {**self.pergunta, "pergunta": "Qual é a situação do QA-PROT-A?"},
            {**self.pergunta, "ano_letivo": 2026},
        ]
        for entrada in entradas:
            with self.subTest(entrada=entrada):
                status, resposta = self.api(self.rota, entrada, ator="A")
                self.assertEqual(200, status)
                self.assertEqual("sem_evidencia", resposta["resultado"])
                self.assertEqual([], resposta["fontes"])
                self.assertTrue(resposta["requer_revisao"])

    def test_recusa_resposta_com_fonte_restrita_ou_ciclo_divergente(self):
        resposta = self.exemplo()
        self.preparar_webhook(lambda pedido: httpx.Response(200, json=resposta))
        resposta.update(resultado="conflito", requer_revisao=True, texto="TRECHO RESTRITO FICTÍCIO")
        resposta["fontes"][0]["estado"] = "RESTRITO"
        status, erro = self.api(self.rota, self.pergunta, ator="A")
        self.assertEqual(503, status)
        self.assertNotIn(resposta["texto"], json.dumps(erro))
        resposta["fontes"][0].update(estado="APROVADO", ano_letivo=2026)
        resposta["ano_letivo"] = 2026
        self.assertEqual(503, self.api(self.rota, self.pergunta, ator="A")[0])

    def test_falha_webhook_tem_mensagem_compreensivel(self):
        def webhook(pedido):
            raise httpx.ReadTimeout("Falha fictícia", request=pedido)

        self.preparar_webhook(webhook)
        status, erro = self.api(self.rota, self.pergunta, ator="A")
        self.assertEqual(503, status)
        self.assertEqual("FONTE_INDISPONIVEL", erro["codigo"])
        self.assertIn("Tente novamente", erro["mensagem"])


class CompatibilidadeWorkflowsTests(AmbienteWorkflows, unittest.TestCase):
    def test_tabela_docx_vazia_nao_vira_campo_nem_verificacao(self):
        tabela = "<w:tbl>{}</w:tbl>"
        vazia = tabela.format(test_ia03_docx.tr(test_ia03_docx.tc(""), test_ia03_docx.tc("  ")))
        preenchida = tabela.format(test_ia03_docx.tr(test_ia03_docx.tc("Ciclo"), test_ia03_docx.tc("2027")))
        protocolo = self.solicitar()
        anexo = self.anexar(protocolo, "docx", dados=test_ia03_docx.pacote(vazia + preenchida))
        evento, = self.pendentes()
        self.despachar(evento)

        status, revisao = self.api(f"/revisoes/individual/{protocolo}", ator="R")
        self.assertEqual(200, status, revisao)
        extracao, = revisao["extracoes"]
        self.assertEqual(anexo, extracao["anexo_id"])
        self.assertEqual([("t2", "Ciclo | 2027", "apresentado_legivel")],
                         [(c["nome"], c["valor"], c["estado"]) for c in extracao["campos"]])
        campo, = extracao["campos"]
        self.assertEqual("corpo, tabela 2 [t2]", campo["origem"]["localizador"])
        verificacao, = revisao["versoes"][0]["artefato"]["verificacoes"]
        self.assertEqual(("t2", [campo["origem"]]), (verificacao["codigo"], verificacao["origens"]))

    def test_reenvio_docx_apos_logout_reagenda_original_para_revisao(self):
        protocolo = self.solicitar()
        original = self.anexar(protocolo, "docx")
        anterior, = self.pendentes()
        self.assertEqual(original, self.anexar(protocolo, "docx"))
        self.assertEqual([anterior], self.pendentes())

        token_anterior = self.tokens["A"]
        with urlopen(Request(self.base + "/api/v1/auth/logout", method="POST", headers={
            "Authorization": "Bearer " + token_anterior,
        }), timeout=10) as resposta:
            self.assertEqual(204, resposta.status)
        self.assertEqual(401, self.api(FILA, anterior, interno=True)[0])
        self.assertEqual([], self.pendentes())
        self.assertEqual([], self.versoes_individuais(protocolo))
        self.assertEqual(401, self.enviar_anexo(protocolo, "docx")[0])

        status, sessao = self.api("/auth/login", {"usuario_id": "A", "senha": SENHA_FICTICIA})
        self.assertEqual(200, status, sessao)
        self.tokens["A"] = sessao["access_token"]
        self.assertNotEqual(token_anterior, self.tokens["A"])
        self.assertEqual(404, self.enviar_anexo(protocolo, "docx", ator="B")[0])
        self.assertEqual([], self.pendentes())
        self.assertEqual(original, self.anexar(protocolo, "docx"))
        fila = self.pendentes()
        self.assertEqual(1, len(fila), fila)
        retomada, = fila
        self.assertNotEqual(anterior, retomada)
        self.assertEqual(original, self.anexar(protocolo, "docx"))
        self.assertEqual([retomada], self.pendentes())

        minuta = self.despachar(retomada)["encaminhamento"]
        self.assertEqual({**minuta, "repetida": True}, self.despachar(retomada)["encaminhamento"])
        self.assertEqual(401, self.api(FILA, anterior, interno=True)[0])
        self.assertEqual(original, self.anexar(protocolo, "docx"))
        self.assertEqual([], self.pendentes())
        self.assertEqual([(minuta["minuta_id"], 1)], self.versoes_individuais(protocolo))
        self.assertEqual([original + ".bin"], [p.name for p in (self.pasta / "privado" / "anexos").iterdir()])

        rota = f"/revisoes/individual/{protocolo}"
        status, revisao = self.api(rota, ator="R")
        self.assertEqual(200, status, revisao)
        self.assertEqual([original], [anexo["id"] for anexo in revisao["anexos"]])
        extracao, = revisao["extracoes"]
        self.assertEqual((original, "docx", "concluida"),
                         (extracao["anexo_id"], extracao["formato"], extracao["estado"]))
        artefato = revisao["versoes"][0]["artefato"]
        self.assertEqual(("aguardando_revisao", None), (artefato["situacao"], artefato["revisao"]))
        self.assertEqual(404, self.api(f"/anexos/{original}/conteudo", ator="B")[0])
        self.assertEqual(404, self.api(f"/solicitacoes/{protocolo}/resposta", ator="A")[0])

    def test_upload_docx_e_audio_chega_a_revisao_sem_enviar_original_ao_provedor(self):
        protocolo = self.solicitar()
        docx = self.anexar(protocolo, "docx")
        audio = self.anexar(protocolo, "audio")
        evento, = self.pendentes()
        opcoes = {"EDUORIENTA_ASR_EXTERNO": "fixtures_ficticias", "OPENAI_API_KEY": "credencial-ficticia-qa01"}
        with (
            patch.dict("os.environ", opcoes),
            patch("app.services.documentos.audio.ClienteOpenAITranscricao") as provedor,
        ):
            primeira = self.despachar(evento)["encaminhamento"]
            repeticao = self.despachar(evento)["encaminhamento"]
        provedor.assert_not_called()
        self.assertEqual({**primeira, "repetida": True}, repeticao)
        self.assertEqual([(primeira["minuta_id"], 1)], self.versoes_individuais(protocolo))
        self.assertEqual([], self.pendentes())

        rota = f"/revisoes/individual/{protocolo}"
        status, revisao = self.api(rota, ator="R")
        self.assertEqual(200, status, revisao)
        self.assertEqual({docx, audio}, {anexo["id"] for anexo in revisao["anexos"]})
        extracao, = revisao["extracoes"]
        self.assertEqual((docx, "docx", "concluida"), (extracao["anexo_id"], extracao["formato"], extracao["estado"]))
        campos = extracao["campos"]
        self.assertTrue(any("parágrafo" in campo["origem"]["localizador"] for campo in campos))
        self.assertTrue(any("tabela" in campo["origem"]["localizador"] and "SED10" in campo["valor"] for campo in campos))
        self.assertEqual({docx}, {campo["origem"]["anexo_id"] for campo in campos})
        minuta = revisao["versoes"][0]["artefato"]
        self.assertIn(f"O áudio do anexo {audio} precisa de escuta pelo revisor.", minuta["pendencias"])
        self.assertIsNone(minuta["revisao"])
        self.assertEqual(403, self.api(rota, ator="A")[0])
        for anexo in (docx, audio):
            self.assertEqual(404, self.api(f"/anexos/{anexo}/conteudo", ator="B")[0])
        self.assertEqual(404, self.api(f"/solicitacoes/{protocolo}/resposta", ator="A")[0])

    def test_recebimento_complementacao_e_decisao_humana_em_novas_execucoes(self):
        self.assertEqual(403, self.api(FILA, ator="A")[0])
        protocolo = self.solicitar()
        self.assertEqual(protocolo, self.solicitar())
        inicio, = self.pendentes()
        self.assertEqual({"fluxo", "execucao_id"}, set(inicio))
        self.assertEqual(422, self.api(FILA, {**inicio, "titular_id": "A"}, interno=True)[0])
        self.assertEqual("aguardando_complementacao", self.despachar(inicio)["encaminhamento"]["situacao"])
        self.assertTrue(self.despachar(inicio)["encaminhamento"]["repetida"])
        anexo = self.anexar(protocolo)
        self.assertEqual(anexo, self.anexar(protocolo))
        referencia, = self.pendentes()
        primeira = self.despachar(referencia)["encaminhamento"]
        serie = primeira["minuta_id"]
        self.assertEqual((protocolo, 1), (primeira["protocolo"], primeira["versao_minuta"]))
        self.assertEqual("aguardando_revisao", self.situacao_pedido(protocolo))
        rota = f"/revisoes/individual/{protocolo}/{serie}/1"
        status, versao = self.api(rota, ator="R")
        self.assertEqual(200, status, versao)
        self.assertEqual([], versao["artefato"]["fontes"])
        self.assertTrue(any("acervo autorizado" in pendencia for pendencia in versao["artefato"]["pendencias"]))
        self.assertEqual(409, self.api(rota + "/decisao", {
            "decisao": "aprovada", "justificativa": "Cenário de recusa sem fonte",
            "esperado_sha256": versao["sha256"], "chave_idempotencia": "QA-SEM-FONTE",
        }, ator="R")[0])
        self.decidir_complementacao(protocolo, serie, 1)
        retomar, = self.pendentes()
        self.assertEqual("retomadas", retomar["fluxo"])
        self.assertEqual("solicitar_complementacao", self.despachar(retomar)["decisao"])
        self.anexar(protocolo, "csv")
        complemento, = self.pendentes()
        segunda = self.despachar(complemento)["encaminhamento"]
        self.assertEqual((protocolo, serie, 2), (segunda["protocolo"], segunda["minuta_id"], segunda["versao_minuta"]))
        self.assertTrue(self.despachar(complemento)["encaminhamento"]["repetida"])
        self.assertEqual([], self.pendentes())
        self.assertEqual([(serie, 1), (serie, 2)], self.versoes_individuais(protocolo))
        with self.db.session() as session:
            revisao = session.get(RevisaoIndividual, (serie, 1))
            self.assertEqual("solicitar_complementacao", revisao.decisao)
            self.assertIsNone(session.get(RevisaoIndividual, (serie, 2)))
        self.assertEqual(404, self.api(f"/solicitacoes/{protocolo}/anexos", ator="B")[0])
        self.assertEqual(404, self.api(f"/solicitacoes/{protocolo}/resposta", ator="A")[0])

    def test_novos_anexos_substituem_disparos_ainda_pendentes(self):
        protocolo = self.solicitar()
        inicial, = self.pendentes()
        primeiro = self.anexar(protocolo)
        antigo, = self.pendentes()
        segundo = self.anexar(protocolo, "csv")
        atual, = self.pendentes()
        for referencia in (inicial, antigo):
            self.assertEqual(409, self.api(FILA, referencia, interno=True)[0])
        minuta = self.despachar(atual)["encaminhamento"]
        self.assertEqual([(minuta["minuta_id"], 1)], self.versoes_individuais(protocolo))
        self.assertEqual({primeiro, segundo}, {item["id"] for item in
                         self.api(f"/solicitacoes/{protocolo}/anexos", ator="A")[1]})

    def test_limite_do_evento_preserva_originais_e_avisa_a_revisao(self):
        protocolo = self.solicitar()
        originais = {self.anexar(protocolo, chave=f"QA-ORIGINAL-{i}") for i in range(9)}
        atual, = self.pendentes()
        minuta = self.despachar(atual)["encaminhamento"]
        rota = f"/revisoes/individual/{protocolo}/{minuta['minuta_id']}/1"
        status, resultado = self.api(rota, ator="R")
        self.assertEqual(200, status, resultado)
        self.assertTrue(any("Confira os demais originais" in aviso for aviso in resultado["artefato"]["pendencias"]))
        self.assertEqual(originais, {item["id"] for item in self.api(f"/solicitacoes/{protocolo}/anexos", ator="A")[1]})

    def test_recupera_apos_reserva_expirada_e_apos_gravar_sem_confirmar(self):
        referencia, indicadores = self.aceitar_minuta()
        execucao = {**referencia, "fluxo": "minutas-gerenciais"}
        rota = f"{MINUTA}/{referencia['execucao_id']}"
        self.assertEqual([execucao], self.pendentes())
        self.assertEqual("pendente", self.andamento(referencia)["estado"])
        self.assertEqual(401, self.api(rota)[0])
        self.assertEqual(403, self.api(rota, ator="A")[0])
        self.assertEqual(404, self.api(rota, ator="G2")[0])
        for delta, esperado in ((1, "em_processamento"), (-1, "pendente")):
            with self.db.transaction() as session:
                row = buscar_registro(session, MINUTAS, UUID(referencia["execucao_id"]))
                registrar_progresso(row, Despacho(estado="em_processamento", tentativas=1,
                                                reservada_ate=agora() + timedelta(minutes=delta)))
            self.assertEqual(esperado, self.andamento(referencia)["estado"])
            if delta > 0:
                self.assertEqual([], self.pendentes())
                self.assertEqual(409, self.api(FILA, execucao, interno=True)[0])
        with patch("app.operational.fila_workflows._terminar", side_effect=DatabaseBusy("Falha fictícia pós-commit")):
            self.assertEqual(503, self.api(FILA, execucao, interno=True)[0])
        status = self.andamento(referencia)
        self.assertEqual("aguardando_revisao", status["estado"])
        self.assertEqual([], self.pendentes())
        repeticao = self.despachar(execucao)["minuta"]
        self.assertEqual({**status["minuta"], "repetida": True}, repeticao)
        self.conferir_revisao_gerencial(status["minuta"], indicadores)

    def test_falha_transitoria_reagenda_e_recorte_divergente_encerra(self):
        referencia, _ = self.aceitar_minuta()
        execucao, = self.pendentes()
        with patch("app.indicators.router_workflow.gerar_minuta", side_effect=DatabaseBusy("Ocupação fictícia")):
            self.assertEqual(503, self.api(FILA, execucao, interno=True)[0])
        self.assertEqual([execucao], self.pendentes())
        abertura = recorte().inicio + timedelta(hours=12)
        with patch("app.persistence.repository.agora", return_value=abertura):
            self.solicitar("QA-NOVO-NO-RECORTE")
        status, _ = self.api(FILA, execucao, interno=True)
        self.assertEqual(409, status)
        self.assertNotIn(execucao, self.pendentes())
        falha = self.andamento(referencia)
        self.assertEqual(("falha", "versao_divergente", None), (falha["estado"], falha["motivo"], falha["minuta"]))

    def test_limite_do_despacho_transitorio_e_informado_ao_gestor(self):
        referencia, _ = self.aceitar_minuta()
        execucao, = self.pendentes()
        with patch.dict("os.environ", {"EDUORIENTA_WORKFLOW_TENTATIVAS": "2"}):
            with patch("app.indicators.router_workflow.gerar_minuta", side_effect=DatabaseBusy("Ocupação fictícia")):
                for tentativa in range(2):
                    self.assertEqual(503, self.api(FILA, execucao, interno=True)[0], tentativa)
            self.assertEqual([], self.pendentes())
        falha = self.andamento(referencia)
        self.assertEqual(("falha", "limite_tentativas"), (falha["estado"], falha["motivo"]))

    @unittest.skipUnless(test_ui06.TEM_STREAMLIT, "instale requirements-ui.txt")
    def test_dashboard_envia_previa_congelada_e_exibe_a_minuta_apos_processar(self):
        from streamlit.testing.v1 import AppTest
        from ui.tela_dashboard import CHAVE_CATEGORIA, CHAVE_PERIODO, CHAVE_SITUACAO

        app = AppTest.from_function(test_ui06.roteiro_dashboard, default_timeout=30)
        app.session_state["usuario"] = Usuario("G", "Gestor fictício", Perfil.GESTOR, "api", (Perfil.GESTOR,))
        app.session_state["_config"] = UISettings(api_url=self.base)
        app.session_state[CHAVE_SESSAO_API] = SessaoAPI(SecretStr(self.tokens["G"]), self.base, "G")
        app.session_state[CHAVE_PERIODO] = (date(2026, 12, 11), date(2026, 12, 12))
        app.session_state[CHAVE_CATEGORIA] = "SED10"
        app.session_state[CHAVE_SITUACAO] = "recebida"
        app.run()
        self.assertEqual([], list(app.exception))
        for _ in range(2):
            next(b for b in app.button if b.label == "Solicitar minuta gerencial").click().run()
        previa, = app.session_state[dsh.CHAVE_SOLICITACOES]
        next(b for b in app.button if b.label == "Enviar para gerar minuta").click().run()
        self.assertIn("Solicitação recebida", test_ui06.TelaDashboardTests.texto(app))
        self.assertIn("Aguardando processamento pelo n8n", test_ui06.TelaDashboardTests.texto(app))
        self.assertFalse(any(b.label == "Enviar para gerar minuta" for b in app.button))
        referencia, = self.pendentes()
        self.assertEqual("minutas-gerenciais", referencia["fluxo"])
        self.assertEqual("SED10", previa.filtros["categoria"])
        self.assertEqual("recebida", previa.filtros["situacao"])
        app.selectbox(key=CHAVE_SITUACAO).set_value("respondida").run()
        self.assertEqual(previa.indicadores, app.session_state[dsh.CHAVE_SOLICITACOES][0].indicadores)
        self.assertEqual(previa.versao_dados, self.andamento(referencia)["versao_dados"])
        recibo = self.despachar(referencia)
        next(b for b in app.button if b.label == "Atualizar andamento").click().run()
        self.assertIn("Aguardando revisão gerencial", test_ui06.TelaDashboardTests.texto(app))
        self.assertEqual([], list(app.exception))
        self.conferir_revisao_gerencial(recibo["minuta"], previa.indicadores)
