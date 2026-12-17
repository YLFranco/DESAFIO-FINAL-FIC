"""Limites de execução, auditoria sanitizada e retomada do atendimento."""

import json
import unittest
from time import monotonic
from unittest.mock import patch
from urllib.request import Request, urlopen

import httpx
from sqlalchemy import func, select

from app.operational import atendimento
from app.operational.audit import EtapaEntrada, ServicoAuditoria, TIPO_EVENTO
from app.operational.auth import autenticar
from app.operational.limites_workflow import FalhaTransitoria, LimiteWorkflow, LimitesWorkflow, OrcamentoWorkflow
from app.persistence.models import Evento, Extracao, VersaoIndividual
from app.persistence.repository import PermissaoPersistencia
from app.services.documentos import ocr
from app.services.indice.embeddings import EmbeddingOpenAI
from app.services.rag import OrientacaoRAG
from tests import test_ia04_indice as indice_suporte
from tests import test_ia07_atendimento as suporte
from tests import test_ia07_workflow_http as http


class TestOrcamento(unittest.TestCase):
    def setUp(self):
        self.instante = 0.0
        self.auditoria = []

    def criar(self, **limites):
        return OrcamentoWorkflow(LimitesWorkflow(**limites), observar=lambda m, _: self.auditoria.append(m),
                                 relogio=lambda: self.instante)

    def test_limite_global_conta_chamadas_de_ferramentas_diferentes(self):
        orcamento = self.criar(chamadas=1)
        self.assertEqual("ok", orcamento.chamar("extracao", lambda _: "ok"))
        with self.assertRaisesRegex(LimiteWorkflow, "chamadas_excedidas"):
            orcamento.chamar("rag", lambda _: self.fail("chamou depois do limite"))
        self.assertEqual(1, len(self.auditoria))

    def test_falha_transitoria_respeita_tentativas_e_prazo_restante(self):
        orcamento = self.criar(tentativas=2, duracao_s=5.0)
        prazos = []

        def falhar(restante):
            prazos.append(restante)
            self.instante += 1.5
            raise FalhaTransitoria("timeout")

        with self.assertRaises(FalhaTransitoria):
            orcamento.chamar("rag", falhar, idempotente=True)
        self.assertEqual([5.0, 3.5], prazos)
        self.assertEqual([(1, 1500, "timeout"), (2, 1500, "timeout")],
                         [(m.tentativa, m.duracao_ms, m.erro) for m in self.auditoria])

    def test_falha_permanente_ou_operacao_nao_idempotente_nao_repete(self):
        def falhar(_):
            raise FalhaTransitoria("limite_provedor")

        with self.assertRaises(FalhaTransitoria):
            self.criar().chamar("rag", falhar)
        self.assertEqual(1, len(self.auditoria))
        with self.assertRaises(ZeroDivisionError):
            self.criar().chamar("rag", lambda _: 1 / 0, idempotente=True)
        self.assertEqual("falha_permanente", self.auditoria[-1].erro)
        self.assertEqual(2, len(self.auditoria))

    def test_rejeita_resultado_entregue_depois_do_prazo(self):
        orcamento = self.criar(duracao_s=1.0)

        def atrasar(_):
            self.instante += 1.1
            return "fora do prazo"

        with self.assertRaisesRegex(LimiteWorkflow, "prazo_excedido"):
            orcamento.chamar("extracao", atrasar, idempotente=True)
        self.assertEqual("falha", self.auditoria[0].resultado)

    def test_sondagem_do_tesseract_respeita_tempo_restante(self):
        with patch.object(ocr, "monotonic", side_effect=[10.0, 10.25]), patch.object(ocr.subprocess, "run") as rodar:
            rodar.return_value.stdout = "tesseract de teste\npor\n"
            self.assertEqual(("tesseract de teste", True), ocr.verificar_tesseract(prazo=10.5))
        self.assertEqual([0.5, 0.25], [c.kwargs["timeout"] for c in rodar.call_args_list])


