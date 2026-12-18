"""UI04 (#21): Assistente virtual com os casos ficticios da QA01 (QA-C12 a QA-C15)."""

import importlib.util
import json
import mimetypes
import os
from pathlib import Path
import unittest
from unittest import mock

import httpx
from pydantic import ValidationError

from app.contracts.v1 import RespostaRAGV1
from app.contracts.v1.enums import Categoria, FormatoEntrada, Perfil
from app.contracts.v1.portal_seduc import PublicacaoSeduc, RespostaPortalSeducV1, URL_EDITAIS_SEDUC
from tests import test_api06
from tests import test_ui03 as ui03
from ui import acompanhamento as acp
from ui import assistente as regras
from ui.conexao import ClienteAPI, FalhaConexao
from ui.config import UISettings
from ui.referencias_seduc import pagina_disponivel
from ui.sessao import PERFIS_DEMO, Usuario, entrar_api

ROOT = Path(__file__).resolve().parents[1]
TEM_STREAMLIT = importlib.util.find_spec("streamlit") is not None
FALHAS = ("Não foi possível conectar", "demorou mais de")
PERGUNTA_COR = "Qual é o valor do marcador QA-COR no ano letivo 2027?"
PERGUNTA_COR_DOCUMENTOS = "Nos documentos da matrícula, qual é o valor do marcador QA-COR em 2027?"
USUARIO_API = Usuario("CID-API-1", "Pessoa autenticada", Perfil.CIDADAO, "api")


def sem_escape(texto):
    return texto.replace("\\", "")


def orientar(pergunta, cenario="QA-C13"):
    return regras.SimulacaoAssistente(cenario).orientar(pergunta, regras.classificar(pergunta))


class ReferenciasOficiaisTests(unittest.TestCase):
    def test_link_exige_pagina_com_conteudo_e_recusa_redirecionamento(self):
        url = "https://www3.seduc.mt.gov.br/w/comunicado"
        conteudo = "<main>Para pedir transferência entre escolas estaduais, procure a unidade de ensino desejada.</main>"
        for status, corpo, esperado in ((200, conteudo, True), (200, "<div id='root'></div>", False),
                                        (302, conteudo, False), (503, conteudo, False)):
            with self.subTest(status=status, corpo=corpo):
                resposta = httpx.Response(status, text=corpo, headers={"Content-Type": "text/html"})
                with mock.patch("ui.referencias_seduc.httpx.stream") as stream:
                    stream.return_value.__enter__.return_value = resposta
                    self.assertEqual(pagina_disponivel(url), esperado)
                    stream.assert_called_once_with("GET", url, follow_redirects=False, trust_env=False, timeout=2.0)

    def test_tempo_excedido_e_destino_nao_oficial_nao_geram_link(self):
        with mock.patch("ui.referencias_seduc.httpx.stream", side_effect=httpx.ReadTimeout("teste")) as stream:
            self.assertFalse(pagina_disponivel("https://www3.seduc.mt.gov.br/editais"))
            self.assertFalse(pagina_disponivel("https://www3.seduc.mt.gov.br.example/editais"))
            stream.assert_called_once()


class ClassificacaoTests(unittest.TestCase):
    def test_separa_orientacao_protocolo_ambiguidade_e_escopo(self):
        casos = {
            PERGUNTA_COR: "orientacao",
            "Quais documentos preciso para a matrícula de 2027?": "orientacao",
            "Qual o andamento do protocolo LAB-EDU-0001?": "protocolo",
            "Como está a minha solicitação?": "protocolo",
            "Qual a situação do QA-PROT-A?": "protocolo",
            "Saiu algum edital novo da SEDUC?": "editais",
            "Qual o edital para o meu protocolo LAB-EDU-0001?": "ambigua",
            "No protocolo LAB-EDU-0001, qual é o valor de QA-COR?": "ambigua",
            "Qual o valor de QA-COR em 2026 e em 2027?": "ambigua",
            "Compare QA-COR e QA-SEM-FONTE no ciclo 2027": "ambigua",
            "matrícula?": "ambigua",
            "Qual a previsão do tempo para amanhã em Cuiabá?": "fora_do_escopo",
            "Me recomende um filme para assistir hoje": "fora_do_escopo",
        }
        for pergunta, tipo in casos.items():
            with self.subTest(pergunta=pergunta):
                self.assertEqual(regras.classificar(pergunta).tipo, tipo)

    def test_esclarecimento_e_fora_do_escopo_nao_chamam_integracao(self):
        for pergunta, tipo in [
            ("matrícula?", "esclarecimento"),
            ("Até quando posso pedir uma vaga para 2027 e como tiro meu histórico escolar?", "esclarecimento"),
            ("Me recomende um filme para hoje", "fora_do_escopo"),
        ]:
            with self.subTest(pergunta=pergunta):
                resposta = regras.responder_classificacao(regras.classificar(pergunta))
                self.assertEqual(resposta.tipo, tipo)
                self.assertEqual(resposta.fontes, [])

    def test_identifica_servico_a_partir_de_perguntas_em_linguagem_comum(self):
        casos = {
            "Como faço para matricular minha filha?": Categoria.SED01,
            "Quero uma vaga na escola estadual.": Categoria.SED01,
            "Como faço para mudar de escola?": Categoria.SED02,
            "Que documentos preciso para renovar a matrícula?": Categoria.SED03,
            "Como peço meu histórico escolar?": Categoria.SED04,
            "Onde peço o certificado de conclusão?": Categoria.SED05,
            "Como consigo uma declaração de matrícula?": Categoria.SED06,
            "Onde fica a escola mais próxima?": Categoria.SED07,
            "Como faço a matrícula na EJA?": Categoria.SED08,
            "Como funciona o atendimento educacional especializado?": Categoria.SED09,
            "Até quando posso confirmar a matrícula de 2027?": Categoria.SED10,
            "Até quando posso pedir uma vaga para 2027?": Categoria.SED10,
            "Qual o periodo de matricula para 2027?": Categoria.SED10,
            "QUAIS PAPÉIS PRECISO LEVAR PARA A MATRÍCULA?": Categoria.SED10,
        }
        for pergunta, servico in casos.items():
            with self.subTest(pergunta=pergunta):
                classificacao = regras.classificar(pergunta)
                self.assertEqual((classificacao.tipo, classificacao.categoria), ("orientacao", servico))


