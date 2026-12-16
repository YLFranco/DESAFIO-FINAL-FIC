"""Limites de execução, auditoria sanitizada e retomada do atendimento."""

import unittest
from unittest.mock import patch

from sqlalchemy import func, select

from app.operational import atendimento
from app.operational.limites_workflow import FalhaTransitoria, LimiteWorkflow, LimitesWorkflow, OrcamentoWorkflow
from app.persistence.models import Evento, Extracao, VersaoIndividual
from tests import test_ia07_atendimento as suporte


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
