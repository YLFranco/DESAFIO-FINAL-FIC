"""UI01: configuracao, conexao, sessao e navegacao da interface Streamlit."""

from email.message import Message
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import unittest
from unittest import mock
from urllib.error import HTTPError, URLError

from pydantic import ValidationError

from app.contracts.v1 import CONTRACT_VERSION
from app.contracts.v1.enums import Perfil
from tests import test_api
from ui.conexao import ClienteAPI, FalhaConexao
from ui.config import UISettings
from ui.sessao import (
    AREA_POR_PERFIL, CHAVE_USUARIO, PERFIS_DEMO, LoginIndisponivel, entrar_api, entrar_demo, sair, usuario_atual,
)

ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "ui" / "streamlit_app.py")
FALHAS = ("Não foi possível conectar", "demorou mais de")
TEM_STREAMLIT = importlib.util.find_spec("streamlit") is not None


def porta_livre():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


class Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def abrir_com(resultado):
    def abrir(pedido, timeout):
        if isinstance(resultado, BaseException):
            raise resultado
        return Resposta(resultado)
    return abrir


def erro_http(codigo, corpo):
    headers = Message()
    headers["X-Correlation-ID"] = "cabecalho"
    return HTTPError("http://api", codigo, "erro", headers, io.BytesIO(corpo))


HEALTH = {
    "status": "ok", "servico": "EduOrienta MT", "versao_api": "0.1.0",
    "versao_contratos": CONTRACT_VERSION, "ambiente": "local", "commit": "local",
}


class ConfigTests(unittest.TestCase):
    def test_perfis_demo_somente_em_ambiente_local(self):
        self.assertTrue(UISettings(app_env="local", perfis_demo=True).perfis_demo)
        for ambiente in ["homologacao", "producao"]:
            with self.subTest(ambiente=ambiente), self.assertRaises(ValidationError):
                UISettings(app_env=ambiente, perfis_demo=True)

    def test_url_da_api(self):
        self.assertEqual(UISettings(api_url="http://api:8000/").api_url, "http://api:8000")
        for url in ["ftp://api", "api:8000", "http://usuario:senha@api", "http://api?token=x"]:
            with self.subTest(url=url), self.assertRaises(ValidationError):
                UISettings(api_url=url)

    def test_porta_da_api(self):
        for url, esperado in [("http://api", "http://api"), ("http://api:8000/", "http://api:8000"),
                              ("https://127.0.0.1:65535", "https://127.0.0.1:65535")]:
            with self.subTest(url=url):
                self.assertEqual(UISettings(api_url=url).api_url, esperado)
        for url, porta in [("http://127.0.0.1:abc", "'abc'"), ("http://127.0.0.1:65536", "'65536'")]:
            with self.subTest(url=url), self.assertRaises(ValidationError) as contexto:
                UISettings(api_url=url)
            mensagem = contexto.exception.errors()[0]["msg"]
            self.assertIn("EDUORIENTA_API_URL tem porta invalida", mensagem)
            self.assertIn(porta, mensagem)


class ConexaoTests(unittest.TestCase):
    def falha(self, resultado):
        with self.assertRaises(FalhaConexao) as contexto:
            ClienteAPI("http://api", 2, abrir_com(resultado)).estado()
        return contexto.exception

    def test_health_valido(self):
        estado = ClienteAPI("http://api", 2, abrir_com(json.dumps(HEALTH).encode())).estado()
        self.assertTrue(estado.contratos_compativeis)
        divergente = ClienteAPI("http://api", 2, abrir_com(json.dumps({**HEALTH, "versao_contratos": "v0"}).encode()))
        self.assertFalse(divergente.estado().contratos_compativeis)

    def test_api_fora_do_ar(self):
        erro = self.falha(URLError(ConnectionRefusedError()))
        self.assertIn("Não foi possível conectar", erro.texto())
        self.assertIn("http://api", erro.texto())

    def test_tempo_esgotado(self):
        for excecao in [TimeoutError(), URLError(TimeoutError())]:
            with self.subTest(excecao=excecao):
                self.assertIn("demorou mais de 2 segundos", self.falha(excecao).texto())

    def test_erro_interno_repassa_correlacao_sem_detalhes(self):
        corpo = json.dumps({"codigo": "ERRO_INTERNO", "mensagem": "Traceback secreto", "correlacao_id": "abc"}).encode()
        erro = self.falha(erro_http(500, corpo))
        self.assertIn("falha interna", erro.texto())
        self.assertIn("abc", erro.texto())
        self.assertNotIn("Traceback", erro.texto())

    def test_erro_sem_envelope_usa_cabecalho(self):
        erro = self.falha(erro_http(404, b"<html>"))
        self.assertEqual(erro.correlacao_id, "cabecalho")

    def test_resposta_inesperada(self):
        for corpo in [b"<html>", b"[]", json.dumps({"status": "ok"}).encode()]:
            with self.subTest(corpo=corpo):
                self.assertIsInstance(self.falha(corpo), FalhaConexao)


