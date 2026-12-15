"""API07 em SQLite real: concorrencia, rollback, identidade e versao exata."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import Barrier
import unittest

from pydantic import ValidationError
from sqlalchemy import func, select

from app.contracts.v1.enums import DecisaoRevisao, Perfil, Situacao
from app.contracts.v1.models import MinutaIndividualV1, RelatorioGerencialV1
from app.operational.review import ServicoProcessamento, ServicoRevisao, fingerprint
from app.operational.router_review import Decidir
from app.persistence.database import Database
from app.persistence.models import (
    EntregaGerencial, EntregaIndividual, Idempotencia, PapelUsuario,
    RevisaoIndividual, Usuario, VersaoIndividual,
)
from app.persistence.repository import ConflitoPersistencia, PermissaoPersistencia, RegistroNaoEncontrado
from tests import test_repository as support


@dataclass(frozen=True)
class Actor:
    id: str
    nome: str
    perfis: frozenset[Perfil]


REVISOR = Actor("R", "Revisor autenticado", frozenset({Perfil.REVISOR_INDIVIDUAL}))
GESTOR = Actor("G", "Gestor autenticado", frozenset({Perfil.GESTOR}))


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.c = support.RepositorioTests()
        self.c.setUp()
        self.addCleanup(self.c.tearDown)
        self.pedido = self.c.pedido()
        self.worker = ServicoProcessamento(self.c.db)
        self.srv = ServicoRevisao(self.c.db, REVISOR)

    def minuta(self, **changes):
        pedido = self.c.repo.obter_solicitacao(self.pedido.protocolo)
        self.worker.transicionar(pedido.protocolo, pedido.versao, Situacao.EM_PROCESSAMENTO)
        minuta = self.c.minuta(pedido, criada_em=pedido.criada_em, **changes)
        return self.worker.salvar_minuta(minuta)

    def revisar(self, minuta, decisao=DecisaoRevisao.APROVADA, key="decidir", srv=None, **kw):
        return (srv or self.srv).revisar(minuta.id, minuta.versao, decisao, "Conferencia humana ficticia",
                                       fingerprint(minuta), key, protocolo=minuta.protocolo, **kw)

    def liberar(self, minuta, key="liberar", srv=None):
        return (srv or self.srv).liberar(minuta.id, minuta.versao, fingerprint(minuta), key,
                                       protocolo=minuta.protocolo)

    def editar(self, minuta, key="editar", srv=None):
        return (srv or self.srv).editar(minuta.id, minuta.versao, "Texto corrigido ficticio",
                                      fingerprint(minuta), key, protocolo=minuta.protocolo)

    def test_jornada_registra_estados_identidade_instante_e_decisao(self):
        minuta = self.minuta()
        self.assertEqual(self.c.repo.obter_solicitacao(minuta.protocolo).situacao, Situacao.AGUARDANDO_REVISAO)
        decisao = self.revisar(minuta).dados
        self.assertEqual(decisao["revisor_id"], "R")
        self.assertEqual(decisao["versao"], 1)
        self.assertEqual(datetime.fromisoformat(decisao["instante"]).utcoffset(), timedelta(0))
        self.assertEqual(decisao["justificativa"], "Conferencia humana ficticia")
        self.assertEqual(self.c.repo.obter_solicitacao(minuta.protocolo).situacao, Situacao.APROVADA)
        entrega = self.liberar(minuta).dados
        self.assertEqual(entrega["titular_id"], "A")
        self.assertEqual(entrega["resposta"]["texto"], minuta.texto)
        self.assertEqual(self.c.repo.obter_solicitacao(minuta.protocolo).situacao, Situacao.RESPONDIDA)
        eventos = self.c.repo.listar_eventos(minuta.protocolo)
        transicoes = [e for e in eventos if e["tipo"] == "situacao_alterada"]
        self.assertEqual([e["detalhes"]["situacao_nova"] for e in transicoes], ["aprovada", "respondida"])
        self.assertTrue(all(e["detalhes"]["categoria"] == "SED10" for e in transicoes))

    def test_edicao_apos_aprovacao_preserva_decisao_antiga_e_cria_pendente(self):
        minuta = self.minuta()
        self.revisar(minuta)
        original = self.c.repo.obter_minuta(minuta.id, 1)
        nova = MinutaIndividualV1.model_validate(self.editar(minuta).dados["artefato"])
        self.assertEqual(nova.versao, 2)
        self.assertIsNone(nova.revisao)
        self.assertEqual(nova.situacao, "aguardando_revisao")
        self.assertEqual(self.c.repo.obter_minuta(minuta.id, 1), original)
        with self.assertRaises(ConflitoPersistencia):
            self.liberar(minuta)
        with self.assertRaises(ConflitoPersistencia):
            self.liberar(nova)
        self.revisar(nova, key="aprovar-v2")
        self.assertEqual(self.liberar(nova).dados["resposta"]["texto"], nova.texto)

    def test_edicao_apos_entrega_preserva_snapshot_e_exige_nova_aprovacao(self):
        minuta = self.minuta()
        self.revisar(minuta)
        entregue = self.liberar(minuta)
        self.editar(minuta)
        self.assertEqual(self.c.repo.obter_solicitacao(minuta.protocolo).situacao, Situacao.AGUARDANDO_REVISAO)
        replay = self.liberar(minuta)
        self.assertTrue(replay.repetida)
        self.assertEqual(replay.dados, entregue.dados)
        with self.assertRaises(ConflitoPersistencia):
            self.liberar(minuta, key="nova-entrega-antiga")

    def test_reprovacao_correcao_e_complemento_tem_destinos_distintos(self):
        for decisao, esperado in [(DecisaoRevisao.REPROVADA, Situacao.REPROVADA),
                                 (DecisaoRevisao.SOLICITAR_CORRECAO, Situacao.EM_CORRECAO),
                                 (DecisaoRevisao.SOLICITAR_COMPLEMENTACAO, Situacao.AGUARDANDO_COMPLEMENTACAO)]:
            with self.subTest(decisao=decisao):
                pedido = self.c.pedido("pedido-" + decisao)
                self.worker.transicionar(pedido.protocolo, 1, Situacao.EM_PROCESSAMENTO)
                minuta = self.worker.salvar_minuta(self.c.minuta(pedido, identifier="MINUTA-" + decisao,
                                                               criada_em=pedido.criada_em))
                self.revisar(minuta, decisao, key="decisao-" + decisao)
                self.assertEqual(self.c.repo.obter_solicitacao(pedido.protocolo).situacao, esperado)
                with self.assertRaises(ConflitoPersistencia):
                    self.liberar(minuta, key="liberar-" + decisao)

    def test_perfil_sessao_e_perfil_persistido_sao_necessarios(self):
        minuta = self.minuta()
        for ator in [GESTOR, Actor("R", "R", frozenset()), Actor("A", "A", REVISOR.perfis)]:
            with self.subTest(ator=ator):
                with self.assertRaises(PermissaoPersistencia):
                    self.revisar(minuta, srv=ServicoRevisao(self.c.db, ator))
        self.assertIsNone(self.c.repo.obter_minuta(minuta.id, 1).revisao)

    def test_reenvio_revalida_usuario_e_perfil(self):
        minuta = self.minuta()
        self.revisar(minuta)
        with self.c.db.transaction() as session:
            session.get(Usuario, "R").ativo = False
        with self.assertRaises(PermissaoPersistencia):
            self.revisar(minuta)

    def test_estado_anterior_e_versao_da_solicitacao_sao_obrigatorios(self):
        for destino in [Situacao.APROVADA, Situacao.RESPONDIDA, Situacao.AGUARDANDO_REVISAO]:
            with self.assertRaises(ConflitoPersistencia):
                self.srv.transicionar(self.pedido.protocolo, 1, destino, "Tentativa", "key-" + destino)
        self.srv.transicionar(self.pedido.protocolo, 1, Situacao.EM_PROCESSAMENTO, "Iniciar", "iniciar")
        with self.assertRaises(ConflitoPersistencia):
            self.srv.transicionar(self.pedido.protocolo, 1, Situacao.ERRO_PROCESSAMENTO, "Erro", "falhar")
        self.srv.transicionar(self.pedido.protocolo, 2, Situacao.ERRO_PROCESSAMENTO, "Erro", "falhar")
        self.assertEqual(self.c.repo.obter_solicitacao(self.pedido.protocolo).situacao, Situacao.ERRO_PROCESSAMENTO)

    def test_worker_nao_tem_aprovacao_e_nao_salva_decisao_embutida(self):
        self.assertFalse(hasattr(self.worker, "revisar"))
        self.assertFalse(hasattr(self.worker, "liberar"))
        with self.assertRaises(ConflitoPersistencia):
            self.worker.transicionar(self.pedido.protocolo, 1, Situacao.APROVADA)
        minuta = self.minuta()
        self.revisar(minuta)
        with self.assertRaises(ConflitoPersistencia):
            self.worker.salvar_minuta(self.c.repo.obter_minuta(minuta.id, 1))

    def test_revisao_nao_aceita_versao_antiga_ou_outro_protocolo(self):
        minuta = self.minuta()
        self.editar(minuta)
        with self.assertRaises(ConflitoPersistencia):
            self.revisar(minuta)
        with self.assertRaises(RegistroNaoEncontrado):
            self.srv.revisar(minuta.id, 2, DecisaoRevisao.APROVADA, "Teste", fingerprint(minuta),
                             "outro-protocolo", protocolo="LAB-EDU-9999")
        with self.assertRaises(ConflitoPersistencia):
            self.c.repo.salvar_revisao_individual(self.c.revisao(minuta))

    def test_hash_incorreto_impede_decisao_e_entrega(self):
        minuta = self.minuta()
        with self.assertRaises(ConflitoPersistencia):
            self.srv.revisar(minuta.id, 1, "aprovada", "Teste", "0" * 64, "hash-errado", protocolo=minuta.protocolo)
        self.revisar(minuta)
        with self.c.db.transaction() as session:
            row = session.get(VersaoIndividual, (minuta.id, 1))
            row.payload = dict(row.payload, texto="Texto alterado fora da revisao")
        adulterada = self.c.repo.obter_minuta(minuta.id, 1)
        with self.assertRaises(ConflitoPersistencia):
            self.liberar(adulterada)

    def test_fonte_restrita_ausente_ou_outro_ciclo_bloqueia_aprovacao(self):
        for estado in ["RESTRITO", "PENDENTE_VALIDACAO", "HISTORICO", "EXCLUIDO", "SEM_FONTE", "OUTRO_CICLO"]:
            with self.subTest(estado=estado):
                pedido = self.c.pedido("fonte-" + estado)
                self.worker.transicionar(pedido.protocolo, 1, Situacao.EM_PROCESSAMENTO)
                data = self.c.minuta(pedido, identifier="MINUTA-" + estado, criada_em=pedido.criada_em).model_dump()
                if estado == "SEM_FONTE":
                    data["fontes"] = []
                elif estado == "OUTRO_CICLO":
                    data["fontes"][0]["ano_letivo"] = 2026
                else:
                    data["fontes"][0]["estado"] = estado
                minuta = self.worker.salvar_minuta(MinutaIndividualV1.model_validate(data))
                with self.assertRaises(ConflitoPersistencia):
                    self.revisar(minuta, key="revisar-" + estado)

    def test_reenvio_identico_nao_duplica_e_chave_divergente_conflita(self):
        minuta = self.minuta()
        primeiro = self.revisar(minuta)
        self.assertTrue(self.revisar(minuta).repetida)
        with self.assertRaises(ConflitoPersistencia):
            self.revisar(minuta, DecisaoRevisao.REPROVADA)
        self.assertEqual(self.revisar(minuta).dados, primeiro.dados)
        entrega = self.liberar(minuta)
        outra = self.liberar(minuta, "outra-chave")
        self.assertTrue(outra.repetida)
        self.assertEqual(entrega.dados, outra.dados)
        with self.c.db.session() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(EntregaIndividual)), 1)

    def test_rollback_da_decisao_e_da_entrega_nao_deixa_idempotencia(self):
        minuta = self.minuta()
        def falhar(checkpoint):
            if checkpoint in {"apos_revisao", "apos_entrega"}:
                raise RuntimeError("interrupcao controlada")
        srv = ServicoRevisao(self.c.db, REVISOR, fault_hook=falhar)
        with self.assertRaises(RuntimeError):
            self.revisar(minuta, srv=srv)
        self.assertIsNone(self.c.repo.obter_minuta(minuta.id, 1).revisao)
        self.assertEqual(self.c.repo.obter_solicitacao(minuta.protocolo).situacao, Situacao.AGUARDANDO_REVISAO)
        with self.c.db.session() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Idempotencia).where(
                Idempotencia.operacao.like("api07_%"))), 0)
        self.revisar(minuta)
        with self.assertRaises(RuntimeError):
            self.liberar(minuta, srv=srv)
        self.assertEqual(self.c.repo.obter_solicitacao(minuta.protocolo).situacao, Situacao.APROVADA)
        self.assertFalse(self.liberar(minuta).repetida)

    def test_revisao_gerencial_independente_nao_aprova_individual(self):
        minuta = self.minuta(identifier="ARTEFATO")
        relatorio = self.c.relatorio(identifier="ARTEFATO")
        self.worker.salvar_relatorio(relatorio)
        gestor = ServicoRevisao(self.c.db, GESTOR)
        with self.assertRaises(PermissaoPersistencia):
            self.srv.revisar(relatorio.id, 1, "aprovada", "Teste", fingerprint(relatorio), "gerencial", gerencial=True)
        gestor.revisar(relatorio.id, 1, "aprovada", "Teste", fingerprint(relatorio), "gerencial", gerencial=True)
        gestor.liberar(relatorio.id, 1, fingerprint(relatorio), "publicar", gerencial=True)
        self.assertIsNone(self.c.repo.obter_minuta(minuta.id, 1).revisao)
        self.assertEqual(self.c.repo.obter_solicitacao(minuta.protocolo).situacao, Situacao.AGUARDANDO_REVISAO)
        with self.assertRaises(ConflitoPersistencia):
            self.liberar(minuta)

    def test_corpo_http_rejeita_identidade_instante_e_perfil(self):
        body = dict(esperado_sha256="0" * 64, chave_idempotencia="id", decisao="aprovada", justificativa="Teste")
        for campo, valor in [("revisor_id", "G"), ("instante", "2026-01-01T00:00:00Z"), ("perfil", "gestor")]:
            with self.assertRaises(ValidationError):
                Decidir.model_validate(dict(body, **{campo: valor}))

    def test_dois_revisores_concorrentes_so_registram_uma_decisao(self):
        minuta = self.minuta()
        self.c.repo.registrar_usuario("R2", "Outra pessoa revisora", [Perfil.REVISOR_INDIVIDUAL])
        outro = Actor("R2", "Outra pessoa revisora", REVISOR.perfis)
        barrier = Barrier(2)
        def decidir(number):
            db = Database(self.c.path)
            try:
                srv = ServicoRevisao(db, REVISOR if number == 0 else outro)
                barrier.wait(timeout=10)
                try:
                    return self.revisar(minuta, key=f"decisao-{number}", srv=srv).repetida
                except ConflitoPersistencia:
                    return "conflito"
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(decidir, range(2)))
        self.assertCountEqual(resultados, [False, "conflito"])
        with self.c.db.session() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(RevisaoIndividual)), 1)

    def test_duas_entregas_concorrentes_persistem_um_unico_snapshot(self):
        minuta = self.minuta()
        self.revisar(minuta)
        barrier = Barrier(2)
        def liberar(number):
            db = Database(self.c.path)
            try:
                barrier.wait(timeout=10)
                return self.liberar(minuta, key=f"entrega-{number}", srv=ServicoRevisao(db, REVISOR))
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(liberar, range(2)))
        self.assertEqual(sum(not r.repetida for r in resultados), 1)
        self.assertEqual(resultados[0].dados, resultados[1].dados)
        with self.c.db.session() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(EntregaIndividual)), 1)

    def test_corrida_edicao_entrega_nunca_entrega_texto_sem_aprovacao(self):
        minuta = self.minuta()
        self.revisar(minuta)
        barrier = Barrier(2)
        def operar(number):
            db = Database(self.c.path)
            try:
                srv = ServicoRevisao(db, REVISOR)
                barrier.wait(timeout=10)
                try:
                    if number:
                        return self.editar(minuta, srv=srv)
                    return self.liberar(minuta, srv=srv)
                except ConflitoPersistencia:
                    return "conflito"
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(operar, range(2)))
        self.assertNotEqual(resultados[1], "conflito")
        self.assertEqual(self.c.repo.obter_solicitacao(minuta.protocolo).situacao, Situacao.AGUARDANDO_REVISAO)
        with self.c.db.session() as session:
            entregas = list(session.scalars(select(EntregaIndividual)))
            self.assertLessEqual(len(entregas), 1)
            for entrega in entregas:
                self.assertEqual(entrega.versao, 1)
                self.assertEqual(entrega.payload["resposta"]["texto"], minuta.texto)

    def test_reinicio_preserva_decisao_entrega_e_reenvio(self):
        minuta = self.minuta()
        self.revisar(minuta)
        primeira = self.liberar(minuta)
        self.c.reiniciar()
        srv = ServicoRevisao(self.c.db, REVISOR)
        self.assertEqual(srv.consultar(minuta.id, 1, protocolo=minuta.protocolo)["artefato"]["revisao"]["revisor_id"], "R")
        repetida = self.liberar(minuta, srv=srv)
        self.assertTrue(repetida.repetida)
        self.assertEqual(primeira.dados, repetida.dados)

    def test_abertura_e_resolucao_de_complemento_tem_mesma_pendencia(self):
        minuta = self.minuta()
        self.revisar(minuta, DecisaoRevisao.SOLICITAR_COMPLEMENTACAO)
        pedido = self.c.repo.obter_solicitacao(minuta.protocolo)
        self.worker.transicionar(pedido.protocolo, pedido.versao, Situacao.EM_PROCESSAMENTO)
        eventos = [e for e in self.c.repo.listar_eventos(minuta.protocolo) if "pendencia_acao" in e["detalhes"]]
        self.assertEqual([e["detalhes"]["pendencia_acao"] for e in eventos], ["abertura", "resolucao"])
        self.assertEqual(eventos[0]["detalhes"]["pendencia_id"], eventos[1]["detalhes"]["pendencia_id"])

    def test_transicoes_humanas_persistem_justificativa_sem_substituir_motivo_documental(self):
        for index, (destino, justificativa) in enumerate([
            (Situacao.EM_PROCESSAMENTO, "Iniciar conferencia humana"),
            (Situacao.AGUARDANDO_COMPLEMENTACAO, "Documento precisa de complemento"),
            (Situacao.EM_PROCESSAMENTO, "Retomar apos complemento conferido"),
        ]):
            pedido = self.c.repo.obter_solicitacao(self.pedido.protocolo)
            self.srv.transicionar(pedido.protocolo, pedido.versao, destino, justificativa, f"humano-{index}")
            evento = self.c.repo.listar_eventos(pedido.protocolo)[-1]
            self.assertEqual(evento["detalhes"]["justificativa"], justificativa)
            self.assertEqual(evento["detalhes"]["origem"], "transicao_humana")
            self.assertEqual(evento["ator_id"], "R")
        eventos = [e for e in self.c.repo.listar_eventos(self.pedido.protocolo)
                   if "pendencia_acao" in e["detalhes"]]
        self.assertEqual([e["detalhes"]["pendencia_acao"] for e in eventos], ["abertura", "resolucao"])
        self.assertTrue(all(e["detalhes"]["motivo"] == "complementacao_documental" for e in eventos))
        self.assertEqual(eventos[0]["detalhes"]["pendencia_id"], eventos[1]["detalhes"]["pendencia_id"])

    def test_worker_reenvia_minuta_original_apos_decisao_edicao_e_entrega_sem_reaplicar(self):
        original = self.minuta()
        self.revisar(original)

        def conferir_reenvio(entrada):
            pedido = self.c.repo.obter_solicitacao(original.protocolo)
            eventos = self.c.repo.listar_eventos()
            persistida = self.c.repo.obter_minuta(entrada.id, entrada.versao)
            self.assertEqual(self.worker.salvar_minuta(entrada), persistida)
            self.assertEqual(self.c.repo.obter_solicitacao(original.protocolo), pedido)
            self.assertEqual(self.c.repo.listar_eventos(), eventos)

        conferir_reenvio(original)
        nova = MinutaIndividualV1.model_validate(self.editar(original).dados["artefato"])
        conferir_reenvio(original)
        self.assertIsNone(self.c.repo.obter_minuta(nova.id, nova.versao).revisao)
        self.revisar(nova, key="aprovar-v2")
        entrega = self.liberar(nova, key="entregar-v2").dados
        conferir_reenvio(nova)
        conferir_reenvio(original)
        self.assertEqual(self.c.repo.obter_solicitacao(original.protocolo).situacao, Situacao.RESPONDIDA)
        with self.c.db.session() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(EntregaIndividual)), 1)
        self.assertEqual(self.liberar(nova, key="entregar-v2").dados, entrega)

    def test_worker_reenvia_relatorio_original_apos_decisao_edicao_e_publicacao(self):
        original = self.c.relatorio()
        self.worker.salvar_relatorio(original)
        gestor = ServicoRevisao(self.c.db, GESTOR)
        gestor.revisar(original.id, 1, "aprovada", "Conferencia gerencial", fingerprint(original),
                       "aprovar-gerencial-1", gerencial=True)

        def conferir_reenvio(entrada):
            pedido = self.c.repo.obter_solicitacao(self.pedido.protocolo)
            eventos = self.c.repo.listar_eventos()
            persistida = self.c.repo.obter_relatorio(entrada.id, entrada.versao)
            self.assertEqual(self.worker.salvar_relatorio(entrada), persistida)
            self.assertEqual(self.c.repo.obter_solicitacao(self.pedido.protocolo), pedido)
            self.assertEqual(self.c.repo.listar_eventos(), eventos)

        conferir_reenvio(original)
        nova = RelatorioGerencialV1.model_validate(gestor.editar(
            original.id, 1, "Relatorio corrigido", fingerprint(original), "editar-gerencial", gerencial=True,
        ).dados["artefato"])
        conferir_reenvio(original)
        self.assertIsNone(self.c.repo.obter_relatorio(nova.id, 2).revisao)
        gestor.revisar(nova.id, 2, "aprovada", "Conferencia da nova versao", fingerprint(nova),
                       "aprovar-gerencial-2", gerencial=True)
        publicado = gestor.liberar(nova.id, 2, fingerprint(nova), "publicar-gerencial", gerencial=True).dados
        conferir_reenvio(nova)
        conferir_reenvio(original)
        self.assertEqual(self.c.repo.obter_relatorio(nova.id, 2).situacao, "publicada")
        self.assertEqual(self.c.repo.obter_solicitacao(self.pedido.protocolo).situacao, Situacao.RECEBIDA)
        with self.c.db.session() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(EntregaGerencial)), 1)
            self.assertEqual(session.scalar(select(func.count()).select_from(EntregaIndividual)), 0)
        self.assertEqual(gestor.liberar(nova.id, 2, fingerprint(nova), "publicar-gerencial", gerencial=True).dados,
                         publicado)

    def test_worker_reenvio_rejeita_conteudo_divergente_e_decisao_embutida(self):
        original = self.minuta()
        self.revisar(original)
        aprovado = self.c.repo.obter_minuta(original.id, 1)
        with self.assertRaises(ConflitoPersistencia):
            self.worker.salvar_minuta(aprovado)
        for campo, valor in [("texto", "Outro texto"), ("ano_letivo", 2028),
                             ("criada_em", original.criada_em + timedelta(seconds=1))]:
            with self.subTest(campo=campo):
                alterada = MinutaIndividualV1.model_validate(dict(original.model_dump(), **{campo: valor}))
                with self.assertRaises(ConflitoPersistencia):
                    self.worker.salvar_minuta(alterada)
        data = original.model_dump()
        data["fontes"][0]["localizador"] = "Outra referencia"
        with self.assertRaises(ConflitoPersistencia):
            self.worker.salvar_minuta(MinutaIndividualV1.model_validate(data))
        nova = MinutaIndividualV1.model_validate(self.editar(original).dados["artefato"])
        with self.assertRaises(ConflitoPersistencia):
            self.worker.salvar_minuta(MinutaIndividualV1.model_validate(dict(original.model_dump(), versao=2)))
        self.assertIsNone(self.c.repo.obter_minuta(nova.id, 2).revisao)

        relatorio = self.c.relatorio()
        self.worker.salvar_relatorio(relatorio)
        gestor = ServicoRevisao(self.c.db, GESTOR)
        gestor.revisar(relatorio.id, 1, "aprovada", "Conferencia", fingerprint(relatorio),
                       "gerencial", gerencial=True)
        with self.assertRaises(ConflitoPersistencia):
            self.worker.salvar_relatorio(self.c.repo.obter_relatorio(relatorio.id, 1))
        for campo, valor in [("texto", "Outro relatorio"),
                             ("criado_em", relatorio.criado_em + timedelta(seconds=1))]:
            with self.subTest(campo=campo):
                alterado = RelatorioGerencialV1.model_validate(dict(relatorio.model_dump(), **{campo: valor}))
                with self.assertRaises(ConflitoPersistencia):
                    self.worker.salvar_relatorio(alterado)
        data = relatorio.model_dump()
        data["indicadores"]["versao_dados"] += "-alterada"
        with self.assertRaises(ConflitoPersistencia):
            self.worker.salvar_relatorio(RelatorioGerencialV1.model_validate(data))
        self.assertEqual(self.c.repo.obter_minuta(original.id, 1), aprovado)


if __name__ == "__main__":
    unittest.main()
