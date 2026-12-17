"""Atendimento e complemento com sessões e persistência reais e dados fictícios."""

import unittest
from unittest.mock import patch

from sqlalchemy import func, select

from app.agente import Contexto, executar
from app.contracts.v1.enums import FormatoEntrada, Situacao
from app.contracts.v1.models import RespostaRAGV1
from app.operational.atendimento import AtendimentoRegistrado, preparar_atendimento
from app.operational.auth import AcessoRecusado, autenticar
from app.operational.review import ServicoProcessamento, ServicoRevisao, fingerprint
from app.persistence.models import EntregaIndividual, Extracao, VersaoIndividual
from app.persistence.repository import ConflitoPersistencia
from tests import test_ia06_ferramentas as suporte


class TestAtendimento(unittest.TestCase):
    def setUp(self):
        self.dados = suporte.FerramentasTests()
        self.addCleanup(self.dados.doCleanups)
        self.dados.setUp()

    def contexto(self, pessoa="A", **opcoes):
        return Contexto(self.dados.db, self.dados.arquivos, self.dados.tokens[pessoa], **opcoes)

    def evento(self, pedido=None, chave="evento-inicial", **opcoes):
        pedido = pedido or self.dados.pedido
        return AtendimentoRegistrado(protocolo=pedido.protocolo, versao_solicitacao=pedido.versao,
                                     chave_idempotencia=chave, **opcoes)

    def anexar(self, nome="original.json"):
        return self.dados.anexar((suporte.QA / "QA-ENT-06_entrada_estruturada.json").read_bytes(),
                                FormatoEntrada.JSON, nome)

    def test_documentos_geram_minuta_revisavel_e_reenvio_reconhece_recibo(self):
        anexo = self.anexar()
        evento = self.evento(anexos=[anexo.id])
        primeiro = preparar_atendimento(self.contexto(), evento)
        with patch("app.operational.atendimento.executar", side_effect=AssertionError("reenvio chamou ferramenta")):
            segundo = preparar_atendimento(self.contexto(), evento)
        self.assertEqual((primeiro.minuta_id, 1), (segundo.minuta_id, segundo.versao_minuta))
        self.assertFalse(primeiro.repetida)
        self.assertTrue(segundo.repetida)
        minuta = self.dados.repo.obter_minuta(primeiro.minuta_id, primeiro.versao_minuta)
        self.assertEqual("aguardando_revisao", minuta.situacao)
        self.assertIsNone(minuta.revisao)
        self.assertTrue(minuta.verificacoes)
        self.assertTrue(all(origem.anexo_id == anexo.id for v in minuta.verificacoes for origem in v.origens))
        with self.dados.db.session() as session:
            for classe, total in ((Extracao, 1), (VersaoIndividual, 1), (EntregaIndividual, 0)):
                self.assertEqual(total, session.scalar(select(func.count()).select_from(classe)))

    def test_orientacao_recebe_pergunta_publica_sem_dados_do_pedido(self):
        perguntas = []

        class AcervoFicticio:
            def responder(self, entrada):
                perguntas.append(entrada.model_dump())
                return RespostaRAGV1(resultado="sem_evidencia", texto="Sem trecho autorizado para a orientação.",
                                     ano_letivo=entrada.ano_letivo, fontes=[], requer_revisao=True)

        entrada = self.evento(pergunta_geral="Qual é a orientação geral sobre QA-COR?")
        recibo = preparar_atendimento(self.contexto(rag=AcervoFicticio()), entrada)
        minuta = self.dados.repo.obter_minuta(recibo.minuta_id, recibo.versao_minuta)
        self.assertEqual([{"pergunta": entrada.pergunta_geral, "categoria": "SED10", "ano_letivo": 2027}], perguntas)
        self.assertEqual("aguardando_revisao", minuta.situacao)
        self.assertTrue(minuta.pendencias)
        self.assertNotIn(self.dados.pedido.mensagem, minuta.texto)

    def test_complemento_preserva_serie_e_exige_documento_novo(self):
        original = self.anexar()
        inicial = preparar_atendimento(self.contexto(), self.evento(anexos=[original.id]))
        anterior = self.dados.repo.obter_minuta(inicial.minuta_id, 1)
        revisor = autenticar(self.dados.db, self.dados.tokens["R"])
        ServicoRevisao(self.dados.db, revisor).revisar(
            anterior.id, 1, "solicitar_complementacao", "Acrescente o original fictício.",
            fingerprint(anterior), "complemento", protocolo=anterior.protocolo,
        )
        pedido = self.dados.repo.obter_solicitacao(anterior.protocolo)
        self.assertEqual(Situacao.AGUARDANDO_COMPLEMENTACAO, pedido.situacao)
        with self.assertRaises(ConflitoPersistencia):
            preparar_atendimento(self.contexto(), self.evento(pedido, "so-original", anexos=[original.id]))
        novo = self.anexar("complemento.json")
        recibo = preparar_atendimento(self.contexto(), self.evento(pedido, "evento-complemento", anexos=[original.id, novo.id]))
        self.assertEqual((anterior.protocolo, anterior.id, 2), (recibo.protocolo, recibo.minuta_id, recibo.versao_minuta))
        self.assertIsNotNone(self.dados.repo.obter_minuta(anterior.id, 1).revisao)
        self.assertIsNone(self.dados.repo.obter_minuta(anterior.id, 2).revisao)
        with self.dados.db.session() as session:
            self.assertEqual(2, session.scalar(select(func.count()).select_from(Extracao)))

    def test_ferramenta_da_ia06_encaminha_ate_a_fila_de_revisao(self):
        anexo = self.anexar()
        entrada = self.evento(anexos=[anexo.id]).model_dump()

        def encaminhar(pessoa="A", **mudancas):
            return executar("encaminhamento", {**entrada, **mudancas}, self.contexto(pessoa, encaminhar=preparar_atendimento))

        self.assertEqual(404, encaminhar("B").status)
        self.assertEqual(409, encaminhar(versao_solicitacao=entrada["versao_solicitacao"] + 1).status)
        self.assertEqual(self.dados.pedido, self.dados.repo.obter_solicitacao(entrada["protocolo"]))
        resposta = encaminhar()
        self.assertEqual(200, resposta.status)
        self.assertEqual(Situacao.AGUARDANDO_REVISAO, self.dados.repo.obter_solicitacao(entrada["protocolo"]).situacao)
        minuta = self.dados.repo.obter_minuta(resposta.dados.minuta_id, resposta.dados.versao_minuta)
        self.assertEqual("aguardando_revisao", minuta.situacao)
        self.assertIsNone(minuta.revisao)
        repetida = encaminhar()
        self.assertTrue(repetida.dados.repetida)
        self.assertEqual(resposta.dados.minuta_id, repetida.dados.minuta_id)

    def test_encaminhamento_conserva_o_status_da_ferramenta_que_falhou(self):
        entrada = self.evento(pergunta_geral="Qual é a orientação geral?")
        resposta = executar("encaminhamento", entrada.model_dump(), self.contexto(encaminhar=preparar_atendimento))
        self.assertEqual((503, "FONTE_INDISPONIVEL"), (resposta.status, resposta.erro.codigo))
        self.assertEqual(self.dados.pedido, self.dados.repo.obter_solicitacao(entrada.protocolo))

    def test_bloqueia_evento_de_terceiro_e_reverte_falha_de_gravacao(self):
        anexo = self.anexar()
        entrada = self.evento(anexos=[anexo.id])
        with self.assertRaises(AcessoRecusado):
            preparar_atendimento(self.contexto("B"), entrada)
        original = ServicoProcessamento.salvar_minuta_na_sessao

        def cair_apos_gravar(*args):
            original(*args)
            raise RuntimeError("Falha fictícia antes do commit")

        with patch.object(ServicoProcessamento, "salvar_minuta_na_sessao", cair_apos_gravar):
            with self.assertRaises(RuntimeError):
                preparar_atendimento(self.contexto(), entrada)
        self.assertEqual(self.dados.pedido, self.dados.repo.obter_solicitacao(entrada.protocolo))
        with self.dados.db.session() as session:
            for classe in (Extracao, VersaoIndividual):
                self.assertEqual(0, session.scalar(select(func.count()).select_from(classe)))
        self.assertFalse(preparar_atendimento(self.contexto(), entrada).repetida)
