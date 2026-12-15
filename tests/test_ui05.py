"""UI05 (#22): fila de revisao individual (caso ficticio QA-C17)."""

import csv
from datetime import datetime
from hashlib import sha256
import importlib.util
from importlib.resources import files
import json
import os
from pathlib import Path
import unittest
from unittest import mock

from app.contracts.v1 import MinutaIndividualV1, RespostaPublicaV1, RevisaoIndividualV1
from app.contracts.v1.enums import DecisaoRevisao, EstadoFonte, Situacao
from ui import revisao as rv
from ui.config import UISettings
from ui.sessao import PERFIS_DEMO, Usuario

ROOT = Path(__file__).resolve().parents[1]
QA01 = ROOT / "tests" / "qa01"
TEM_STREAMLIT = importlib.util.find_spec("streamlit") is not None
PROTOCOLO = "LAB-EDU-0001"
NOVO_TEXTO = "DADO FICTÍCIO — SEM VALIDADE. Texto editado na revisão: o documento legível foi conferido."
LOCAL = UISettings(app_env="local", perfis_demo=True, api_url="http://127.0.0.1:9", api_timeout=1)


def perfil(ator):
    return next(item for item in PERFIS_DEMO if item.id == ator)


REVISOR = perfil("QA-ATOR-R")

IMPEDIMENTOS_DE_FONTE = (
    ({"estado": EstadoFonte.RESTRITO}, "RESTRITO"),
    ({"estado": EstadoFonte.PENDENTE_VALIDACAO}, "PENDENTE_VALIDACAO"),
    ({"ano_letivo": 2026}, "ciclo 2026, incompatível com o ciclo da minuta (2027)"),
)


def com_fonte_alterada(item, alteracao):
    dados = item.model_dump()
    dados["versoes"][-1]["fontes"][0].update(alteracao)
    return rv.ItemRevisao.model_validate(dados)


def exemplo(nome):
    return json.loads(files("app.examples").joinpath("v1", nome + ".json").read_text(encoding="utf-8"))


def ler_csv(nome):
    with (QA01 / "dados" / nome).open(encoding="utf-8-sig", newline="") as arquivo:
        return list(csv.DictReader(arquivo, delimiter=";"))


def sem_escape(texto):
    return texto.replace("\\", "")


class Relogio:
    """Relogio controlado: comeca no instante da decisao QA-EVT-15 e avanca a pedido."""

    def __init__(self, instante="2026-12-11T11:50:00-04:00"):
        self.instante = datetime.fromisoformat(instante)

    def __call__(self):
        return self.instante


class CasoQA01Tests(unittest.TestCase):
    def setUp(self):
        self.item = rv.casos_revisao()[0]

    def test_minuta_pendente_e_o_exemplo_da_issue_2(self):
        self.assertEqual(self.item.protocolo, PROTOCOLO)
        self.assertEqual(len(self.item.versoes), 1)
        self.assertEqual(self.item.atual, MinutaIndividualV1.model_validate(exemplo("minuta_individual")))
        self.assertEqual(self.item.atual.situacao, "aguardando_revisao")
        self.assertIsNone(self.item.atual.revisao)
        self.assertEqual(self.item.solicitacao.situacao, Situacao.AGUARDANDO_REVISAO)

    def test_trilha_corresponde_aos_eventos_de_a_ate_a_minuta(self):
        corte = datetime.fromisoformat(rv.CORTE_REVISAO)
        esperados = {linha["evento"] for linha in ler_csv("eventos_gabarito.csv")
                     if linha["protocolo_referencia"] == "QA-PROT-A" and datetime.fromisoformat(linha["instante"]) <= corte}
        esperados |= {linha["envio"] for linha in ler_csv("envios_gabarito.csv") if linha["protocolo_referencia"] == "QA-PROT-A"}
        self.assertEqual({evento.referencia for evento in self.item.trilha}, esperados)
        self.assertIn("QA-EVT-09", esperados)
        self.assertNotIn("QA-EVT-15", esperados)  # a decisao ainda nao ocorreu no recorte

    def test_anexos_sao_os_originais_da_qa01(self):
        self.assertEqual([anexo.id for anexo in self.item.anexos], ["QA-ENT-09", "QA-ENT-04"])
        for anexo in self.item.anexos:
            conteudo = (QA01 / "originais" / anexo.nome_original).read_bytes()
            self.assertEqual(anexo.tamanho_bytes, len(conteudo))
            self.assertEqual(anexo.sha256, sha256(conteudo).hexdigest())
        self.assertEqual(self.item.pendencias[0].situacao, "resolvida")

    def test_extracoes_seguem_o_exemplo_e_o_gabarito(self):
        extracoes = {extracao.anexo_id: extracao for extracao in self.item.extracoes}
        self.assertEqual(extracoes["QA-ENT-09"].model_dump(mode="json"), exemplo("extracao"))
        gabarito = next(item for item in json.loads((QA01 / "gabaritos" / "extracoes.json").read_text(encoding="utf-8"))["itens"]
                        if item["entrada"] == "QA-ENT-04")
        campos = {campo.nome: campo for campo in extracoes["QA-ENT-04"].campos}
        self.assertEqual(campos["ano_letivo"].valor, gabarito["ciclo"])
        self.assertEqual(campos["estudante"].valor, gabarito["estudante"])
        self.assertEqual(campos["endereco_simulado"].valor, gabarito["endereco_simulado"])
        for campo in campos.values():
            self.assertEqual((campo.origem.anexo_id, campo.origem.pagina), ("QA-ENT-04", 1))
            self.assertIn(gabarito["localizador"], campo.origem.localizador)