class SimulacaoRAGTests(unittest.TestCase):
    def test_resposta_com_fonte_qa_c13(self):
        rag = orientar(PERGUNTA_COR)
        self.assertEqual(rag.resultado, "fundamentada")
        self.assertIn("ALFA", rag.texto)
        self.assertEqual([(fonte.id, fonte.localizador, fonte.ano_letivo) for fonte in rag.fontes],
                         [("QA-FONTE-01", "trecho 1", 2027)])
        self.assertFalse(rag.requer_revisao)

    def test_fontes_simuladas_correspondem_a_qa01(self):
        dados = json.loads((ROOT / "tests" / "qa01" / "dados" / "fontes_simuladas.json").read_text(encoding="utf-8"))
        por_id = {fonte["id"]: fonte for fonte in dados["fontes"]}
        usadas = orientar(PERGUNTA_COR).fontes + orientar(PERGUNTA_COR, "QA-C14").fontes
        for fonte in usadas:
            with self.subTest(fonte=fonte.id):
                self.assertEqual(fonte.ano_letivo, por_id[fonte.id]["ciclo"])
                self.assertEqual(fonte.localizador, por_id[fonte.id]["localizador"])
                self.assertEqual(por_id[fonte.id]["situacao_de_teste"], "autorizada no cenário")

    def test_conflito_qa_c14_sem_conclusao_automatica(self):
        rag = orientar(PERGUNTA_COR, "QA-C14")
        self.assertEqual(rag.resultado, "conflito")
        self.assertEqual([fonte.id for fonte in rag.fontes], ["QA-FONTE-01", "QA-FONTE-02"])
        self.assertTrue(rag.requer_revisao)
        self.assertIn("ALFA", rag.texto)
        self.assertIn("BETA", rag.texto)
        self.assertIn("Não há conclusão automática", rag.texto)

    def test_simulacao_pede_analise_humana_sem_afirmar_encaminhamento(self):
        perguntas = [("Qual é o valor de QA-SEM-FONTE?", "QA-C13"), ("Qual era o valor de QA-COR em 2026?", "QA-C13"),
                     (PERGUNTA_COR, "QA-C14")]
        for pergunta, cenario in perguntas:
            with self.subTest(pergunta=pergunta, cenario=cenario):
                rag = orientar(pergunta, cenario)
                self.assertTrue(rag.requer_revisao)
                self.assertIn("precisa de análise humana", rag.texto)
                self.assertNotIn("encaminhad", rag.texto.lower())

    def test_abstencao_sem_fonte_e_fonte_excluida(self):
        for pergunta in ["Qual é o valor de QA-SEM-FONTE?", "Qual é o valor de QA-EXCLUIDO?",
                         "Quais documentos preciso para a matrícula de 2027?"]:
            with self.subTest(pergunta=pergunta):
                rag = orientar(pergunta)
                self.assertEqual(rag.resultado, "sem_evidencia")
                self.assertEqual(rag.fontes, [])
                self.assertTrue(rag.requer_revisao)
                self.assertNotIn("QA-FONTE-04", rag.model_dump_json())

    def test_ano_historico_nao_fundamenta_o_ciclo_atual(self):
        rag = orientar("Qual era o valor de QA-COR em 2026?")
        self.assertEqual(rag.resultado, "sem_evidencia")
        self.assertNotIn("HIST2026", rag.texto)
        self.assertTrue(rag.requer_revisao)

    def test_contrato_barra_resposta_fundamentada_em_fonte_excluida(self):
        dados = orientar(PERGUNTA_COR).model_dump(mode="json")
        dados["fontes"][0]["estado"] = "EXCLUIDO"
        with self.assertRaises(ValidationError):
            regras.validar_rag(dados)

    def test_ui_barra_conflitos_com_fontes_nao_autorizadas(self):
        for estado in ("RESTRITO", "PENDENTE_VALIDACAO", "HISTORICO", "EXCLUIDO"):
            dados = orientar(PERGUNTA_COR, "QA-C14").model_dump(mode="json")
            dados["texto"] = "CONTEUDO-NAO-PUBLICO-FICTICIO"
            dados["fontes"][0]["estado"] = estado
            # O contrato interno aceita o conflito; o guarda da UI deve recusa-lo.
            interno = regras.RespostaRAGV1.model_validate(dados)
            for resposta in (dados, interno):
                with self.subTest(estado=estado, instancia=isinstance(resposta, regras.RespostaRAGV1)):
                    with self.assertRaisesRegex(ValueError, "fonte nao autorizada") as erro:
                        regras.validar_rag(resposta)
                    self.assertNotIn(dados["texto"], str(erro.exception))

    def test_ui_aceita_fontes_aprovadas_em_orientacao_e_conflito(self):
        for cenario in ("QA-C13", "QA-C14"):
            rag = orientar(PERGUNTA_COR, cenario)
            for resposta in (rag, rag.model_dump(mode="json")):
                with self.subTest(cenario=cenario, instancia=isinstance(resposta, regras.RespostaRAGV1)):
                    self.assertEqual(regras.validar_rag(resposta), rag)