class SessaoTests(unittest.TestCase):
    local = UISettings(app_env="local", perfis_demo=True)

    def test_perfis_demo_correspondem_a_qa01(self):
        dados = json.loads((ROOT / "tests/qa01/dados/perfis.json").read_text(encoding="utf-8"))
        self.assertEqual({item.id for item in PERFIS_DEMO}, {item["id"] for item in dados["perfis"]})

    def test_areas_cobrem_cidadao_revisor_e_gestor(self):
        self.assertEqual(set(AREA_POR_PERFIL.values()), {"cidadao", "revisor", "gestor"})
        self.assertNotIn(Perfil.CURADOR, AREA_POR_PERFIL)

    def test_entrar_demo_e_sair(self):
        estado = {"residuo": "valor de formulario"}
        usuario = entrar_demo(estado, "QA-ATOR-R", self.local)
        self.assertEqual(usuario.area, "revisor")
        self.assertEqual(usuario_atual(estado), usuario)
        self.assertNotIn("residuo", estado)
        estado["outra_chave"] = 1
        sair(estado)
        self.assertEqual(estado, {})
        self.assertIsNone(usuario_atual(estado))

    def test_demo_desativado_recusa_entrada(self):
        for config in [UISettings(app_env="local"), UISettings.model_construct(app_env="producao", perfis_demo=True)]:
            with self.subTest(config=config), self.assertRaises(PermissionError):
                entrar_demo({}, "QA-ATOR-A", config)
        with self.assertRaises(ValueError):
            entrar_demo({}, "inexistente", self.local)

    def test_usuario_forjado_nao_e_aceito(self):
        self.assertIsNone(usuario_atual({CHAVE_USUARIO: {"perfil": "gestor"}}))

    def test_login_api_pendente(self):
        cliente = ClienteAPI("http://api", 2, abrir_com(json.dumps(HEALTH).encode()))
        estado = {}
        with self.assertRaises(ValueError):
            entrar_api(estado, cliente, " ", "senha")
        with self.assertRaises(LoginIndisponivel):
            entrar_api(estado, cliente, "pessoa", "senha")
        with self.assertRaises(FalhaConexao):
            entrar_api(estado, ClienteAPI("http://api", 2, abrir_com(URLError("recusada"))), "pessoa", "senha")
        self.assertEqual(estado, {})


