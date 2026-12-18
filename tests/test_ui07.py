"""QA-C19 na revisão gerencial, com o recorte congelado da UI06."""

from dataclasses import replace
from datetime import datetime, timedelta
import importlib.util
import unittest

from app.contracts.v1 import IndicadoresV1, RelatorioGerencialV1
from app.contracts.v1.enums import DecisaoRevisao, Perfil, Situacao
from tests.test_compat_workflows import AmbienteWorkflows, SENHA_FICTICIA
from ui import acompanhamento as acp
from ui import dashboard as painel
from ui import revisao_gerencial as regras
from ui.conexao import ClienteAPI
from ui.config import UISettings
from ui.sessao import CHAVE_USUARIO, PERFIS_DEMO, entrar_api, sair

GESTOR = next(usuario for usuario in PERFIS_DEMO if usuario.perfil == Perfil.GESTOR)
REVISOR = next(usuario for usuario in PERFIS_DEMO if usuario.perfil == Perfil.REVISOR_INDIVIDUAL)
CONFIG = UISettings(app_env="local", perfis_demo=True)
APROVAR = DecisaoRevisao.APROVADA


def solicitar(estado, indice=0, gestor_id=GESTOR.id):
    ind = painel.carregar_cenarios()[indice].indicadores
    return painel.solicitar_minuta(estado, gestor_id, painel.filtros_do_recorte(ind), ind)