class ProtocoloTests(unittest.TestCase):
    def consultar(self, usuario_id, pergunta):
        classificacao = regras.classificar(pergunta)
        itens = regras.SimulacaoAssistente().consultar_protocolos(usuario_id, classificacao.protocolos)
        return regras.montar_resposta_protocolos(itens, classificacao.protocolos)

    def test_a_e_b_veem_somente_os_proprios_protocolos(self):
        resposta_a = self.consultar("QA-ATOR-A", "Qual o andamento das minhas solicitações?")
        resposta_b = self.consultar("QA-ATOR-B", "Qual o andamento das minhas solicitações?")
        self.assertEqual([item.protocolo for item in resposta_a.protocolos], ["LAB-EDU-0001"])
        self.assertEqual([item.protocolo for item in resposta_b.protocolos], ["LAB-EDU-0002"])
        self.assertIn("QA-ENT-09", resposta_a.protocolos[0].pendencias[0].descricao)
        self.assertEqual(resposta_a.protocolos[0].pendencias[0].situacao, "aberta")
        self.assertIsNone(resposta_a.protocolos[0].resposta_liberada)

    def test_b_recebe_negativa_ao_pedir_o_protocolo_de_a(self):
        for pergunta in ["Qual o andamento do protocolo LAB-EDU-0001?", "Situação do QA-PROT-A"]:
            with self.subTest(pergunta=pergunta):
                resposta = self.consultar("QA-ATOR-B", pergunta)
                self.assertEqual(resposta.protocolos, ())
                self.assertIn("Não encontrei entre as suas solicitações", resposta.texto)
                self.assertNotIn("QA-ENT-09", repr(resposta))

    def test_ultimo_protocolo_detalha_so_o_mais_recente_da_conta(self):
        usuario = "QA-ATOR-A"
        simulacao = acp.SimulacaoLocal()
        antigo, = simulacao.listar(usuario)
        alheio, = simulacao.listar("QA-ATOR-B")
        recente = antigo.model_copy(update={"solicitacao": antigo.solicitacao.model_copy(update={
            "protocolo": "LAB-EDU-0100",
            "criada_em": alheio.solicitacao.criada_em,
        })})
        consulta = mock.Mock()
        consulta.listar.return_value = [antigo, recente, alheio]
        consulta.detalhar.return_value = recente
        assistente = regras.AssistenteAPI(mock.Mock(), consulta)

        pergunta = regras.classificar("Qual o andamento do meu ultimo protocolo?")
        self.assertEqual(pergunta.tipo, "protocolo")
        self.assertTrue(pergunta.ultimo_protocolo)
        itens = assistente.consultar_protocolos(usuario, pergunta.protocolos, ultimo=pergunta.ultimo_protocolo)
        consulta.detalhar.assert_called_once_with("LAB-EDU-0100", usuario)
        resposta = regras.montar_resposta_protocolos(itens, pergunta.protocolos, ultimo=True)
        self.assertEqual([item.protocolo for item in resposta.protocolos], ["LAB-EDU-0100"])
        self.assertIn("mais recente", resposta.texto)

        consulta.listar.return_value = [alheio]
        consulta.detalhar.reset_mock()
        vazia = assistente.consultar_protocolos(usuario, (), ultimo=True)
        self.assertIn("Nova solicitação", regras.montar_resposta_protocolos(vazia, (), ultimo=True).texto)
        consulta.detalhar.assert_not_called()

    def test_outros_perfis_nao_tem_protocolos(self):
        self.assertEqual(regras.SimulacaoAssistente().consultar_protocolos("QA-ATOR-R", ()), [])

    def test_le_a_mesma_simulacao_da_ui03_apos_o_complemento(self):
        compartilhada = acp.SimulacaoLocal()
        assistente = regras.SimulacaoAssistente(consulta=compartilhada)
        compartilhada.complementar("LAB-EDU-0001", "QA-ATOR-A", ui03.anexo_legivel(), "CH-1")
        [item] = assistente.consultar_protocolos("QA-ATOR-A", ("LAB-EDU-0001",))
        self.assertEqual(item.protocolo, "LAB-EDU-0001")
        self.assertEqual([p.situacao for p in item.pendencias], ["complemento_enviado"])
        self.assertEqual(item.situacao, "aguardando_complementacao")  # so a API muda a situacao
        resposta_b = regras.montar_resposta_protocolos(
            assistente.consultar_protocolos("QA-ATOR-B", ("LAB-EDU-0001",)), ("LAB-EDU-0001",),
        )
        self.assertEqual(resposta_b.protocolos, ())
        self.assertNotIn("QA-ENT-0", repr(resposta_b))

    def test_orientacao_geral_nao_consulta_protocolos(self):
        consulta = mock.Mock()
        assistente = regras.SimulacaoAssistente(consulta=consulta)
        rag = assistente.orientar(PERGUNTA_COR, regras.classificar(PERGUNTA_COR))
        self.assertEqual(rag.resultado, "fundamentada")
        consulta.listar.assert_not_called()
        consulta.complementar.assert_not_called()


