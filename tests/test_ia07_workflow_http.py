"""Integração HTTP da IA07 com sessões e banco fictícios reais."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app.contracts.v1.models import RespostaRAGV1
from app.core.config import Settings
from app.main import create_app
from app.operational.auth import sair
from app.services.indice.embeddings import EmbeddingOpenAI, EmbeddingSimulado
from scripts import indexar_acervo
from tests import test_ia07_atendimento as suporte
from tests.test_audit_http import servir
from tests.test_ia02_regressoes import acervo_sintetico


CHAVE_FICTICIA = "chave-local-exclusiva-da-fixture-workflow"
REGISTRO = "/api/v1/workflows/atendimentos"
EXECUCAO = "/api/v1/interno/workflows/atendimentos"


class TestWorkflowHTTP(unittest.TestCase):
    def setUp(self):
        self.caso = suporte.TestAtendimento()
        self.addCleanup(self.caso.doCleanups)
        self.caso.setUp()
        self.dados = self.caso.dados

        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.indice = Path(pasta.name) / "indice"

    def iniciar(self, *, chave=CHAVE_FICTICIA, rag=None, **configuracao):
        app = create_app(Settings(database_path=self.dados.db.path, private_path=self.dados.arquivos.raiz,
                                  index_path=self.indice, n8n_chave_api=chave, **configuracao), conector_rag=rag)
        self.addCleanup(app.state.operational_database.close)
        self.addCleanup(app.state.acervo.fechar)
        self.base = servir(self, app)

    def postar(self, rota, dados, *, pessoa=None, chave=None):
        headers = {"Content-Type": "application/json"}
        if pessoa is not None:
            headers["Authorization"] = "Bearer " + self.dados.tokens[pessoa]
        if chave is not None:
            headers["X-EduOrienta-Workflow-Key"] = chave
        requisicao = Request(self.base + rota, json.dumps(dados).encode(), headers=headers)
        try:
            resposta = urlopen(requisicao, timeout=5)
        except HTTPError as erro:
            resposta = erro
        with resposta:
            return resposta.status, json.load(resposta)

    def test_registro_e_reenvio_com_extracao(self):
        self.iniciar()
        anexo = self.caso.anexar()
        evento = self.caso.evento(anexos=[anexo.id]).model_dump(mode="json")
        self.assertEqual(401, self.postar(REGISTRO, evento, chave=CHAVE_FICTICIA)[0])
        self.assertEqual(404, self.postar(REGISTRO, evento, pessoa="B")[0])
        status, referencia = self.postar(REGISTRO, evento, pessoa="A")
        self.assertEqual(202, status)
        self.assertEqual({"execucao_id"}, set(referencia))
        self.assertEqual((202, referencia), self.postar(REGISTRO, evento, pessoa="A"))
        self.assertEqual(403, self.postar(EXECUCAO, referencia, pessoa="R")[0])
        self.assertEqual(403, self.postar(EXECUCAO, referencia, chave=CHAVE_FICTICIA + "-outra")[0])
        self.assertEqual(422, self.postar(EXECUCAO, {**referencia, "ator_id": "R"}, chave=CHAVE_FICTICIA)[0])
        status, resultado = self.postar(EXECUCAO, referencia, chave=CHAVE_FICTICIA)
        self.assertEqual(200, status)
        self.assertEqual(referencia["execucao_id"], resultado["execucao_id"])
        self.assertFalse(resultado["encaminhamento"]["repetida"])
        status, repetido = self.postar(EXECUCAO, referencia, chave=CHAVE_FICTICIA)
        self.assertEqual(200, status)
        self.assertTrue(repetido["encaminhamento"]["repetida"])
        self.assertEqual(resultado["encaminhamento"]["minuta_id"], repetido["encaminhamento"]["minuta_id"])
        self.assertEqual(1, repetido["encaminhamento"]["versao_minuta"])

    def test_orientacao_passa_so_a_pergunta_ao_conector_configurado(self):
        class AcervoFicticio:
            def responder(self, entrada):
                perguntas.append(entrada.model_dump())
                return RespostaRAGV1(resultado="sem_evidencia", texto="Nenhum trecho confirmado neste recorte.",
                                     ano_letivo=entrada.ano_letivo, fontes=[], requer_revisao=True)

        perguntas = []
        self.iniciar(rag=AcervoFicticio())
        evento = self.caso.evento(pergunta_geral="Qual é a orientação geral sobre QA-COR?")
        status, referencia = self.postar(REGISTRO, evento.model_dump(mode="json"), pessoa="A")
        self.assertEqual(202, status)
        status, recibo = self.postar(EXECUCAO, referencia, chave=CHAVE_FICTICIA)
        self.assertEqual(200, status)
        self.assertEqual([{"pergunta": evento.pergunta_geral, "categoria": "SED10", "ano_letivo": 2027}], perguntas)
        self.assertNotIn(evento.pergunta_geral, json.dumps(recibo, ensure_ascii=False))
        dados = recibo["encaminhamento"]
        self.assertIsNone(self.dados.repo.obter_minuta(dados["minuta_id"], dados["versao_minuta"]).revisao)

    def test_ponto_de_entrada_padrao_orienta_pelo_indice_com_fonte_ficticia_autorizada(self):
        evento = self.caso.evento(pergunta_geral="Qual é a fonte institucional de teste?")

        def executar():
            return self.postar(EXECUCAO, referencia, chave=CHAVE_FICTICIA)

        with acervo_sintetico() as (pacote, _, fonte):
            acervo = pacote.parent / "acervo"
            self.iniciar(acervo_ficticio=acervo)
            status, referencia = self.postar(REGISTRO, evento.model_dump(mode="json"), pessoa="A")
            self.assertEqual(202, status)
            # Sem índice, a API responde indisponibilidade, preserva o pedido e não cria a pasta.
            status, erro = executar()
            self.assertEqual((503, "FONTE_INDISPONIVEL"), (status, erro["codigo"]))
            self.assertFalse(self.indice.exists())
            self.assertEqual(self.dados.pedido, self.dados.repo.obter_solicitacao(evento.protocolo))

            politica = indexar_acervo.PoliticaIA01(acervo, natureza="ficticio")
            with redirect_stdout(StringIO()):
                self.assertEqual(0, indexar_acervo.main(["--indice", str(self.indice), "sincronizar", str(pacote)],
                                                        politica=politica, provedor=EmbeddingSimulado()))
            # A mesma execução conclui depois da indexação, sem reiniciar a API.
            status, recibo = executar()
        self.assertEqual(200, status)
        dados = recibo["encaminhamento"]
        minuta = self.dados.repo.obter_minuta(dados["minuta_id"], dados["versao_minuta"])
        self.assertEqual([(fonte["id_fonte"], fonte["versao"], "p. 1")],
                         [(f.id, f.versao, f.localizador) for f in minuta.fontes])
        self.assertIn("Fonte institucional de teste", minuta.texto)
        self.assertEqual(("aguardando_revisao", None), (minuta.situacao, minuta.revisao))

    def test_ponto_de_entrada_operacional_nao_envia_pergunta_sem_fonte_autorizada(self):
        with redirect_stdout(StringIO()):
            indexar_acervo.main(["--indice", str(self.indice), "expurgar"])
        self.iniciar()
        evento = self.caso.evento(pergunta_geral="Qual é a fonte institucional de teste?")
        _, referencia = self.postar(REGISTRO, evento.model_dump(mode="json"), pessoa="A")
        with patch.object(EmbeddingOpenAI, "gerar", side_effect=AssertionError("pergunta enviada ao provedor")):
            status, erro = self.postar(EXECUCAO, referencia, chave=CHAVE_FICTICIA)
        self.assertEqual((503, "FONTE_INDISPONIVEL"), (status, erro["codigo"]))

    def test_acervo_ficticio_e_recusado_em_producao(self):
        with self.assertRaisesRegex(ValueError, "acervo fictício"):
            Settings(app_env="producao", acervo_ficticio=self.indice)

    def test_revogacao_da_sessao_bloqueia_evento_registrado(self):
        self.iniciar()
        evento = self.caso.evento(anexos=[self.caso.anexar().id]).model_dump(mode="json")
        status, referencia = self.postar(REGISTRO, evento, pessoa="A")
        self.assertEqual(202, status)
        sair(self.dados.db, self.dados.tokens["A"])
        self.assertEqual(401, self.postar(EXECUCAO, referencia, chave=CHAVE_FICTICIA)[0])
        self.assertEqual(self.dados.pedido, self.dados.repo.obter_solicitacao(evento["protocolo"]))

    def test_chave_de_servico_ausente_desabilita_a_integracao(self):
        self.iniciar(chave=None)
        evento = self.caso.evento(anexos=[self.caso.anexar().id]).model_dump(mode="json")
        self.assertEqual(503, self.postar(REGISTRO, evento, pessoa="A")[0])

    def test_export_transmite_apenas_a_referencia_com_credenciais_distintas(self):
        caminho = Path(__file__).resolve().parents[1] / "workflows/n8n/ia07_atendimento.json"
        export = json.loads(caminho.read_text(encoding="utf-8"))
        entrada, entrega = export["nodes"]
        self.assertFalse(export["active"])
        self.assertEqual("headerAuth", entrada["parameters"]["authentication"])
        self.assertNotEqual(entrada["credentials"], entrega["credentials"])
        self.assertTrue(entrega["parameters"]["url"].endswith(EXECUCAO))
        self.assertEqual([{"name": "execucao_id", "value": "={{ $json.body.execucao_id }}"}],
                         entrega["parameters"]["bodyParameters"]["parameters"])