class FilaGerencialTests(unittest.TestCase):
    def setUp(self):
        self.estado = {}
        self.previa = solicitar(self.estado)
        self.instante = datetime(2026, 12, 13, 9, tzinfo=acp.FUSO_CUIABA)
        self.fila = regras.FilaGerencial(GESTOR.id, agora=self.agora)

    def agora(self):
        self.instante += timedelta(minutes=1)
        return self.instante

    def test_recorte_geral_usa_o_exemplo_qa_rel_01(self):
        exemplo = RelatorioGerencialV1.model_validate_json(
            regras.EXEMPLO_RELATORIO.read_text(encoding="utf-8"),
        )
        item = self.fila.abrir(self.previa)
        self.assertEqual(item.relatorio.id, exemplo.id)
        self.assertEqual(item.relatorio.texto, exemplo.texto)
        self.assertEqual(item.relatorio.indicadores, exemplo.indicadores)
        self.assertEqual(item.relatorio.situacao, "aguardando_revisao")
        self.assertIsNone(item.relatorio.revisao)
        self.assertIn("QA-IND-01", item.fonte_indicadores)

    def test_minuta_filtrada_usa_so_os_valores_da_sua_previa(self):
        filtrada = solicitar(self.estado, 2)
        item = self.fila.abrir(filtrada)
        ind = item.relatorio.indicadores
        self.assertEqual(ind.model_dump(mode="json"), filtrada.indicadores)
        self.assertEqual(ind.protocolos_distintos, 1)
        self.assertIn("SED10 · Respondida", item.relatorio.texto)
        self.assertIn("0% (0 de 1)", item.relatorio.texto)
        self.assertIn("ui06_recortes.json", item.fonte_indicadores)
        solicitar(self.estado, 0)
        self.assertEqual(self.fila.abrir(filtrada), item)
        item.relatorio.indicadores.protocolos_distintos = 99
        self.assertEqual(self.fila.versoes(filtrada.numero)[0].relatorio.indicadores.protocolos_distintos, 1)

    def test_versao_mantem_snapshot_e_registra_edicao(self):
        item = self.fila.abrir(self.previa)
        with self.assertRaisesRegex(regras.RevisaoGerencialErro, "motivo da edição"):
            self.fila.editar(1, 1, "Texto revisado", "  ")
        nova = self.fila.editar(1, 1, "Texto revisado", "Conferir referência")
        self.assertEqual(nova.relatorio.versao, 2)
        self.assertEqual(nova.relatorio.indicadores, item.relatorio.indicadores)
        self.assertEqual(nova.fonte_indicadores, item.fonte_indicadores)
        self.assertEqual(nova.edicao.editor_id, GESTOR.id)
        self.assertEqual(nova.edicao.justificativa, "Conferir referência")
        self.assertGreater(nova.relatorio.criado_em, item.relatorio.criado_em)
        self.assertEqual(self.fila.versoes(1)[0], item)

    def test_recusa_previa_com_metadados_incoerentes_ou_de_outro_gestor(self):
        alterada = replace(self.previa, versao_dados="outro lote")
        with self.assertRaisesRegex(regras.RevisaoGerencialErro, "não correspondem"):
            self.fila.abrir(alterada)
        outra_pessoa = replace(self.previa, solicitante_id="OUTRO-GESTOR")
        with self.assertRaises(PermissionError):
            self.fila.abrir(outra_pessoa)
        self.assertEqual(self.fila.versoes(1), ())

    def test_recusa_previa_antiga_com_horario_incompativel_no_mesmo_dia(self):
        for limite in ("inicio", "fim"):
            with self.subTest(limite=limite):
                ind = IndicadoresV1.model_validate(self.previa.indicadores)
                setattr(ind.recorte, limite, getattr(ind.recorte, limite) + timedelta(hours=12))
                alterada = replace(self.previa, indicadores=ind.model_dump(mode="json"))
                with self.assertRaisesRegex(regras.RevisaoGerencialErro, "período solicitado"):
                    self.fila.abrir(alterada)
                self.assertEqual(self.fila.versoes(alterada.numero), ())

    def test_exige_justificativa_e_preserva_decisao_ja_registrada(self):
        self.fila.abrir(self.previa)
        with self.assertRaisesRegex(regras.RevisaoGerencialErro, "justificativa"):
            self.fila.decidir(1, 1, APROVAR, " ")
        self.assertIsNone(self.fila.versoes(1)[0].relatorio.revisao)
        aprovada = self.fila.decidir(1, 1, APROVAR, "  Conferência concluída  ")
        revisao = aprovada.relatorio.revisao
        self.assertEqual(revisao.versao, 1)
        self.assertEqual(revisao.artefato_id, aprovada.relatorio.id)
        self.assertEqual(revisao.revisor_id, GESTOR.id)
        self.assertEqual(revisao.perfil, "gestor")
        self.assertEqual(revisao.instante, self.instante)
        self.assertEqual(revisao.justificativa, "Conferência concluída")
        with self.assertRaisesRegex(regras.RevisaoGerencialErro, "já foi registrada"):
            self.fila.decidir(1, 1, DecisaoRevisao.REPROVADA, "Conflito")
        self.assertEqual(self.fila.versoes(1)[0], aprovada)

    def test_pendente_reprovada_e_pedido_de_correcao_bloqueiam_publicacao(self):
        self.fila.abrir(self.previa)
        with self.assertRaisesRegex(regras.RevisaoGerencialErro, "exige aprovação"):
            self.fila.publicar(1, 1)
        for numero, (decisao, situacao) in enumerate((
            (DecisaoRevisao.REPROVADA, "reprovada"),
            (DecisaoRevisao.SOLICITAR_CORRECAO, "em_correcao"),
        ), start=1):
            with self.subTest(decisao=decisao):
                previa = self.previa if numero == 1 else solicitar(self.estado)
                self.fila.abrir(previa)
                decidida = self.fila.decidir(numero, 1, decisao, "O texto precisa ser revisto")
                self.assertEqual(decidida.relatorio.situacao, situacao)
                with self.assertRaisesRegex(regras.RevisaoGerencialErro, "exige aprovação"):
                    self.fila.publicar(numero, 1)
                self.assertEqual(self.fila.versoes(numero), (decidida,))

    def test_edicao_apos_aprovacao_exige_decisao_da_nova_versao(self):
        self.fila.abrir(self.previa)
        primeira = self.fila.decidir(1, 1, APROVAR, "Indicadores conferidos")
        nova = self.fila.editar(1, 1, "Minuta revisada", "Aprimorar clareza")
        self.assertEqual(nova.relatorio.situacao, "aguardando_revisao")
        self.assertIsNone(nova.relatorio.revisao)
        with self.assertRaisesRegex(regras.RevisaoGerencialErro, "desatualizada"):
            self.fila.publicar(1, 1)
        with self.assertRaisesRegex(regras.RevisaoGerencialErro, "desatualizada"):
            self.fila.decidir(1, 1, APROVAR, "Decisão atrasada")
        with self.assertRaisesRegex(regras.RevisaoGerencialErro, "exige aprovação"):
            self.fila.publicar(1, 2)
        self.assertEqual(self.fila.versoes(1), (primeira, nova))

    def test_publica_so_a_versao_aprovada_e_repetir_preserva_o_registro(self):
        self.fila.abrir(self.previa)
        self.fila.editar(1, 1, "Texto revisado", "Melhorar clareza")
        aprovada = self.fila.decidir(1, 2, APROVAR, "Conferida a versão 2")
        publicada = self.fila.publicar(1, 2)
        self.assertEqual(publicada.relatorio.situacao, "publicada")
        self.assertEqual(publicada.relatorio.versao, 2)
        self.assertEqual(publicada.relatorio.texto, aprovada.relatorio.texto)
        self.assertEqual(publicada.relatorio.revisao, aprovada.relatorio.revisao)
        self.assertEqual(publicada.relatorio.indicadores, aprovada.relatorio.indicadores)
        self.assertEqual(publicada.publicada_por, GESTOR.id)
        self.assertGreater(publicada.publicada_em, aprovada.relatorio.revisao.instante)
        self.assertEqual(publicada, self.fila.publicar(1, 2))
        nova = self.fila.editar(1, 2, "Novo ajuste", "Revisar texto publicado")
        self.assertIsNone(nova.publicada_em)
        self.assertEqual(self.fila.versoes(1)[1], publicada)

    def test_qa_c19_mantem_a_pendencia_de_b_e_nenhuma_resposta_individual(self):
        acompanhamento = self.estado[acp.CHAVE_SIMULACAO] = acp.SimulacaoLocal()
        antes = acompanhamento.listar("QA-ATOR-B")[0].model_dump(mode="json")
        fila = regras.fila_da_sessao(CONFIG, GESTOR, self.estado)
        fila.abrir(self.previa)
        fila.decidir(1, 1, DecisaoRevisao.SOLICITAR_CORRECAO, "Revisar o texto do recorte")
        fila.editar(1, 1, "Texto fictício revisado", "Incluir a limitação da amostra")
        fila.decidir(1, 2, APROVAR, "Fonte e indicadores conferidos")
        self.assertIsNone(acompanhamento.listar("QA-ATOR-B")[0].resposta_liberada)
        fila.publicar(1, 2)
        depois = self.estado[acp.CHAVE_SIMULACAO].listar("QA-ATOR-B")[0]
        self.assertEqual(depois.protocolo, "LAB-EDU-0002")
        self.assertEqual(depois.solicitacao.situacao, Situacao.AGUARDANDO_COMPLEMENTACAO)
        self.assertEqual(depois.pendencias[0].situacao, "aberta")
        self.assertIsNone(depois.resposta_liberada)
        self.assertEqual(depois.model_dump(mode="json"), antes)

    def test_fila_restrita_a_gestor_demo_e_ao_estado_da_sessao(self):
        with self.assertRaises(PermissionError):
            regras.fila_da_sessao(CONFIG, REVISOR, self.estado)
        with self.assertRaises(regras.SessaoGerencialInvalida):
            regras.fila_da_sessao(CONFIG, replace(GESTOR, origem="api"), self.estado)
        with self.assertRaises(regras.SessaoGerencialInvalida):
            regras.fila_da_sessao(UISettings(perfis_demo=False), GESTOR, self.estado)
        fila = regras.fila_da_sessao(CONFIG, GESTOR, self.estado)
        fila.abrir(self.previa)
        self.assertEqual(regras.fila_da_sessao(CONFIG, GESTOR, {}).versoes(1), ())
        sair(self.estado)
        self.assertEqual(regras.fila_da_sessao(CONFIG, GESTOR, self.estado).versoes(1), ())