class AcessoTests(unittest.TestCase):
    def test_simulacao_somente_para_revisor_ficticio_em_ambiente_local(self):
        estado = {}
        self.assertIsInstance(rv.criar_fila(LOCAL, REVISOR, estado), rv.SimulacaoRevisao)
        self.assertIs(rv.criar_fila(LOCAL, REVISOR, estado), estado[rv.CHAVE_SIMULACAO])
        sem_demo = UISettings(app_env="local", perfis_demo=False)
        self.assertIsInstance(rv.criar_fila(sem_demo, REVISOR, {}), rv.FilaPendente)
        real = Usuario("R-REAL", "Revisor", REVISOR.perfil, "api")
        self.assertIsInstance(rv.criar_fila(LOCAL, real, {}), rv.FilaPendente)

    def test_outros_perfis_nao_recebem_a_fila(self):
        for ator in ("QA-ATOR-A", "QA-ATOR-B", "QA-ATOR-G"):
            with self.subTest(ator=ator):
                estado = {}
                with self.assertRaises(rv.AcessoNegado):
                    rv.criar_fila(LOCAL, perfil(ator), estado)
                self.assertNotIn(rv.CHAVE_SIMULACAO, estado)

    def test_cada_operacao_confere_o_perfil(self):
        simulacao = rv.SimulacaoRevisao(agora=Relogio())
        for ator in ("QA-ATOR-A", "QA-ATOR-G"):
            usuario = perfil(ator)
            with self.subTest(ator=ator):
                for operacao in (lambda: simulacao.listar(usuario),
                                 lambda: simulacao.abrir_anexo(PROTOCOLO, "QA-ENT-04", usuario),
                                 lambda: simulacao.editar(PROTOCOLO, 1, NOVO_TEXTO, usuario),
                                 lambda: simulacao.decidir(PROTOCOLO, 1, DecisaoRevisao.APROVADA, "x", usuario)):
                    with self.assertRaises(rv.AcessoNegado):
                        operacao()
        self.assertEqual(len(simulacao.listar(REVISOR)[0].versoes), 1)
        self.assertIsNone(simulacao.listar(REVISOR)[0].atual.revisao)

    def test_fluxo_real_pendente_informa_as_issues(self):
        for operacao in (lambda fila: fila.listar(REVISOR),
                         lambda fila: fila.decidir(PROTOCOLO, 1, DecisaoRevisao.APROVADA, "x", REVISOR)):
            with self.assertRaisesRegex(rv.FilaIndisponivel, "#13 e #18"):
                operacao(rv.FilaPendente())

    def test_abrir_anexo_entrega_o_arquivo_conferido(self):
        simulacao = rv.SimulacaoRevisao()
        conteudo = simulacao.abrir_anexo(PROTOCOLO, "QA-ENT-04", REVISOR)
        self.assertEqual(conteudo, (QA01 / "originais" / "QA-ENT-04_pdf_digitalizado_legivel.pdf").read_bytes())
        with self.assertRaises(ValueError):
            simulacao.abrir_anexo(PROTOCOLO, "QA-ENT-99", REVISOR)
        anexo = rv.casos_revisao()[0].anexos[1].model_copy(update={"sha256": "0" * 64})
        self.assertIsNone(rv.conteudo_original(anexo))


