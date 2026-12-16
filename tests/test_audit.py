"""Etapas SQL reais, checkpoints, falhas sanitizadas e leitura por perfil."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from pydantic import ValidationError
from sqlalchemy import select

from app.contracts.v1.enums import Perfil
from app.operational.audit import EtapaEntrada, FalhaEtapa, ServicoAuditoria, TIPO_EVENTO
from app.operational.router_audit import build_audit_router
from app.persistence.database import Database
from app.persistence.models import ContadorProtocolo, Evento, Usuario
from app.persistence.repository import ConflitoPersistencia, PermissaoPersistencia, RegistroNaoEncontrado
from tests import test_repository as support


@dataclass(frozen=True)
class Actor:
    id: str
    perfis: frozenset[Perfil]


REVISOR = Actor("R", frozenset({Perfil.REVISOR_INDIVIDUAL}))
GESTOR = Actor("G", frozenset({Perfil.GESTOR}))
CIDADAO = Actor("A", frozenset({Perfil.CIDADAO}))


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.c = support.RepositorioTests()
        self.c.setUp()
        self.addCleanup(self.c.tearDown)
        self.pedido = self.c.pedido()
        self.srv = ServicoAuditoria(self.c.db)

    def entrada(self, **changes):
        data = dict(execucao_id="RUN-1", etapa="extrair", ferramenta="extracao",
                    entrada_sha256="a" * 64, protocolo=self.pedido.protocolo,
                    fontes_ids=["F02"], modelo="modelo-teste", versao_prompt="extracao-v1")
        data.update(changes)
        return EtapaEntrada.model_validate(data)

    def incrementar(self, session):
        session.get(ContadorProtocolo, "solicitacao").valor += 1

    def contador(self):
        with self.c.db.session() as session:
            return session.get(ContadorProtocolo, "solicitacao").valor

    def eventos(self):
        return self.srv.listar(REVISOR, protocolo=self.pedido.protocolo)

    def test_efeito_e_checkpoint_persistem_juntos_sem_reaplicar(self):
        primeira = self.srv.executar_etapa(self.entrada(), self.incrementar)
        segunda = self.srv.executar_etapa(self.entrada(), lambda _: self.fail("Etapa concluida foi executada"))
        self.assertFalse(primeira.repetida)
        self.assertTrue(segunda.repetida)
        self.assertEqual(primeira.evento_id, segunda.evento_id)
        self.assertEqual(self.contador(), 2)
        eventos = self.eventos()
        self.assertEqual(len(eventos), 1)
        self.assertEqual(eventos[0]["detalhes"]["resultado"], "concluida")
        self.assertIsNone(eventos[0]["detalhes"]["erro_codigo"])
        self.assertGreaterEqual(eventos[0]["detalhes"]["duracao_ms"], 0)

    def test_payload_ou_escopo_divergente_na_mesma_chave_conflita(self):
        entrada = self.entrada()
        self.srv.executar_etapa(entrada, self.incrementar)
        for changes in [dict(entrada_sha256="b" * 64), dict(ferramenta="ocr"), dict(fontes_ids=["F03"]),
                        dict(versao_prompt="extracao-v2")]:
            with self.subTest(changes=changes):
                with self.assertRaises(ConflitoPersistencia):
                    self.srv.executar_etapa(self.entrada(**changes), self.incrementar)
        outro = self.c.pedido("outro")
        with self.assertRaises(ConflitoPersistencia):
            self.srv.executar_etapa(self.entrada(protocolo=outro.protocolo), self.incrementar)
        self.assertEqual(self.contador(), 3)  # efeito unico e criacao do segundo protocolo

    def test_callback_falho_reverte_efeito_e_registra_codigo_sem_excecao(self):
        segredo = "Bearer CREDENCIAL-FICTICIA-com-documento-pessoal"
        def falhar(session):
            self.incrementar(session)
            session.flush()
            raise RuntimeError(segredo)
        with self.assertRaises(FalhaEtapa) as erro:
            self.srv.executar_etapa(self.entrada(), falhar)
        self.assertNotIn(segredo, str(erro.exception))
        self.assertEqual(self.contador(), 1)
        eventos = self.eventos()
        self.assertEqual(eventos[0]["detalhes"]["resultado"], "falha")
        self.assertEqual(eventos[0]["detalhes"]["erro_codigo"], "FALHA_ETAPA")
        self.assertNotIn(segredo, json.dumps(eventos))
        resultado = self.srv.executar_etapa(self.entrada(), self.incrementar)
        self.assertFalse(resultado.repetida)
        self.assertEqual(self.contador(), 2)
        self.assertEqual([e["detalhes"]["resultado"] for e in self.eventos()], ["falha", "concluida"])

    def test_falha_na_gravacao_do_checkpoint_reverte_efeito(self):
        with patch.object(self.srv, "_registrar", side_effect=RuntimeError("Falha no evento")):
            with self.assertRaises(RuntimeError):
                self.srv.executar_etapa(self.entrada(), self.incrementar)
        self.assertEqual(self.contador(), 1)
        self.assertEqual(self.eventos(), [])
        self.assertFalse(self.srv.executar_etapa(self.entrada(), self.incrementar).repetida)

    def test_callback_nao_pode_commitar_ou_marcar_etapa_apos_rollback(self):
        for metodo in ["commit", "rollback"]:
            with self.subTest(metodo=metodo):
                def encerrar(session):
                    self.incrementar(session)
                    getattr(session, metodo)()
                with self.assertRaises(FalhaEtapa):
                    self.srv.executar_etapa(self.entrada(execucao_id="RUN-" + metodo), encerrar)
        self.assertEqual(self.contador(), 1)
        self.assertEqual([e["detalhes"]["resultado"] for e in self.eventos()], ["falha", "falha"])

    def test_retomada_apos_reinicio_pula_etapa1_e_repete_somente_etapa2_falha(self):
        self.srv.executar_etapa(self.entrada(), self.incrementar)
        etapa2 = self.entrada(etapa="conferir", ferramenta="analise_documental")
        def falhar(session):
            self.incrementar(session)
            raise RuntimeError("interrupcao")
        with self.assertRaises(FalhaEtapa):
            self.srv.executar_etapa(etapa2, falhar)
        self.c.reiniciar()
        self.srv = ServicoAuditoria(self.c.db)
        self.assertTrue(self.srv.executar_etapa(self.entrada(), self.incrementar).repetida)
        self.assertFalse(self.srv.executar_etapa(etapa2, self.incrementar).repetida)
        self.assertEqual(self.contador(), 3)
        self.assertEqual(len(self.eventos()), 3)

    def test_metadados_recusam_campos_privados_e_credenciais(self):
        data = self.entrada().model_dump()
        for campo in ["texto", "prompt", "payload", "anexo", "headers", "token", "senha", "erro", "resultado"]:
            with self.subTest(campo=campo):
                with self.assertRaises(ValidationError):
                    self.srv.executar_etapa(dict(data, **{campo: "SEGREDO"}), self.incrementar)
        for campo in ["modelo", "etapa", "execucao_id", "versao_prompt"]:
            with self.subTest(campo=campo):
                with self.assertRaises(ValidationError):
                    self.srv.executar_etapa(dict(data, **{campo: "sk-credencial-ficticia"}), self.incrementar)
        with self.assertRaises(ValidationError):
            self.srv.executar_etapa(dict(data, modelo="texto com dados do cidadao"), self.incrementar)
        self.assertEqual(self.contador(), 1)
        self.assertEqual(self.eventos(), [])

    def test_retorno_privado_do_callback_nao_e_logado(self):
        def efeito(session):
            self.incrementar(session)
            return {"texto": "SEGREDO-FICTICIO", "api_key": "CREDENCIAL"}
        result = self.srv.executar_etapa(self.entrada(), efeito)
        self.assertNotIn("SEGREDO", repr(result))
        self.assertNotIn("CREDENCIAL", json.dumps(self.eventos()))

    def test_execucoes_independentes_nao_sao_duplicatas(self):
        self.srv.executar_etapa(self.entrada(), self.incrementar)
        self.srv.executar_etapa(self.entrada(execucao_id="RUN-2"), self.incrementar)
        self.assertEqual(self.contador(), 3)
        self.assertEqual(len(self.eventos()), 2)

    def test_duas_execucoes_concorrentes_da_mesma_etapa_tem_um_efeito(self):
        barreira = Barrier(2)
        def executar(_):
            db = Database(self.c.path)
            try:
                barreira.wait(timeout=10)
                return ServicoAuditoria(db).executar_etapa(self.entrada(), self.incrementar)
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(executar, range(2)))
        self.assertEqual(sum(not r.repetida for r in resultados), 1)
        self.assertEqual(resultados[0].evento_id, resultados[1].evento_id)
        self.assertEqual(self.contador(), 2)
        self.assertEqual(len(self.eventos()), 1)

    def test_leitura_individual_e_gerencial_tem_perfis_independentes(self):
        relatorio = self.c.relatorio()
        self.c.repo.salvar_relatorio(relatorio)
        self.srv.executar_etapa(self.entrada(), self.incrementar)
        entrada = self.entrada(execucao_id="RUN-G", protocolo=None, relatorio_id=relatorio.id,
                               relatorio_versao=1, ferramenta="relatorio", ator_id="G")
        self.srv.executar_etapa(entrada, self.incrementar)
        self.assertEqual(len(self.eventos()), 1)
        gerenciais = self.srv.listar(GESTOR, relatorio_id=relatorio.id, relatorio_versao=1)
        self.assertEqual(len(gerenciais), 1)
        self.assertIsNone(gerenciais[0]["protocolo"])
        self.assertEqual(gerenciais[0]["ator_id"], "G")
        for ator in [GESTOR, CIDADAO, Actor("A", REVISOR.perfis)]:
            with self.assertRaises(PermissaoPersistencia):
                self.srv.listar(ator, protocolo=self.pedido.protocolo)
        with self.assertRaises(PermissaoPersistencia):
            self.srv.listar(REVISOR, relatorio_id=relatorio.id, relatorio_versao=1)

    def test_usuario_inativo_nao_le_auditoria(self):
        self.srv.executar_etapa(self.entrada(), self.incrementar)
        with self.c.db.transaction() as session:
            session.get(Usuario, "R").ativo = False
        with self.assertRaises(PermissaoPersistencia):
            self.eventos()

    def test_protocolo_e_ator_inexistentes_nao_criam_eventos(self):
        with self.assertRaises(RegistroNaoEncontrado):
            self.srv.executar_etapa(self.entrada(protocolo="LAB-EDU-9999"), self.incrementar)
        with self.assertRaises(PermissaoPersistencia):
            self.srv.executar_etapa(self.entrada(ator_id="INEXISTENTE"), self.incrementar)
        self.assertEqual(self.contador(), 1)
        self.assertEqual(self.eventos(), [])

    def test_paginacao_nao_mistura_eventos_do_repositorio(self):
        self.srv.executar_etapa(self.entrada(), self.incrementar)
        self.srv.executar_etapa(self.entrada(etapa="conferir"), self.incrementar)
        pagina1 = self.srv.listar(REVISOR, protocolo=self.pedido.protocolo, limite=1)
        pagina2 = self.srv.listar(REVISOR, protocolo=self.pedido.protocolo, apos_id=pagina1[-1]["id"], limite=1)
        self.assertEqual(len(pagina1), 1)
        self.assertEqual(len(pagina2), 1)
        self.assertNotEqual(pagina1[0]["id"], pagina2[0]["id"])
        self.assertTrue(all(e["tipo"] == TIPO_EVENTO for e in pagina1 + pagina2))

    def test_router_nao_expoe_mutacoes(self):
        router = build_audit_router(lambda: REVISOR, lambda: self.c.db)
        self.assertEqual(len(router.routes), 2)
        self.assertTrue(all(route.methods == {"GET"} for route in router.routes))

    def test_falha_gerencial_antes_de_criar_artefato_preserva_referencia_consultavel(self):
        entrada = self.entrada(execucao_id="RUN-G", protocolo=None, relatorio_id="REL-PENDENTE",
                               relatorio_versao=1, ferramenta="relatorio")
        def falhar(session):
            self.incrementar(session)
            raise RuntimeError("Modelo indisponivel")
        with self.assertRaises(FalhaEtapa):
            self.srv.executar_etapa(entrada, falhar)
        eventos = self.srv.listar(GESTOR, relatorio_id="REL-PENDENTE", relatorio_versao=1)
        self.assertEqual(len(eventos), 1)
        self.assertEqual(eventos[0]["detalhes"]["resultado"], "falha")
        self.assertEqual(self.contador(), 1)

    def test_tokens_github_e_prefixos_sensiveis_sao_recusados_em_todas_referencias(self):
        data = self.entrada().model_dump()
        casos = [dict(modelo="ghp_" + "a" * 36),
                 dict(execucao_id="github_pat_" + "a" * 60),
                 dict(fontes_ids=["password-credencial-ficticia"])]
        for prefixo in ["ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_", "sk-", "Bearer-", "api_key-"]:
            valor = prefixo + "a" * 20
            for campo in ["execucao_id", "etapa", "relatorio_id", "ator_id", "modelo", "versao_prompt"]:
                casos.append({campo: valor})
            casos.append({"fontes_ids": [valor]})
        for changes in casos:
            with self.subTest(changes=changes):
                with self.assertRaises(ValidationError):
                    self.srv.executar_etapa(dict(data, **changes), self.incrementar)
        self.assertEqual(self.contador(), 1)
        self.assertEqual(self.eventos(), [])

    def test_commit_direto_da_conexao_sqlalchemy_nao_escapa_da_transacao(self):
        def encerrar(session):
            self.incrementar(session)
            session.flush()
            session.connection().commit()
            raise RuntimeError("nao deve confirmar efeito")
        with self.assertRaises(FalhaEtapa):
            self.srv.executar_etapa(self.entrada(), encerrar)
        self.assertEqual(self.contador(), 1)
        self.assertEqual(self.eventos()[0]["detalhes"]["resultado"], "falha")

    def test_rollback_direto_da_conexao_sqlalchemy_nao_gera_checkpoint_de_sucesso(self):
        def encerrar(session):
            self.incrementar(session)
            session.flush()
            session.connection().rollback()
        with self.assertRaises(FalhaEtapa):
            self.srv.executar_etapa(self.entrada(), encerrar)
        self.assertEqual(self.contador(), 1)
        self.assertEqual(self.eventos()[0]["detalhes"]["resultado"], "falha")

    def test_sucesso_concorrente_entre_rollback_e_log_falha_preserva_estado_concluido(self):
        rollback_concluido, segunda_concluida = Event(), Event()
        original = self.srv._registrar_falha
        def aguardar(entrada, digest, inicio, **medicao):
            rollback_concluido.set()
            if not segunda_concluida.wait(timeout=10):
                raise RuntimeError("Concorrente nao concluiu")
            return original(entrada, digest, inicio, **medicao)
        def falhar(session):
            self.incrementar(session)
            session.flush()
            raise RuntimeError("Tentativa falhou")
        def segunda():
            db = Database(self.c.path)
            try:
                if not rollback_concluido.wait(timeout=10):
                    raise RuntimeError("Rollback nao ocorreu")
                return ServicoAuditoria(db).executar_etapa(self.entrada(), self.incrementar)
            finally:
                segunda_concluida.set()
                db.close()
        with patch.object(self.srv, "_registrar_falha", side_effect=aguardar):
            with ThreadPoolExecutor(max_workers=2) as pool:
                primeira = pool.submit(self.srv.executar_etapa, self.entrada(), falhar)
                segunda_execucao = pool.submit(segunda)
                resultados = [primeira.result(timeout=15), segunda_execucao.result(timeout=15)]
        self.assertTrue(resultados[0].repetida)
        self.assertFalse(resultados[1].repetida)
        self.assertEqual(resultados[0].evento_id, resultados[1].evento_id)
        self.assertEqual(self.contador(), 2)
        self.assertEqual([e["detalhes"]["resultado"] for e in self.eventos()], ["concluida"])


if __name__ == "__main__":
    unittest.main()