def roteiro_revisao():
    from ui.tela_revisao_gerencial import pagina_revisao_gerencial
    pagina_revisao_gerencial()


@unittest.skipUnless(importlib.util.find_spec("streamlit"), "instale requirements-ui.txt")
class TelaRevisaoGerencialTests(unittest.TestCase):
    def iniciar(self, usuario=GESTOR, recortes=(0,)):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_function(roteiro_revisao, default_timeout=30)
        estado = {CHAVE_USUARIO: usuario, "_config": CONFIG}
        for recorte in recortes:
            solicitar(estado, recorte)
        for chave, valor in estado.items():
            app.session_state[chave] = valor
        return app.run()

    @staticmethod
    def botao(app, nome):
        return next(item for item in app.button if item.label == nome)

    @staticmethod
    def campo(app, nome):
        return next(item for item in app.text_area if item.label == nome)

    def carregar(self, app):
        return self.botao(app, "Carregar minuta de teste").click().run()

    def test_bloqueia_outro_perfil_e_modo_operacional(self):
        app = self.iniciar(usuario=REVISOR)
        self.assertIn("perfil gestor", app.error[0].value)
        self.assertEqual(len(app.button), 0)
        app = self.iniciar(usuario=replace(GESTOR, origem="api"))
        self.assertIn("sessão válida de gestor", app.info[0].value)
        self.assertEqual(len(app.button), 0)

    def test_sem_previa_indica_o_dashboard(self):
        app = self.iniciar(recortes=())
        self.assertIn("Solicitar minuta gerencial", app.info[0].value)
        self.assertEqual(len(app.button), 0)

    def test_previa_selecionada_exibe_fontes_os_cinco_pares_e_o_corte(self):
        app = self.iniciar(recortes=(0, 2))
        app.selectbox(key="ui07_previa").set_value(1).run()
        self.carregar(app)
        self.assertFalse(app.exception)
        texto = " ".join(item.value for item in app.caption)
        self.assertIn("Prévia nº 1", texto)
        self.assertIn("QA-IND-01/0.1", texto)
        self.assertIn("13/12/2026 00:00", texto)
        self.assertIn("app/examples/v1/indicadores.json", texto)
        self.assertEqual(len(app.get("vega_lite_chart")), 5)
        self.assertEqual(len(app.dataframe), 5)
        self.assertEqual(list(app.dataframe[0].value["Protocolos"]), [4, 0])
        self.assertTrue(self.botao(app, "Publicar relatório em simulação").disabled)

    def test_edita_recusa_historica_e_publica_a_revisada_na_tela(self):
        app = self.carregar(self.iniciar())
        app.radio[0].set_value(DecisaoRevisao.SOLICITAR_CORRECAO)
        self.campo(app, "Justificativa").set_value("Revisar a referência inicial")
        self.botao(app, "Registrar decisão").click().run()
        self.assertTrue(self.botao(app, "Publicar relatório em simulação").disabled)

        self.campo(app, "Texto da nova versão").set_value("DADO FICTÍCIO — SEM VALIDADE. Texto revisado.")
        self.campo(app, "Motivo da edição").set_value("Esclarecer a origem dos dados")
        self.botao(app, "Salvar como nova versão").click().run()
        seletor = app.selectbox(key="ui07_versao_1_2")
        self.assertEqual(seletor.value, 2)
        seletor.set_value(1).run()
        self.assertTrue(self.botao(app, "Publicar relatório em simulação").disabled)
        self.assertTrue(any("desatualizada" in item.value for item in app.warning))

        app.selectbox(key="ui07_versao_1_2").set_value(2).run()
        app.radio[0].set_value(APROVAR)
        self.campo(app, "Justificativa").set_value("Indicadores da versão 2 conferidos")
        self.botao(app, "Registrar decisão").click().run()
        self.assertFalse(self.botao(app, "Publicar relatório em simulação").disabled)
        self.botao(app, "Publicar relatório em simulação").click().run()
        publicada = app.session_state[regras.CHAVE_FILA].versoes(1)[-1]
        self.assertEqual(publicada.relatorio.situacao, "publicada")
        self.assertEqual(publicada.relatorio.versao, 2)
        self.assertTrue(any("versão 2 publicada em simulação" in item.value for item in app.success))
        self.assertFalse(app.exception)