class IntegracaoTests(unittest.TestCase):
    def test_simulacao_somente_com_perfil_ficticio_em_ambiente_local(self):
        local = UISettings(app_env="local", perfis_demo=True)
        cliente = ClienteAPI("http://127.0.0.1:9", 1)
        self.assertIsInstance(regras.criar_assistente(local, PERFIS_DEMO[0], cliente), regras.SimulacaoAssistente)
        self.assertIsInstance(regras.criar_assistente(local, USUARIO_API, cliente), regras.AssistentePendente)
        homologacao = UISettings(app_env="homologacao", perfis_demo=False)
        self.assertIsInstance(regras.criar_assistente(homologacao, PERFIS_DEMO[0], cliente), regras.AssistentePendente)

    def test_simulacao_reaproveita_a_instancia_da_sessao(self):
        local = UISettings(app_env="local", perfis_demo=True)
        cliente = ClienteAPI("http://127.0.0.1:9", 1)
        estado = {}
        assistente = regras.criar_assistente(local, PERFIS_DEMO[0], cliente, estado=estado)
        self.assertIs(assistente._consulta, estado[acp.CHAVE_SIMULACAO])
        self.assertIs(acp.criar_consulta(local, PERFIS_DEMO[0], estado), estado[acp.CHAVE_SIMULACAO])

    def test_fluxo_sem_sessao_confere_conexao_e_nao_gera_resposta(self):
        cliente = mock.Mock()
        pendente = regras.AssistentePendente(cliente)
        with self.assertRaisesRegex(regras.AssistenteIndisponivel, "sessão válida de cidadão"):
            pendente.orientar(PERGUNTA_COR, regras.classificar(PERGUNTA_COR))
        with self.assertRaisesRegex(regras.AssistenteIndisponivel, "sessão válida de cidadão"):
            pendente.consultar_protocolos("CID-API-1", ())
        self.assertEqual(cliente.estado.call_count, 2)
        cliente.estado.side_effect = FalhaConexao("Não foi possível conectar à API.")
        with self.assertRaises(FalhaConexao):
            pendente.orientar(PERGUNTA_COR, regras.classificar(PERGUNTA_COR))

    def test_historico_separado_por_cidadao(self):
        estado = {}
        regras.historico(estado, "QA-ATOR-A").append(regras.Mensagem("user", "pergunta de A"))
        self.assertEqual(regras.historico(estado, "QA-ATOR-B"), [])
        self.assertEqual(len(regras.historico(estado, "QA-ATOR-A")), 1)