class ExecucaoInterface:
    """Executa o script real com AppTest, sem navegador."""

    api_url = None

    def iniciar(self, **variaveis):
        from streamlit.testing.v1 import AppTest

        ambiente = {
            "EDUORIENTA_APP_ENV": "local",
            "EDUORIENTA_UI_PERFIS_DEMO": "true",
            "EDUORIENTA_API_URL": self.api_url or f"http://127.0.0.1:{porta_livre()}",
            "EDUORIENTA_API_TIMEOUT": "2",
            **variaveis,
        }
        patcher = mock.patch.dict(os.environ, ambiente)
        patcher.start()
        self.addCleanup(patcher.stop)
        app = AppTest.from_file(APP, default_timeout=20)
        app.run()
        return app

    @staticmethod
    def textos(app):
        return " ".join(
            str(item.value) for grupo in (app.markdown, app.error, app.warning, app.success, app.caption)
            for item in grupo
        )

    def assertFalha(self, app):
        # No Windows, porta fechada em 127.0.0.1 pode esgotar o tempo antes da recusa.
        texto = " ".join(item.value for item in app.error)
        self.assertTrue(any(trecho in texto for trecho in FALHAS), texto)

    def entrar(self, app, ator):
        app.radio[0].set_value(ator)
        botao = next(item for item in app.button if item.label == "Entrar com perfil fictício")
        botao.click().run()
        return app


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class InterfaceTests(ExecucaoInterface, unittest.TestCase):
    def test_tela_inicial_identifica_prototipo_e_falha_de_conexao(self):
        app = self.iniciar()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Entrar")
        self.assertIn("Protótipo acadêmico", self.textos(app))
        self.assertFalha(app)
        self.assertEqual([item.label for item in app.text_input], ["Usuário", "Senha"])
        self.assertEqual(app.radio[0].label, "Perfil fictício")

    def test_login_sem_api_mostra_mensagem_compreensivel(self):
        app = self.iniciar()
        app.text_input[0].input("pessoa")
        app.text_input[1].input("senha-ficticia")
        next(item for item in app.button if item.label == "Entrar").click().run()
        self.assertFalha(app)
        self.assertNotIn(CHAVE_USUARIO, app.session_state)

    def test_cada_perfil_ve_somente_sua_area_e_sair_limpa_sessao(self):
        for ator, titulo in [("QA-ATOR-A", "Área do cidadão"), ("QA-ATOR-R", "Área do revisor"),
                             ("QA-ATOR-G", "Área do gestor")]:
            with self.subTest(ator=ator):
                app = self.entrar(self.iniciar(), ator)
                self.assertFalse(app.exception)
                self.assertEqual(app.title[0].value, titulo)
                app.session_state["rascunho"] = "dado da sessao"
                sair_botao = next(item for item in app.sidebar.button if item.label == "Sair")
                sair_botao.click().run()
                self.assertEqual(app.title[0].value, "Entrar")
                self.assertNotIn(CHAVE_USUARIO, app.session_state)
                self.assertNotIn("rascunho", app.session_state)

    def test_sem_modo_demo_nao_ha_perfis_ficticios(self):
        app = self.iniciar(EDUORIENTA_UI_PERFIS_DEMO="false")
        self.assertEqual(len(app.radio), 0)

    def test_configuracao_insegura_interrompe(self):
        app = self.iniciar(EDUORIENTA_APP_ENV="producao")
        self.assertIn("configuração é inválida", " ".join(item.value for item in app.error))
        self.assertEqual(len(app.text_input), 0)

    def test_porta_invalida_mostra_erro_de_configuracao(self):
        app = self.iniciar(EDUORIENTA_API_URL="http://127.0.0.1:abc")
        self.assertFalse(app.exception)
        self.assertIn("configuração é inválida", " ".join(item.value for item in app.error))
        self.assertIn("EDUORIENTA_API_URL tem porta invalida ('abc')", self.textos(app))
        self.assertEqual(len(app.text_input), 0)


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class InterfaceComAPITests(ExecucaoInterface, unittest.TestCase):
    """Repete a navegacao com a API real da #2 em execucao."""

    setUpClass = classmethod(test_api.ApiHTTPTests.setUpClass.__func__)
    tearDownClass = classmethod(test_api.ApiHTTPTests.tearDownClass.__func__)

    def iniciar(self, **variaveis):
        self.api_url = self.base_url
        return super().iniciar(**variaveis)

    def test_tela_inicial_mostra_api_disponivel(self):
        app = self.iniciar()
        self.assertFalse(app.exception)
        self.assertIn(f"API disponível · contratos {CONTRACT_VERSION}", " ".join(item.value for item in app.success))

    def test_login_informa_que_a_rota_da_8_esta_pendente(self):
        app = self.iniciar()
        app.text_input[0].input("pessoa")
        app.text_input[1].input("senha-ficticia")
        next(item for item in app.button if item.label == "Entrar").click().run()
        self.assertIn("Issue #8", " ".join(item.value for item in app.warning))
        self.assertNotIn(CHAVE_USUARIO, app.session_state)

    def test_cliente_le_health_real(self):
        estado = ClienteAPI(self.base_url, 3).estado()
        self.assertTrue(estado.contratos_compativeis)
        self.assertEqual(estado.ambiente, "homologacao")