class EdicaoEDecisaoTests(unittest.TestCase):
    def setUp(self):
        self.relogio = Relogio()
        self.fila = rv.SimulacaoRevisao(agora=self.relogio)

    def item(self):
        return self.fila.listar(REVISOR)[0]

    def aprovar(self, versao=1, justificativa=None):
        return self.fila.decidir(PROTOCOLO, versao, DecisaoRevisao.APROVADA,
                                 justificativa or exemplo("revisao_individual")["justificativa"], REVISOR)

    def test_edicao_gera_versao_pendente_e_mantem_a_anterior(self):
        antes = self.item()
        depois = self.fila.editar(PROTOCOLO, 1, NOVO_TEXTO, REVISOR)
        self.assertEqual([minuta.versao for minuta in depois.versoes], [1, 2])
        self.assertEqual(depois.versoes[0], antes.versoes[0])
        self.assertEqual(depois.atual.texto, NOVO_TEXTO)
        self.assertEqual((depois.atual.id, depois.atual.situacao, depois.atual.revisao),
                         ("QA-MIN-A-1", "aguardando_revisao", None))
        self.assertEqual(depois.atual.fontes, antes.atual.fontes)
        self.assertEqual(depois.rotulo_versao(depois.versoes[0]), rv.SUBSTITUIDA)
        self.assertEqual((depois.trilha[-1].autor_id, depois.trilha[-1].instante), ("QA-ATOR-R", self.relogio.instante))

    def test_edicao_vazia_ou_sem_alteracao_nao_cria_versao(self):
        for texto in ("   ", self.item().atual.texto):
            with self.subTest(texto=texto[:10]), self.assertRaises(ValueError):
                self.fila.editar(PROTOCOLO, 1, texto, REVISOR)
        self.assertEqual(len(self.item().versoes), 1)

    def test_aprovacao_registra_versao_data_revisor_e_justificativa(self):
        item = self.aprovar()
        self.assertEqual(item.atual.situacao, "aprovada")
        self.assertEqual(item.atual.revisao, RevisaoIndividualV1.model_validate(exemplo("revisao_individual")))
        self.assertEqual(item.solicitacao.situacao, Situacao.APROVADA)
        self.assertIn("aprovada", item.trilha[-1].descricao)

    def test_impedimento_na_projecao_bloqueia_aprovacao_antes_de_gravar(self):
        for alteracao, motivo in IMPEDIMENTOS_DE_FONTE:
            with self.subTest(alteracao=alteracao):
                antes = com_fonte_alterada(self.item(), alteracao)
                with mock.patch.object(rv, "casos_revisao", return_value=[antes]):
                    fila = rv.SimulacaoRevisao(agora=self.relogio)
                with self.assertRaises(ValueError) as erro:
                    fila.decidir(PROTOCOLO, 1, DecisaoRevisao.APROVADA, "Conferida.", REVISOR)
                self.assertIn(motivo, str(erro.exception))
                self.assertEqual(fila.listar(REVISOR), [antes])
                self.assertIsNone(fila.listar(REVISOR)[0].atual.revisao)

    def test_reprovacao_e_pedido_de_correcao(self):
        for decisao, situacao in [(DecisaoRevisao.REPROVADA, "reprovada"),
                                  (DecisaoRevisao.SOLICITAR_CORRECAO, "em_correcao")]:
            with self.subTest(decisao=decisao):
                fila = rv.SimulacaoRevisao(agora=Relogio())
                item = fila.decidir(PROTOCOLO, 1, decisao, "Fonte não cobre o caso.", REVISOR)
                self.assertEqual(item.atual.situacao, situacao)
                self.assertEqual((item.atual.revisao.decisao, item.atual.revisao.versao), (decisao, 1))
                self.assertIsNone(rv.projecao_publica(item).texto)
                # A correcao segue por edicao, que gera nova versao pendente.
                corrigido = fila.editar(PROTOCOLO, 1, NOVO_TEXTO, REVISOR)
                self.assertEqual((corrigido.atual.versao, corrigido.atual.situacao), (2, "aguardando_revisao"))
                self.assertEqual(corrigido.versoes[0].revisao, item.atual.revisao)

    def test_decisao_exige_justificativa_e_decisao_da_fila(self):
        with self.assertRaisesRegex(ValueError, "justificativa"):
            self.fila.decidir(PROTOCOLO, 1, DecisaoRevisao.APROVADA, "  ", REVISOR)
        with self.assertRaises(ValueError):
            self.fila.decidir(PROTOCOLO, 1, DecisaoRevisao.SOLICITAR_COMPLEMENTACAO, "x", REVISOR)
        with self.assertRaises(ValueError):
            self.fila.decidir(PROTOCOLO, 7, DecisaoRevisao.APROVADA, "x", REVISOR)
        self.assertIsNone(self.item().atual.revisao)

    def test_decisao_sobre_versao_desatualizada_e_recusada(self):
        self.fila.editar(PROTOCOLO, 1, NOVO_TEXTO, REVISOR)
        antes = self.item()
        with self.assertRaises(rv.ConflitoVersao) as conflito:
            self.aprovar(versao=1)
        self.assertIn("versão examinada (1) está desatualizada", str(conflito.exception))
        self.assertIn("versão 2", str(conflito.exception))
        self.assertEqual(self.item(), antes)
        self.assertIsNone(rv.projecao_publica(self.item()).texto)

    def test_decisao_ja_registrada_e_preservada(self):
        aprovado = self.aprovar()
        for decisao in (DecisaoRevisao.REPROVADA, DecisaoRevisao.APROVADA):
            with self.subTest(decisao=decisao), self.assertRaises(rv.ConflitoVersao) as conflito:
                self.fila.decidir(PROTOCOLO, 1, decisao, "Segunda decisão concorrente.", REVISOR)
            self.assertIn("preservada", str(conflito.exception))
            self.assertEqual(conflito.exception.decisao_preservada, aprovado.atual.revisao)
        self.assertEqual(self.item(), aprovado)

    def test_edicao_a_partir_de_versao_antiga_e_recusada(self):
        self.fila.editar(PROTOCOLO, 1, NOVO_TEXTO, REVISOR)
        with self.assertRaisesRegex(rv.ConflitoVersao, "partiu da versão 1"):
            self.fila.editar(PROTOCOLO, 1, NOVO_TEXTO + " Outra edição.", REVISOR)
        self.assertEqual(len(self.item().versoes), 2)

    def test_conflito_apos_aprovacao_e_nova_versao_cita_a_decisao(self):
        self.aprovar()
        self.fila.editar(PROTOCOLO, 1, NOVO_TEXTO, REVISOR)
        self.fila.decidir(PROTOCOLO, 2, DecisaoRevisao.SOLICITAR_CORRECAO, "Rever o texto.", REVISOR)
        with self.assertRaisesRegex(rv.ConflitoVersao, "versão 2 já foi correção solicitada"):
            self.aprovar(versao=1)


