"""Regressoes de identidade, versao estrita e publicacao atomica."""

import unittest

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.persistence.models import EntregaIndividual
from app.persistence.repository import ConflitoPersistencia, RepositorioOperacional, agora
from tests import test_repository as support


class RegressoesPersistenciaTests(unittest.TestCase):
    def setUp(self):
        self.cenario = support.RepositorioTests()
        self.cenario.setUp()
        self.addCleanup(self.cenario.tearDown)

    def test_nova_minuta_bloqueia_nova_entrega_antiga_mas_preserva_replay_historico(self):
        c = self.cenario
        pedido = c.pedido()
        primeira = c.aprovar(pedido)
        original = c.entregar(pedido, primeira, "entrega-original")
        c.repo.salvar_minuta(c.minuta(pedido, "OUTRO-ID-MESMO-PEDIDO", 2))
        with self.assertRaises(ConflitoPersistencia):
            c.entregar(pedido, primeira, "nova-tentativa")
        replay = c.entregar(pedido, primeira, "entrega-original")
        self.assertTrue(replay.repetida)
        self.assertEqual(replay.dados, original.dados)

    def test_nova_versao_gerencial_bloqueia_publicacao_antiga_e_preserva_snapshot(self):
        c = self.cenario
        relatorio = c.relatorio()
        c.repo.salvar_relatorio(relatorio)
        c.repo.salvar_revisao_gerencial(c.revisao_gerencial(relatorio))
        original = c.repo.publicar_gerencial(relatorio.id, 1, "publicacao-original", ator_id="G")
        c.repo.salvar_relatorio(c.relatorio(versao=2))
        with self.assertRaises(ConflitoPersistencia):
            c.repo.publicar_gerencial(relatorio.id, 1, "nova-tentativa", ator_id="G")
        replay = c.repo.publicar_gerencial(relatorio.id, 1, "publicacao-original", ator_id="G")
        self.assertEqual(replay.dados, original.dados)
        self.assertTrue(replay.repetida)

    def test_numero_da_versao_nao_aceita_booleano_texto_ou_float(self):
        c = self.cenario
        pedido = c.pedido()
        minuta = c.aprovar(pedido)
        relatorio = c.relatorio()
        c.repo.salvar_relatorio(relatorio)
        c.repo.salvar_revisao_gerencial(c.revisao_gerencial(relatorio))
        eventos = c.repo.listar_eventos()
        for invalida in (True, False, 1.0, "1", 0):
            with self.subTest(versao=invalida):
                with self.assertRaises(ValidationError):
                    c.repo.entregar_individual(pedido.protocolo, minuta.id, invalida, "k", titular_id="A")
                with self.assertRaises(ValidationError):
                    c.repo.publicar_gerencial(relatorio.id, invalida, "k", ator_id="G")
                with self.assertRaises(ValidationError):
                    c.repo.obter_minuta(minuta.id, invalida)
                with self.assertRaises(ValidationError):
                    c.repo.obter_relatorio(relatorio.id, invalida)
        self.assertEqual(c.repo.listar_eventos(), eventos)

    def test_mesmo_protocolo_nao_admite_duas_minutas_com_mesma_versao(self):
        c = self.cenario
        pedido = c.pedido()
        original = c.minuta(pedido)
        c.repo.salvar_minuta(original)
        with self.assertRaises(ConflitoPersistencia):
            c.repo.salvar_minuta(c.minuta(pedido, "OUTRA-MINUTA", 1))
        self.assertEqual(c.repo.obter_minuta(original.id, 1), original)

    def test_banco_impede_entrega_para_titular_de_outro_pedido(self):
        c = self.cenario
        pedido = c.pedido()
        minuta = c.aprovar(pedido)
        with self.assertRaises(IntegrityError), c.db.transaction() as session:
            session.add(EntregaIndividual(id="entrega-invalida", artefato_id=minuta.id, versao=1,
                                         protocolo=pedido.protocolo, titular_id="B", payload={}, entregue_em=agora()))

    def test_publicacao_gerencial_falha_atomica_e_retry_nao_duplica(self):
        c = self.cenario
        relatorio = c.relatorio()
        c.repo.salvar_relatorio(relatorio)
        c.repo.salvar_revisao_gerencial(c.revisao_gerencial(relatorio))
        eventos = c.repo.listar_eventos()
        for etapa in ("apos_entrega", "apos_evento", "apos_idempotencia"):
            def falhar(nome):
                if nome == etapa:
                    raise RuntimeError("Falha ficticia de publicacao")

            repo = RepositorioOperacional(c.db, fault_hook=falhar)
            with self.subTest(etapa=etapa), self.assertRaises(RuntimeError):
                repo.publicar_gerencial(relatorio.id, 1, "publicar", ator_id="G")
            self.assertEqual(c.repo.obter_relatorio(relatorio.id, 1).situacao, "aprovada")
            self.assertEqual(c.repo.listar_eventos(), eventos)
        primeiro = c.repo.publicar_gerencial(relatorio.id, 1, "publicar", ator_id="G")
        segundo = c.repo.publicar_gerencial(relatorio.id, 1, "publicar", ator_id="G")
        self.assertFalse(primeiro.repetida)
        self.assertTrue(segundo.repetida)
        self.assertEqual(primeiro.dados, segundo.dados)