class TestAtendimentoComLimites(unittest.TestCase):
    def setUp(self):
        self.caso = suporte.TestAtendimento()
        self.addCleanup(self.caso.doCleanups)
        self.caso.setUp()

    def test_repeticao_transitoria_gera_auditoria_associada_ao_id_da_api(self):
        anexo = self.caso.anexar()
        evento = self.caso.evento(anexos=[anexo.id])
        contexto = self.caso.contexto()
        original = atendimento._chamar
        chamadas = 0

        def executar(*args):
            nonlocal chamadas
            chamadas += 1
            if chamadas == 1:
                raise FalhaTransitoria("banco_ocupado")
            return original(*args)

        with patch.object(atendimento, "_chamar", side_effect=executar):
            recibo = atendimento.preparar_atendimento(contexto, evento)
            self.assertFalse(recibo.repetida)
            self.assertTrue(atendimento.preparar_atendimento(contexto, evento).repetida)
        self.assertEqual(2, chamadas)
        with contexto.database.session() as session:
            linhas = list(session.scalars(select(Evento).where(Evento.tipo == atendimento.AUDITORIA_TENTATIVA)
                                          .order_by(Evento.id)))
            self.assertEqual(2, len(linhas))
            self.assertEqual({str(contexto.correlacao_id)}, {linha.detalhes["execucao_id"] for linha in linhas})
            self.assertEqual(["banco_ocupado", None], [linha.detalhes["erro"] for linha in linhas])
            for linha in linhas:
                self.assertEqual(evento.protocolo, linha.protocolo)
                self.assertNotIn(anexo.id, str(linha.detalhes))
                self.assertIsNone(linha.detalhes["tokens_consumidos"])

    def test_orcamento_esgotado_preserva_versao_e_permite_reenvio(self):
        anexos = [self.caso.anexar(f"anexo-{i}.json").id for i in range(2)]
        evento = self.caso.evento(anexos=anexos)
        contexto = self.caso.contexto()
        with self.assertRaisesRegex(LimiteWorkflow, "chamadas_excedidas"):
            atendimento.preparar_atendimento(contexto, evento, limites=LimitesWorkflow(chamadas=1))
        with contexto.database.session() as session:
            for classe in (Extracao, VersaoIndividual):
                self.assertEqual(0, session.scalar(select(func.count()).select_from(classe)))
        recibo = atendimento.preparar_atendimento(contexto, evento, limites=LimitesWorkflow(chamadas=2))
        self.assertEqual((evento.protocolo, 1), (recibo.protocolo, recibo.versao_minuta))

    def test_api08_lista_tentativa_e_checkpoint_sem_ampliar_permissoes(self):
        anexo = self.caso.anexar()
        evento = self.caso.evento(anexos=[anexo.id])
        contexto = self.caso.contexto()
        auditoria = ServicoAuditoria(contexto.database)
        auditoria.executar_etapa(EtapaEntrada(execucao_id="PREPARACAO-TESTE", etapa="receber",
                                             ferramenta="processamento", entrada_sha256="a" * 64,
                                             protocolo=evento.protocolo), lambda _: None)
        atendimento.preparar_atendimento(contexto, evento)
        revisor = autenticar(contexto.database, self.caso.dados.tokens["R"])
        pagina = auditoria.listar(revisor, protocolo=evento.protocolo, limite=1)
        segunda = auditoria.listar(revisor, protocolo=evento.protocolo, apos_id=pagina[0]["id"])
        self.assertEqual([TIPO_EVENTO], [linha["tipo"] for linha in pagina])
        self.assertEqual([atendimento.AUDITORIA_TENTATIVA], [linha["tipo"] for linha in segunda])
        self.assertEqual(str(contexto.correlacao_id), segunda[0]["detalhes"]["execucao_id"])
        self.assertNotIn(anexo.id, str(segunda[0]["detalhes"]))
        cidadao = autenticar(contexto.database, contexto.credencial)
        with self.assertRaises(PermissaoPersistencia):
            auditoria.listar(cidadao, protocolo=evento.protocolo)

    def test_prazo_e_entregue_ao_conector_e_expiracao_preserva_estado(self):
        prazos = []

        class AcervoComPrazo:
            def responder(self, _):
                raise AssertionError("Foi chamado o caminho sem prazo")

            def responder_com_prazo(self, entrada, prazo):
                prazos.append(prazo)
                raise TimeoutError()

        entrada = self.caso.evento(pergunta_geral="Qual é o valor de QA-COR em 2027?")
        contexto = self.caso.contexto(rag=AcervoComPrazo())
        inicio = monotonic()
        with self.assertRaisesRegex(LimiteWorkflow, "prazo_excedido"):
            atendimento.preparar_atendimento(contexto, entrada, limites=LimitesWorkflow(duracao_s=2.0))
        self.assertEqual(1, len(prazos))
        self.assertGreater(prazos[0], inicio)
        self.assertLess(prazos[0], inicio + 3.0)
        self.assertEqual(self.caso.dados.pedido, self.caso.dados.repo.obter_solicitacao(entrada.protocolo))

    def test_auditoria_registra_tokens_da_consulta_sem_contar_reindexacao_ou_reenvio(self):
        consumos = iter((11, 7))

        def responder(_):
            return httpx.Response(200, json={
                "data": [{"index": 0, "embedding": [1.0, 0.0]}],
                "usage": {"total_tokens": next(consumos)},
            })

        provedor = EmbeddingOpenAI(dimensao=2, transporte=httpx.MockTransport(responder))
        indice_teste = indice_suporte.BaseIndice()
        self.addCleanup(indice_teste.doCleanups)
        indice_teste.setUp()
        texto = "Para este teste, o valor do marcador QA-COR é ALFA."
        fonte = indice_suporte.fonte("QA-FONTE-01", texto)
        indice = indice_teste.abrir(indice_suporte.PoliticaFicticia(fonte), provedor=provedor)
        contexto = self.caso.contexto(rag=OrientacaoRAG(indice))
        evento = self.caso.evento(pergunta_geral="Qual é o valor de QA-COR em 2027?")

        with patch.dict("os.environ", {"OPENAI_API_KEY": "chave-ficticia"}):
            indice.sincronizar([indice_suporte.documento(fonte, texto)])
            atendimento.preparar_atendimento(contexto, evento)
            self.assertTrue(atendimento.preparar_atendimento(contexto, evento).repetida)

        revisor = autenticar(contexto.database, self.caso.dados.tokens["R"])
        linhas = ServicoAuditoria(contexto.database).listar(revisor, protocolo=evento.protocolo)
        tentativa, = [linha["detalhes"] for linha in linhas if linha["tipo"] == atendimento.AUDITORIA_TENTATIVA]
        self.assertEqual(18, provedor.tokens_usados)
        self.assertEqual(str(contexto.correlacao_id), tentativa["execucao_id"])
        self.assertEqual((provedor.modelo, 7, ["QA-FONTE-01"]),
                         (tentativa["modelo"], tentativa["tokens_consumidos"], tentativa["fontes_ids"]))
        self.assertIsNone(tentativa["versao_prompt"])
        self.assertNotIn(evento.pergunta_geral, json.dumps(tentativa, ensure_ascii=False))