class ProjecaoPublicaTests(unittest.TestCase):
    def setUp(self):
        self.fila = rv.SimulacaoRevisao(agora=Relogio())
        self.texto_v1 = self.fila.listar(REVISOR)[0].atual.texto

    def test_pendente_mostra_so_o_andamento(self):
        publica = rv.projecao_publica(self.fila.listar(REVISOR)[0])
        self.assertEqual((publica.situacao, publica.texto, publica.fontes), (Situacao.AGUARDANDO_REVISAO, None, []))
        with self.assertRaises(ValueError):  # o contrato recusa projetar minuta pendente
            RespostaPublicaV1.de_minuta(self.fila.listar(REVISOR)[0].atual)

    def test_aprovada_entrega_exatamente_o_exemplo_da_resposta_publica(self):
        item = self.fila.decidir(PROTOCOLO, 1, DecisaoRevisao.APROVADA, "Conferida.", REVISOR)
        self.assertEqual(rv.projecao_publica(item).model_dump(mode="json"), exemplo("resposta_publica"))

    def test_nova_versao_nao_substitui_a_aprovada_ate_ser_aprovada(self):
        self.fila.decidir(PROTOCOLO, 1, DecisaoRevisao.APROVADA, "Conferida.", REVISOR)
        item = self.fila.editar(PROTOCOLO, 1, NOVO_TEXTO, REVISOR)
        self.assertEqual(rv.projecao_publica(item).texto, self.texto_v1)
        item = self.fila.decidir(PROTOCOLO, 2, DecisaoRevisao.REPROVADA, "Edição imprecisa.", REVISOR)
        self.assertEqual(rv.projecao_publica(item).texto, self.texto_v1)
        self.assertNotIn(NOVO_TEXTO, json.dumps(rv.projecao_publica(item).model_dump(mode="json"), ensure_ascii=False))
        item = self.fila.editar(PROTOCOLO, 2, NOVO_TEXTO + " Revisto.", REVISOR)
        item = self.fila.decidir(PROTOCOLO, 3, DecisaoRevisao.APROVADA, "Versão revista.", REVISOR)
        self.assertEqual(rv.projecao_publica(item).texto, NOVO_TEXTO + " Revisto.")
        self.assertEqual(item.aprovada_vigente.versao, 3)

    def test_projecao_publica_nao_expoe_dados_internos(self):
        item = self.fila.decidir(PROTOCOLO, 1, DecisaoRevisao.APROVADA, "Conferida.", REVISOR)
        publica = json.dumps(rv.projecao_publica(item).model_dump(mode="json"), ensure_ascii=False)
        for interno in ("QA-ATOR-R", "Conferida.", "QA-ENT-04", "EST-TESTE-001", "RUA TESTE ALFA"):
            self.assertNotIn(interno, publica)