@unittest.skipUnless(importlib.util.find_spec("streamlit"), "instale requirements-ui.txt")
class TelaRevisaoGerencialAPITests(AmbienteWorkflows, unittest.TestCase):
    def abrir_tela(self):
        from streamlit.testing.v1 import AppTest

        estado = {}
        entrar_api(estado, ClienteAPI(self.base, 5), "G", SENHA_FICTICIA)
        app = AppTest.from_function(roteiro_revisao, default_timeout=30)
        app.session_state["_config"] = UISettings(api_url=self.base)
        for chave, valor in estado.items():
            app.session_state[chave] = valor
        return app.run()

    def test_revisao_persistida_da_versao_do_workflow_preserva_o_fluxo_individual(self):
        protocolo = self.solicitar()
        rota_pedido = f"/solicitacoes/{protocolo}"
        situacao_original = self.api(rota_pedido, ator="A")
        fila = "/revisoes/gerencial"
        self.assertEqual(self.api(fila, ator="G"), (200, {"relatorios": []}))
        self.assertEqual(self.api(fila, ator="A")[0], 403)

        referencia, indicadores = self.aceitar_minuta()
        self.assertEqual(self.andamento(referencia)["estado"], "pendente")
        self.assertEqual(self.api(fila, ator="G"), (200, {"relatorios": []}))
        resultado = self.despachar({**referencia, "fluxo": "minutas-gerenciais"})
        self.assertEqual(self.andamento(referencia)["estado"], "aguardando_revisao")
        identificador = resultado["minuta"]["id"]
        historico = f"{fila}/{identificador}"
        self.assertEqual(self.api(historico, ator="R")[0], 403)
        _, primeira = self.api(historico, ator="G")
        snapshot = primeira["versoes"][0]["artefato"]["indicadores"]
        # A API09 registra o instante de cada consulta. O workflow congela
        # a versão dos dados, o recorte e os indicadores conferidos no pedido.
        self.assertEqual(
            {**snapshot, "gerados_em": indicadores["gerados_em"]}, indicadores,
        )
        sha_original = primeira["versoes"][0]["sha256"]

        app = self.abrir_tela()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="ui07_relatorio").value, identificador)
        self.assertTrue(any("API09" in legenda.value for legenda in app.caption))
        # O protocolo existente se encontra no recorte, por isso há volume com dados.
        self.assertGreater(len(app.get("vega_lite_chart")), 0)
        botao, campo = TelaRevisaoGerencialTests.botao, TelaRevisaoGerencialTests.campo
        publicar = "Publicar relatório"
        self.assertTrue(botao(app, publicar).disabled)
        app.radio[0].set_value(APROVAR)
        campo(app, "Justificativa").set_value("Conferência fictícia do recorte")
        botao(app, "Registrar decisão").click().run()
        self.assertFalse(botao(app, publicar).disabled)

        texto = "DADO FICTÍCIO. Relatório revisado com o mesmo recorte."
        motivo = "Esclarecer que o recorte é de teste."
        campo(app, "Texto da nova versão").set_value(texto)
        campo(app, "Motivo da edição").set_value(motivo)
        botao(app, "Salvar como nova versão").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key=f"ui07_versao_{identificador}_2").value, 2)
        self.assertTrue(botao(app, publicar).disabled)
        self.assertEqual(self.api(historico + "/1/liberacao", {
            "esperado_sha256": sha_original, "chave_idempotencia": "QA-PUBLICACAO-OBSOLETA",
        }, ator="G")[0], 409)
        _, segunda = self.api(historico, ator="G")
        self.assertEqual(segunda["versoes"][1]["justificativa_edicao"], motivo)
        self.assertEqual(segunda["versoes"][1]["artefato"]["indicadores"], snapshot)
        self.assertEqual(segunda["versoes"][0]["artefato"]["situacao"], "aprovada")

        app.radio[0].set_value(APROVAR)
        campo(app, "Justificativa").set_value("Versão 2 conferida por gestor de teste")
        botao(app, "Registrar decisão").click().run()
        botao(app, publicar).click().run()
        _, final = self.api(historico, ator="G")
        self.assertIsNone(final["versoes"][0]["publicada_em"])
        versao = final["versoes"][1]
        self.assertIsNotNone(versao["publicada_em"])
        self.assertEqual(versao["publicada_por"], "G")
        self.assertEqual(versao["artefato"]["texto"], texto)
        self.assertEqual(versao["artefato"]["situacao"], "publicada")
        self.assertEqual(versao["artefato"]["indicadores"], snapshot)
        self.assertTrue(botao(self.abrir_tela(), publicar).disabled)
        self.assertEqual(self.api(rota_pedido, ator="A"), situacao_original)
        self.assertEqual(self.api(rota_pedido + "/resposta", ator="A")[0], 404)


if __name__ == "__main__":
    unittest.main()