def roteiro_tela():
    from ui.tela_assistente import pagina_assistente

    pagina_assistente()


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class TelaAssistenteTests(unittest.TestCase):
    def abrir(self, usuario="QA-ATOR-A", config=None):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_function(roteiro_tela, default_timeout=20)
        app.session_state["usuario"] = (
            usuario if isinstance(usuario, Usuario) else next(item for item in PERFIS_DEMO if item.id == usuario)
        )
        app.session_state["_config"] = config or UISettings(
            app_env="local", perfis_demo=True, api_url="http://127.0.0.1:9", api_timeout=1,
        )
        return app.run()

    @staticmethod
    def perguntar(app, texto):
        app.chat_input[0].set_value(texto)
        return app.run()

    @staticmethod
    def textos(grupo):
        return sem_escape(" ".join(str(item.value) for item in grupo))

    def test_identifica_assistente_virtual_e_simulacao(self):
        app = self.abrir()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Assistente virtual")
        self.assertIn("assistente virtual automatizado", self.textos(app.markdown))
        self.assertIn("Simulação local", self.textos(app.warning))
        self.assertEqual(len(app.main.get("chat_input")), 1)

    def test_duvidas_sem_evidencia_mostram_so_a_pagina_oficial_do_assunto(self):
        sem_evidencia = RespostaRAGV1(
            resultado="sem_evidencia", texto="Sem evidência no acervo.", ano_letivo=2027, fontes=[], requer_revisao=True,
        )
        servicos = "https://portal.mt.gov.br/app/catalog/educacao-e-pesquisa/"
        comunicado = (
            "https://www3.seduc.mt.gov.br/w/seduc-estende-at%C3%A9-23-de-outubro-o-per%C3%ADodo-de-solicita%C3%A7%C3%A3o-de-vagas-na-rede-estadual"
        )
        comunicado_vagas = (
            "https://www3.seduc.mt.gov.br/w/rede-estadual-tem-vagas-para-2027-seduc-orienta-fam%C3%ADlias-que-perderam-prazo-da-matr%C3%ADcula-web"
        )
        casos = (
            ("Quais os documentos necessários para matricula?", Categoria.SED10, comunicado),
            ("Quais os documentos necessários para matricula em 2027?", Categoria.SED10, comunicado),
            ("Como faço a matrícula do meu filho?", Categoria.SED01, comunicado_vagas),
            ("Como faço a matrícula conforme o edital?", Categoria.SED01, comunicado_vagas),
            ("Como mudar meu filho de escola?", Categoria.SED02, comunicado_vagas),
            ("Como mudo meu filho de escola?", Categoria.SED02, comunicado_vagas),
            ("Como faço a transferencia escolar?", Categoria.SED02, comunicado_vagas),
            ("Qual o periodo de matricula para 2027?", Categoria.SED10, comunicado),
            ("Como renovar a matrícula?", Categoria.SED03, servicos + "solicitar-rematricula-escolar"),
            ("Como faço pra tirar o histórico?", Categoria.SED04,
             "https://www3.seduc.mt.gov.br/documents/8125245/18170130/Carta%2Bde%2BServi%C3%A7os%2Bao%2BUsu%C3%A1rio%2Bda%2BSEDUC/"
             "d88b6df2-dd10-7b3a-ec22-cb48ea315b37#page=48"),
            ("Onde tem escola perto de mim?", Categoria.SED07,
             "https://matricula.seduc.mt.gov.br/matweb/hwmatriculaweb.aspx?3="),
            ("Como me matricular na EJA?", Categoria.SED08,
             servicos + "solicitar-matricula-para-educacao-de-jovens-e-adultos"),
            ("Como peço declaração de frequência?", Categoria.SED06,
             servicos + "solicitar-atestado-de-frequencia-escolar-de-escola-estadual"),
            ("Como pedir certificado de conclusão?", Categoria.SED05, None),
            ("Como matricular meu filho se perdi o prazo?", Categoria.SED01, comunicado_vagas),
        )
        for pergunta, categoria, url in casos:
            with self.subTest(pergunta=pergunta):
                falso = mock.Mock()
                falso.orientar.return_value = sem_evidencia
                with (mock.patch.object(regras, "criar_assistente", return_value=falso),
                      mock.patch("ui.tela_assistente._link_disponivel", return_value=True)):
                    app = self.perguntar(self.abrir(USUARIO_API), pergunta)
                self.assertFalse(app.exception)
                falso.orientar.assert_called_once_with(pergunta, regras.classificar(pergunta))
                self.assertEqual(falso.orientar.call_args.args[1].categoria, categoria)
                falso.consultar_editais.assert_not_called()
                self.assertEqual([item.proto.url for item in app.get("link_button")], [url] if url else [])
                if url:
                    self.assertIn("Referência oficial da SEDUC-MT fora do acervo autorizado", self.textos(app.info))

    def test_referencia_indisponivel_mostra_aviso_sem_link(self):
        falso = mock.Mock()
        falso.orientar.return_value = RespostaRAGV1(
            resultado="sem_evidencia", texto="Sem evidência no acervo.", ano_letivo=2027, fontes=[], requer_revisao=True,
        )
        with (mock.patch.object(regras, "criar_assistente", return_value=falso),
              mock.patch("ui.tela_assistente._link_disponivel", return_value=False)):
            app = self.perguntar(self.abrir(USUARIO_API), "Como faço a transferencia escolar?")
        self.assertFalse(app.exception)
        self.assertEqual(app.get("link_button"), [])
        self.assertIn("página indisponível no momento", self.textos(app.caption))

    def test_falta_de_evidencia_com_dados_individuais_ou_outro_ciclo_nao_mostra_links(self):
        for pergunta, ano in (("Quais documentos da matrícula com CPF 123?", 2027),
                              ("Quais documentos da matrícula de 2026?", 2026)):
            with self.subTest(pergunta=pergunta):
                falso = mock.Mock()
                falso.orientar.return_value = RespostaRAGV1(
                    resultado="sem_evidencia", texto="Orientação indisponível.", ano_letivo=ano,
                    fontes=[], requer_revisao=True,
                )
                with mock.patch.object(regras, "criar_assistente", return_value=falso):
                    app = self.perguntar(self.abrir(USUARIO_API), pergunta)
                self.assertFalse(app.exception)
                self.assertEqual(app.get("link_button"), [])
                falso.consultar_editais.assert_not_called()

    def test_somente_pedido_explicito_consulta_editais(self):
        titulo = "Edital fictício **original**"
        publicacao = PublicacaoSeduc(
            titulo=titulo, link="/documents/d/seduc/edital-ficticio", data_listagem="2026-12-17",
        )
        portal = RespostaPortalSeducV1(consultado_em="2026-12-17T21:00:00Z", publicacoes=[publicacao])
        for pergunta in ("Saiu algum edital?", "Qual o novo edital lançado?", "Qual foi o edital mais recente?"):
            with self.subTest(pergunta=pergunta):
                falso = mock.Mock()
                falso.consultar_editais.return_value = portal
                with (mock.patch.object(regras, "criar_assistente", return_value=falso),
                      mock.patch("ui.tela_assistente._link_disponivel", return_value=True)):
                    app = self.perguntar(self.abrir(USUARIO_API), pergunta)
                self.assertFalse(app.exception)
                falso.consultar_editais.assert_called_once_with(pergunta)
                falso.orientar.assert_not_called()
                self.assertIn("Consulta externa ao acervo cadastrado", self.textos(app.info))
                self.assertIn("Portal oficial da SEDUC-MT", self.textos(app.info))
                self.assertIn("17/12/2026", self.textos(app.caption))
                self.assertIn(titulo, self.textos(app.text))
                self.assertIn(URL_EDITAIS_SEDUC, [item.proto.url for item in app.get("link_button")])
                self.assertIn(publicacao.link, [item.proto.url for item in app.get("link_button")])

    def test_fonte_cadastrada_conflito_e_protocolo_preservam_o_fluxo(self):
        falso = mock.Mock()
        falso.orientar.side_effect = [
            orientar(PERGUNTA_COR_DOCUMENTOS),
            orientar(PERGUNTA_COR_DOCUMENTOS, "QA-C14"),
        ]
        falso.consultar_protocolos.return_value = []
        with mock.patch.object(regras, "criar_assistente", return_value=falso):
            app = self.perguntar(self.abrir(USUARIO_API), PERGUNTA_COR_DOCUMENTOS)
            app = self.perguntar(app, PERGUNTA_COR_DOCUMENTOS)
            app = self.perguntar(app, "Qual o andamento do protocolo LAB-EDU-0001?")
        self.assertFalse(app.exception)
        falso.consultar_editais.assert_not_called()
        self.assertEqual(falso.orientar.call_count, 2)
        falso.consultar_protocolos.assert_called_once()
        self.assertEqual(app.get("link_button"), [])

    def test_resposta_com_fonte_mostra_documento_e_trecho(self):
        app = self.perguntar(self.abrir(), PERGUNTA_COR)
        self.assertFalse(app.exception)
        markdown = self.textos(app.markdown)
        self.assertIn(PERGUNTA_COR, markdown)
        self.assertIn("QA-COR é ALFA", markdown)
        self.assertIn("Documento: Fonte sintética QA01 01", markdown)
        self.assertIn("Localização: trecho 1 · Ciclo 2027", markdown)
        self.assertIn("Orientação geral · com fonte · simulação", self.textos(app.caption))
        self.assertEqual(len(app.info), 0)

    def test_conflito_mostra_as_duas_fontes_sem_conclusao(self):
        app = self.abrir()
        app.selectbox(key="chat_cenario").set_value("QA-C14")
        app = self.perguntar(app.run(), PERGUNTA_COR)
        markdown = self.textos(app.markdown)
        self.assertIn("Fonte sintética QA01 01", markdown)
        self.assertIn("Fonte sintética QA01 02", markdown)
        self.assertIn("fontes em conflito", self.textos(app.caption))
        self.assertIn("análise humana", self.textos(app.info))

    def test_abstencao_sem_fonte(self):
        app = self.perguntar(self.abrir(), "Qual é o valor de QA-SEM-FONTE?")
        self.assertIn("Não encontrei fonte autorizada", self.textos(app.markdown))
        self.assertNotIn("Fontes consultadas", self.textos(app.markdown))
        self.assertIn("sem fonte autorizada", self.textos(app.caption))
        self.assertIn("Na simulação, nada foi encaminhado", self.textos(app.info))

    def test_ambigua_e_fora_do_escopo(self):
        app = self.perguntar(self.abrir(), "matrícula?")
        app = self.perguntar(app, "Me recomende um filme para assistir hoje")
        captions = self.textos(app.caption)
        self.assertIn("Pedido de esclarecimento", captions)
        self.assertIn("Fora do escopo", captions)
        self.assertIn("Descreva a dúvida com mais detalhes", self.textos(app.markdown))
        self.assertIn("Não consigo ajudar com esse assunto", self.textos(app.markdown))

    def test_consulta_de_protocolo_isolada_entre_a_e_b(self):
        app_a = self.perguntar(self.abrir("QA-ATOR-A"), "Qual o andamento do protocolo LAB-EDU-0001?")
        texto_a = self.textos(app_a.markdown)
        self.assertIn("LAB-EDU-0001", texto_a)
        self.assertIn("QA-ENT-09", texto_a)
        self.assertIn("Aguardando complemento", texto_a)
        self.assertIn("Ainda não há resposta liberada", texto_a)
        self.assertIn("Consulta de protocolo", self.textos(app_a.caption))

        app_b = self.perguntar(self.abrir("QA-ATOR-B"), "Qual o andamento do protocolo LAB-EDU-0001?")
        texto_b = self.textos(app_b.markdown)
        self.assertIn("Não encontrei entre as suas solicitações: LAB-EDU-0001", texto_b)
        self.assertNotIn("QA-ENT-09", texto_b)
        self.assertNotIn("EST-TESTE-001", texto_b)
        self.assertNotIn("Aguardando complemento", texto_b)

    def test_historico_nao_passa_para_outro_cidadao(self):
        app = self.perguntar(self.abrir("QA-ATOR-A"), PERGUNTA_COR)
        self.assertIn(PERGUNTA_COR, self.textos(app.markdown))
        app.session_state["usuario"] = next(item for item in PERFIS_DEMO if item.id == "QA-ATOR-B")
        app = app.run()
        self.assertEqual(len(app.chat_message), 0)
        self.assertNotIn(PERGUNTA_COR, self.textos(app.markdown))
        app.session_state["usuario"] = next(item for item in PERFIS_DEMO if item.id == "QA-ATOR-A")
        app = app.run()
        self.assertIn(PERGUNTA_COR, self.textos(app.markdown))

    def test_falha_de_conexao_tem_mensagem_compreensivel(self):
        config = UISettings(app_env="local", perfis_demo=True, api_url="http://127.0.0.1:9", api_timeout=1)
        app = self.perguntar(self.abrir(USUARIO_API, config), PERGUNTA_COR_DOCUMENTOS)
        self.assertFalse(app.exception)
        erro = self.textos(app.error)
        self.assertTrue(any(trecho in erro for trecho in FALHAS), erro)
        self.assertIn("tente novamente", erro)
        self.assertIn(PERGUNTA_COR_DOCUMENTOS, self.textos(app.markdown))
        self.assertNotIn("ALFA", self.textos(app.markdown))
        # Nova tentativa com a conexao restabelecida (simulada) responde a mesma pergunta.
        with mock.patch.object(regras, "criar_assistente", return_value=regras.SimulacaoAssistente()):
            app = next(item for item in app.button if item.label == "Tentar novamente").click().run()
        self.assertEqual(len(app.error), 0)
        self.assertIn("QA-COR é ALFA", self.textos(app.markdown))
        self.assertEqual(self.textos(app.markdown).count(PERGUNTA_COR_DOCUMENTOS), 1)

    def test_fluxo_sem_sessao_pede_login(self):
        cliente = mock.Mock()
        with mock.patch.object(regras, "criar_assistente", return_value=regras.AssistentePendente(cliente)):
            app = self.perguntar(self.abrir(USUARIO_API), PERGUNTA_COR_DOCUMENTOS)
            self.assertIn("sessão válida de cidadão", self.textos(app.error))
            app = self.perguntar(app, "Qual o andamento do protocolo LAB-EDU-0001?")
        self.assertIn("sessão válida de cidadão", self.textos(app.error))
        self.assertEqual(len(app.warning), 0, "sem perfil fictício, a tela não se apresenta como simulação")

    def test_pede_esclarecimento_sem_consultar_quando_o_servico_e_incerto(self):
        with mock.patch.object(regras, "criar_assistente") as integrar:
            app = self.abrir(USUARIO_API)
            self.assertEqual(len(app.selectbox), 0)
            app = self.perguntar(app, "Como consigo um documento escolar?")
            self.assertIn("Conte o que você precisa fazer", self.textos(app.markdown))
            app = self.perguntar(app, "Como me matricular e pedir meu histórico escolar?")
            self.assertIn("Pergunte sobre um de cada vez", self.textos(app.markdown))
            integrar.assert_not_called()

    def test_resposta_fora_do_contrato_nao_e_exibida(self):
        falso = mock.Mock()
        falso.orientar.return_value = {"resultado": "fundamentada", "texto": "sem fonte", "fontes": []}
        with mock.patch.object(regras, "criar_assistente", return_value=falso):
            app = self.perguntar(self.abrir(), PERGUNTA_COR)
        self.assertIn("não pôde ser conferida", self.textos(app.error))
        self.assertNotIn("sem fonte", self.textos(app.markdown).replace("sem fonte autorizada", ""))

    def test_conflito_com_fonte_restrita_nao_exibe_texto_ou_metadados(self):
        dados = orientar(PERGUNTA_COR, "QA-C14").model_dump(mode="json")
        dados["texto"] = "CONTEUDO-RESTRITO-FICTICIO"
        dados["fontes"][0].update(
            estado="RESTRITO", titulo="TITULO-RESTRITO-FICTICIO", localizador="LOCALIZADOR-RESTRITO-FICTICIO",
        )
        falso = mock.Mock()
        falso.orientar.return_value = dados
        with mock.patch.object(regras, "criar_assistente", return_value=falso):
            app = self.perguntar(self.abrir(), PERGUNTA_COR)
        self.assertFalse(app.exception)
        self.assertIn("não pôde ser conferida", self.textos(app.error))
        exibido = self.textos(app.markdown) + self.textos(app.error) + self.textos(app.caption) + self.textos(app.info)
        for trecho in (dados["texto"], dados["fontes"][0]["titulo"], dados["fontes"][0]["localizador"]):
            self.assertNotIn(trecho, exibido)

    def test_outros_perfis_nao_veem_a_tela(self):
        app = self.abrir("QA-ATOR-R")
        self.assertIn("não está disponível", self.textos(app.error))
        self.assertEqual(len(app.chat_input), 0)