def roteiro_fila():
    from ui.tela_revisao import pagina_fila_revisao

    pagina_fila_revisao()


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class TelaFilaTests(unittest.TestCase):
    def abrir(self, ator="QA-ATOR-R", protocolo=True):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_function(roteiro_fila, default_timeout=30)
        app.session_state["usuario"] = perfil(ator)
        app.session_state["_config"] = LOCAL
        app = app.run()
        if protocolo and ator == "QA-ATOR-R":
            app.selectbox(key="rev_protocolo").set_value(PROTOCOLO)
            app = app.run()
        self.assertFalse(app.exception)
        return app

    @staticmethod
    def textos(grupo):
        return sem_escape(" ".join(str(item.value) for item in grupo))

    @staticmethod
    def botao(app, rotulo):
        return next(item for item in app.button if item.label == rotulo)

    def editar(self, app, texto=NOVO_TEXTO):
        app.text_area(key=f"rev_{PROTOCOLO}_texto_v{app.selectbox(key=f'rev_{PROTOCOLO}_versao').value}").set_value(texto)
        return self.botao(app.run(), "Salvar como nova versão").click().run()

    def decidir(self, app, decisao, justificativa="Conferência fictícia QA-C17."):
        app.radio(key=f"rev_{PROTOCOLO}_decisao").set_value(decisao)
        app.text_area(key=f"rev_{PROTOCOLO}_justificativa").set_value(justificativa)
        return self.botao(app, "Registrar decisão").click().run()

    def test_mostra_anexo_campos_origem_fontes_pendencias_texto_e_versao(self):
        app = self.abrir()
        self.assertIn("Simulação local", self.textos(app.warning))
        markdown = self.textos(app.markdown)
        for trecho in ("QA-ENT-09", "QA-ENT-04", "QA-EXP-04", "Fonte sintética QA01", "trecho 1", "versão 1",
                       "QA-PEND-A", "Resolvida", "Aguardando revisão"):
            self.assertIn(trecho, markdown)
        self.assertEqual(len(app.get("download_button")), 2)
        campos = app.dataframe[1].value
        self.assertEqual(list(campos["Campo"]), ["ano_letivo", "estudante", "endereco_simulado"])
        self.assertIn("página 1", campos["De onde veio"][0])
        self.assertIn("Ilegível", list(app.dataframe[0].value["Estado"]))
        self.assertIn(rv.casos_revisao()[0].atual.texto, self.textos(app.text))
        self.assertIn("Nenhuma versão aprovada", self.textos(app.info))

    def test_outros_perfis_nao_veem_a_fila(self):
        for ator in ("QA-ATOR-A", "QA-ATOR-G"):
            with self.subTest(ator=ator):
                app = self.abrir(ator)
                self.assertIn("não está disponível", self.textos(app.error))
                self.assertEqual(len(app.selectbox), 0)
                self.assertNotIn(rv.CHAVE_SIMULACAO, app.session_state)

    def test_edicao_gera_versao_pendente(self):
        app = self.editar(self.abrir())
        self.assertFalse(app.exception)
        self.assertIn("Versão 2 criada a partir da versão 1", self.textos(app.success))
        self.assertEqual(app.selectbox(key=f"rev_{PROTOCOLO}_versao").value, 2)
        self.assertIn(NOVO_TEXTO, self.textos(app.text))
        self.assertIn("Nenhuma versão aprovada", self.textos(app.info))

    def test_aprovacao_libera_a_previa_da_versao_aprovada(self):
        app = self.decidir(self.abrir(), DecisaoRevisao.APROVADA)
        self.assertFalse(app.exception)
        sucesso = self.textos(app.success)
        self.assertIn("Decisão registrada: Aprovada da versão 1, por QA-ATOR-R", sucesso)
        self.assertIn("Versão 1 aprovada", sucesso)
        self.assertIn("Conferência fictícia QA-C17", self.textos(app.info))

    def test_exibe_impedimento_da_fonte_e_preserva_a_minuta_pendente(self):
        for alteracao, motivo in IMPEDIMENTOS_DE_FONTE:
            with self.subTest(alteracao=alteracao):
                antes = com_fonte_alterada(rv.casos_revisao()[0], alteracao)
                with mock.patch.object(rv, "casos_revisao", return_value=[antes]):
                    app = self.abrir()
                self.decidir(app, DecisaoRevisao.APROVADA)
                self.assertFalse(app.exception)
                self.assertIn("Aprovação bloqueada", self.textos(app.error))
                self.assertIn(motivo, self.textos(app.error))
                self.assertIn("Nenhuma versão aprovada", self.textos(app.info))
                self.assertEqual(app.session_state[rv.CHAVE_SIMULACAO].listar(REVISOR), [antes])

    def test_previa_invalida_de_uma_aprovacao_antiga_nao_quebra_a_tela(self):
        fila = rv.SimulacaoRevisao(agora=Relogio())
        aprovado = fila.decidir(PROTOCOLO, 1, DecisaoRevisao.APROVADA, "Conferida.", REVISOR)
        com_fonte_restrita = com_fonte_alterada(aprovado, {"estado": EstadoFonte.RESTRITO})
        with mock.patch.object(rv, "casos_revisao", return_value=[com_fonte_restrita]):
            app = self.abrir()
        self.assertFalse(app.exception)
        self.assertIn("Prévia pública indisponível", self.textos(app.error))
        self.assertIn("RESTRITO", self.textos(app.error))
        self.assertFalse(app.success)
        self.assertEqual(app.session_state[rv.CHAVE_SIMULACAO].listar(REVISOR), [com_fonte_restrita])

    def test_decisao_sem_justificativa_ou_sem_escolha_e_recusada(self):
        app = self.decidir(self.abrir(), DecisaoRevisao.REPROVADA, justificativa="")
        self.assertIn("justificativa", self.textos(app.error))
        app = self.botao(app, "Registrar decisão").click().run()
        self.assertIsNone(app.session_state[rv.CHAVE_SIMULACAO].listar(REVISOR)[0].atual.revisao)

    def test_versao_desatualizada_explica_o_conflito(self):
        app = self.editar(self.abrir())
        app.selectbox(key=f"rev_{PROTOCOLO}_versao").set_value(1)
        app = app.run()
        self.assertIn("Há uma versão mais recente (2)", self.textos(app.warning))
        app = self.decidir(app, DecisaoRevisao.APROVADA)
        self.assertFalse(app.exception)
        self.assertIn("Conflito de versão", self.textos(app.error))
        self.assertIn("versão examinada (1) está desatualizada", self.textos(app.error))
        item = app.session_state[rv.CHAVE_SIMULACAO].listar(REVISOR)[0]
        self.assertEqual([minuta.situacao for minuta in item.versoes], ["aguardando_revisao", "aguardando_revisao"])

    def test_segunda_decisao_preserva_a_primeira(self):
        app = self.decidir(self.abrir(), DecisaoRevisao.APROVADA)
        app = self.decidir(app, DecisaoRevisao.REPROVADA, "Decisão concorrente.")
        self.assertIn("Essa decisão foi preservada", self.textos(app.error))
        self.assertIn("Decisão preservada: Aprovada da versão 1", self.textos(app.caption))
        item = app.session_state[rv.CHAVE_SIMULACAO].listar(REVISOR)[0]
        self.assertEqual(item.atual.revisao.decisao, DecisaoRevisao.APROVADA)


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class NavegacaoTests(unittest.TestCase):
    def test_area_do_revisor_leva_a_fila(self):
        from streamlit.testing.v1 import AppTest

        ambiente = {"EDUORIENTA_APP_ENV": "local", "EDUORIENTA_UI_PERFIS_DEMO": "true",
                    "EDUORIENTA_API_URL": "http://127.0.0.1:9", "EDUORIENTA_API_TIMEOUT": "1"}
        with mock.patch.dict(os.environ, ambiente):
            app = AppTest.from_file(str(ROOT / "ui" / "streamlit_app.py"), default_timeout=20).run()
            app.radio[0].set_value("QA-ATOR-R")
            next(item for item in app.button if item.label == "Entrar com perfil fictício").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Área do revisor")
        self.assertEqual([item.label for item in app.get("page_link")], ["Ir para Fila de revisão individual"])


if __name__ == "__main__":
    unittest.main()