class TestAuditoriaWorkflowHTTP(unittest.TestCase):
    def test_tentativa_com_prazo_excedido_aparece_com_id_do_workflow(self):
        class AcervoComPrazo:
            def responder_com_prazo(self, entrada, prazo):
                raise TimeoutError()

        caso = http.TestWorkflowHTTP()
        self.addCleanup(caso.doCleanups)
        caso.setUp()
        caso.iniciar(rag=AcervoComPrazo())
        evento = caso.caso.evento(pergunta_geral="Qual é o valor de QA-COR em 2027?")
        status, referencia = caso.postar(http.REGISTRO, evento.model_dump(mode="json"), pessoa="A")
        self.assertEqual(202, status)
        status, erro = caso.postar(http.EXECUCAO, referencia, chave=http.CHAVE_FICTICIA)
        self.assertEqual(503, status)
        self.assertNotIn(evento.pergunta_geral, erro["mensagem"])
        pedido = caso.dados.repo.obter_solicitacao(evento.protocolo)
        self.assertEqual(caso.dados.pedido, pedido)

        rota = caso.base + f"/api/v1/auditoria/solicitacoes/{evento.protocolo}"
        requisicao = Request(rota, headers={"Authorization": "Bearer " + caso.dados.tokens["R"]})
        with urlopen(requisicao, timeout=5) as resposta:
            linhas = json.load(resposta)["eventos"]
        self.assertEqual([atendimento.AUDITORIA_TENTATIVA], [linha["tipo"] for linha in linhas])
        detalhes = linhas[0]["detalhes"]
        self.assertEqual(referencia["execucao_id"], detalhes["execucao_id"])
        self.assertEqual(("rag", "falha", "prazo_excedido"),
                         (detalhes["ferramenta"], detalhes["resultado"], detalhes["erro"]))