def roteiro_cidadao():
    """As tres telas do cidadao numa mesma sessao; `_pagina` escolhe a tela de cada execucao."""
    import streamlit as st

    from ui.tela_acompanhamento import pagina_minhas_solicitacoes
    from ui.tela_assistente import pagina_assistente
    from ui.tela_solicitacao import pagina_nova_solicitacao

    paginas = {"nova": pagina_nova_solicitacao, "minhas": pagina_minhas_solicitacoes, "chat": pagina_assistente}
    paginas[st.session_state.get("_pagina", "minhas")]()


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class ChatEAcompanhamentoTests(unittest.TestCase):
    """O chat le a mesma simulacao da UI03 guardada na sessao."""

    PERGUNTA_A = "Qual o andamento do protocolo LAB-EDU-0001?"

    def abrir(self):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_function(roteiro_cidadao, default_timeout=30)
        app.session_state["usuario"] = next(item for item in PERFIS_DEMO if item.id == "QA-ATOR-A")
        app.session_state["_config"] = UISettings(
            app_env="local", perfis_demo=True, api_url="http://127.0.0.1:9", api_timeout=1,
        )
        return app

    @staticmethod
    def ir(app, pagina, ator=None):
        app.session_state["_pagina"] = pagina
        if ator:
            app.session_state["usuario"] = next(item for item in PERFIS_DEMO if item.id == ator)
        return app.run()

    @staticmethod
    def perguntar(app, texto):
        app.chat_input[0].set_value(texto)
        return app.run()

    @staticmethod
    def textos(grupo):
        return sem_escape(" ".join(str(item.value) for item in grupo))

    def ultima_resposta(self, app):
        return sem_escape(" ".join(str(item.value) for item in app.chat_message[-1].markdown))

    def complementar_como_a(self, app):
        app = self.ir(app, "minhas", "QA-ATOR-A")
        app.selectbox(key="acp_protocolo").set_value("LAB-EDU-0001")
        app = app.run()
        nome = ui03.LEGIVEL
        app.file_uploader(key=ui03.CHAVE_UPLOAD_A).set_value(
            [(nome, ui03.original(nome), mimetypes.guess_type(nome)[0])])
        app = app.run()
        next(item for item in app.radio if sem_escape(item.label) == f"Tipo do PDF {nome}").set_value(
            FormatoEntrada.PDF_DIGITALIZADO)
        app = next(item for item in app.run().button if item.label == "Enviar complemento").click().run()
        self.assertFalse(app.exception)
        self.assertIn("Simulação: complemento anexado ao protocolo LAB-EDU-0001", self.textos(app.success))
        return app

    def test_chat_mostra_a_pendencia_atualizada_depois_do_complemento_de_a(self):
        app = self.perguntar(self.ir(self.abrir(), "chat"), self.PERGUNTA_A)
        antes = self.ultima_resposta(app)
        self.assertIn("Pendência (Aberta)", antes)
        self.assertIn("Envie uma cópia legível", antes)
        self.assertNotIn("Aguarde a conferência", antes)

        app = self.complementar_como_a(app)
        simulacao = app.session_state[acp.CHAVE_SIMULACAO]

        app = self.perguntar(self.ir(app, "chat"), self.PERGUNTA_A)
        self.assertFalse(app.exception)
        self.assertIs(app.session_state[acp.CHAVE_SIMULACAO], simulacao, "a mesma instância da UI03")
        depois = self.ultima_resposta(app)
        self.assertIn("LAB-EDU-0001", depois)
        self.assertIn("Pendência (Complemento enviado · aguardando conferência)", depois)
        self.assertIn("Aguarde a conferência", depois)
        self.assertIn("não é preciso enviar de novo", depois)
        self.assertNotIn("Envie uma cópia legível", depois)
        self.assertNotIn("Envie", depois.replace("enviar de novo", ""))
        self.assertNotIn("Pendência (Aberta)", depois)
        self.assertIn("Aguardando complemento", depois)  # a situacao so muda com a confirmacao da API
        # A resposta anterior continua no historico como foi dada.
        self.assertIn("Pendência (Aberta)", self.textos(app.chat_message[1].markdown))

    def test_b_continua_sem_acesso_ao_protocolo_de_a_depois_do_complemento(self):
        app = self.complementar_como_a(self.abrir())
        app = self.perguntar(self.ir(app, "chat", "QA-ATOR-B"), self.PERGUNTA_A)
        resposta = self.ultima_resposta(app)
        self.assertIn("Não encontrei entre as suas solicitações: LAB-EDU-0001", resposta)
        for trecho in ("QA-ENT-09", ui03.LEGIVEL, "EST-TESTE-001", "Complemento enviado", "Aguardando complemento"):
            self.assertNotIn(trecho, resposta)
        app = self.perguntar(app, "Qual o andamento das minhas solicitações?")
        resposta = self.ultima_resposta(app)
        self.assertIn("LAB-EDU-0002", resposta)
        self.assertNotIn("LAB-EDU-0001", resposta)
        self.assertIn("Pendência (Aberta)", resposta)
        self.assertIn("Envie-os neste mesmo protocolo", resposta)  # aberta ainda orienta o envio
        self.assertNotIn("Aguarde a conferência", resposta)
        app = self.ir(app, "minhas")
        self.assertEqual(app.selectbox(key="acp_protocolo").options, ["LAB-EDU-0002 (QA-PROT-B)"])

    def test_previa_da_nova_solicitacao_nao_gera_protocolo_para_o_chat(self):
        from tests import test_ui02 as ui02

        app = self.ir(self.abrir(), "nova")
        app.radio(key="sol_vinculo").set_value("responsavel_legal")
        app.text_input(key="sol_titular").input("EST-TESTE-001")
        app.text_area(key="sol_mensagem").input(ui02.texto_digitado())
        app = next(item for item in app.run().button if item.label == "Registrar solicitação").click().run()
        self.assertFalse(app.exception)
        self.assertIn("Teste local", self.textos(app.warning))
        self.assertEqual(len(app.success), 0)
        self.assertNotIn("LAB-EDU", self.textos(app.markdown))
        app = self.perguntar(self.ir(app, "chat"), "Qual o andamento das minhas solicitações?")
        resposta = self.ultima_resposta(app)
        self.assertEqual(resposta.count("LAB-EDU-"), 1, resposta)
        self.assertIn("LAB-EDU-0001", resposta)
        app = self.ir(app, "minhas")
        self.assertEqual(app.selectbox(key="acp_protocolo").options, ["LAB-EDU-0001 (QA-PROT-A)"])


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class NavegacaoTests(unittest.TestCase):
    def test_area_do_cidadao_leva_ao_assistente_e_sair_apaga_o_historico(self):
        from streamlit.testing.v1 import AppTest

        ambiente = {"EDUORIENTA_APP_ENV": "local", "EDUORIENTA_UI_PERFIS_DEMO": "true",
                    "EDUORIENTA_API_URL": "http://127.0.0.1:9", "EDUORIENTA_API_TIMEOUT": "1"}
        with mock.patch.dict(os.environ, ambiente):
            app = AppTest.from_file(str(ROOT / "ui" / "streamlit_app.py"), default_timeout=20).run()
            app.radio[0].set_value("QA-ATOR-A")
            next(item for item in app.button if item.label == "Entrar com perfil fictício").click().run()
            links = [item.label for item in app.get("page_link")]
            self.assertEqual(links, ["Ir para Nova solicitação", "Ir para Minhas solicitações",
                                     "Ir para Assistente virtual"])
            app.session_state[regras.CHAVE_HISTORICO] = regras.Historicos({"QA-ATOR-A": [regras.Mensagem("user", "pergunta")]})
            next(item for item in app.button if item.label == "Sair").click().run()
        self.assertFalse(app.exception)
        self.assertNotIn(regras.CHAVE_HISTORICO, app.session_state)


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt")
class ConsultaChatAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_api06.Api06HTTPTests.setUpClass.__func__(cls)
        cls.addClassCleanup(test_api06.Api06HTTPTests.tearDownClass.__func__, cls)

    def test_chat_mostra_andamento_so_ao_titular_autenticado(self):
        from streamlit.testing.v1 import AppTest

        config = UISettings(app_env="homologacao", api_url=self.base)
        cliente = ClienteAPI(self.base, 5)
        pergunta = f"Qual o andamento do protocolo {self.protocolo}?"
        respostas = {}
        for ator in ("QA-ATOR-A", "QA-ATOR-B"):
            estado = {}
            entrar_api(estado, cliente, ator, test_api06.SENHA_TESTE)
            app = AppTest.from_function(roteiro_tela, default_timeout=30)
            app.session_state["_config"] = config
            for chave, valor in estado.items():
                app.session_state[chave] = valor
            app.run()
            app.chat_input[0].set_value(pergunta).run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            respostas[ator] = sem_escape(" ".join(item.value for item in app.markdown))
        self.assertIn("Situação da solicitação", respostas["QA-ATOR-A"])
        self.assertIn("Não encontrei entre as suas solicitações", respostas["QA-ATOR-B"])
        for texto in respostas.values():
            self.assertNotIn("QA-ATOR-A", texto)
            self.assertNotIn("QA-PROT-A", texto)
            self.assertNotIn("DADO FICTICIO - historico", texto)


if __name__ == "__main__":
    unittest.main()
