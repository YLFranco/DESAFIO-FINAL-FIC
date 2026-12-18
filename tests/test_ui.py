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
from ui.conexao import ClienteAPI, FalhaConexao, IdentidadeAPI
from ui.config import UISettings
from ui.sessao import (
    AREA_POR_PERFIL, CHAVE_AVISO_SESSAO, CHAVE_SESSAO_API, CHAVE_USUARIO, PERFIS_DEMO,
    entrar_api, entrar_demo, revalidar_api, sair, trocar_perfil, usuario_atual,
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

IDENTIDADE = {"id": "QA-ATOR-A", "nome": "Pessoa fictícia A", "perfis": ["cidadao", "gestor"]}
AUTENTICACAO = {"access_token": "t" * 43, "token_type": "bearer", "expira_em": "2099-12-15T12:00:00Z",
                "usuario": IDENTIDADE}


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

    def test_login_api_invalido_ou_indisponivel_nao_abre_sessao(self):
        cliente = ClienteAPI("http://api", 2, abrir_com(json.dumps(HEALTH).encode()))
        estado = {}
        with self.assertRaises(ValueError):
            entrar_api(estado, cliente, " ", "senha")
        with self.assertRaisesRegex(FalhaConexao, "sessão inválida"):
            entrar_api(estado, cliente, "pessoa", "senha")
        with self.assertRaises(FalhaConexao):
            entrar_api(estado, ClienteAPI("http://api", 2, abrir_com(URLError("recusada"))), "pessoa", "senha")
        self.assertEqual(estado, {})

    def test_login_envia_json_e_usa_a_identidade_da_api(self):
        abrir = mock.Mock(side_effect=abrir_com(json.dumps(AUTENTICACAO).encode()))
        cliente = ClienteAPI("http://api", 2, abrir)
        estado = {"rascunho": "sessão anterior"}
        usuario = entrar_api(estado, cliente, " QA-ATOR-A ", "senha-fictícia")
        pedido = abrir.call_args.args[0]
        self.assertEqual((pedido.get_method(), pedido.full_url), ("POST", "http://api/api/v1/auth/login"))
        self.assertEqual(json.loads(pedido.data), {"usuario_id": "QA-ATOR-A", "senha": "senha-fictícia"})
        self.assertEqual((usuario.id, usuario.perfil, usuario.origem), ("QA-ATOR-A", Perfil.CIDADAO, "api"))
        self.assertEqual(usuario.perfis, (Perfil.CIDADAO, Perfil.GESTOR))
        self.assertEqual(set(estado), {CHAVE_USUARIO, CHAVE_SESSAO_API})
        self.assertNotIn(AUTENTICACAO["access_token"], repr(estado))

    def test_erros_de_login_nao_repassam_detalhes_da_api(self):
        for status, mensagem in ((401, "Usuário ou senha inválidos"), (429, "Muitas tentativas"),
                                 (422, "A API recusou o pedido")):
            with self.subTest(status=status):
                resposta = erro_http(status, b'{"mensagem": "senha-ficticia"}')
                cliente = ClienteAPI("http://api", 2, abrir_com(resposta))
                with self.assertRaisesRegex(FalhaConexao, mensagem) as erro:
                    entrar_api({}, cliente, "QA-ATOR-A", "senha-ficticia")
                self.assertNotIn("senha-ficticia", erro.exception.texto())

    def test_perfil_revogado_limpa_rascunho_e_atualiza_a_area(self):
        cliente = ClienteAPI("http://api", 2, abrir_com(json.dumps(AUTENTICACAO).encode()))
        estado = {}
        entrar_api(estado, cliente, "QA-ATOR-A", "senha-fictícia")
        trocar_perfil(estado, Perfil.REVISOR_INDIVIDUAL)
        self.assertEqual(usuario_atual(estado).perfil, Perfil.CIDADAO)
        trocar_perfil(estado, Perfil.GESTOR)
        self.assertEqual(usuario_atual(estado).perfil, Perfil.GESTOR)
        estado["rascunho"] = "dados do gestor"
        identidade = IdentidadeAPI.model_validate({**IDENTIDADE, "perfis": ["cidadao"]})
        with mock.patch.object(cliente, "identidade", return_value=identidade):
            self.assertEqual(revalidar_api(estado, cliente).perfil, Perfil.CIDADAO)
        self.assertNotIn("rascunho", estado)

    def test_troca_de_url_nao_reenvia_o_token(self):
        cliente = ClienteAPI("http://api", 2, abrir_com(json.dumps(AUTENTICACAO).encode()))
        estado = {}
        entrar_api(estado, cliente, "QA-ATOR-A", "senha-fictícia")
        outro_http = mock.Mock()
        self.assertIsNone(revalidar_api(estado, ClienteAPI("http://outra-api", 2, outro_http)))
        outro_http.assert_not_called()
        self.assertEqual(set(estado), {CHAVE_AVISO_SESSAO})

    def test_logout_com_falha_limpa_token_e_informa_revogacao_nao_confirmada(self):
        cliente = ClienteAPI("http://api", 2, abrir_com(json.dumps(AUTENTICACAO).encode()))
        estado = {}
        entrar_api(estado, cliente, "QA-ATOR-A", "senha-fictícia")
        with mock.patch.object(cliente, "sair", side_effect=FalhaConexao("Falha ao conectar")):
            sair(estado, cliente)
        self.assertEqual(set(estado), {CHAVE_AVISO_SESSAO})
        self.assertIn("não confirmou o encerramento", estado[CHAVE_AVISO_SESSAO])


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
    def test_tela_inicial_identifica_prototipo_sem_aviso_de_conexao(self):
        app = self.iniciar()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Entrar")
        self.assertIn("Protótipo acadêmico", self.textos(app))
        self.assertFalse(app.error)
        self.assertEqual(app.text_input(key="_login_usuario").label, "Usuário")
        self.assertEqual(app.text_input(key="_login_senha").label, "Senha")
        self.assertEqual(app.radio[0].label, "Perfil fictício")

    def test_login_sem_api_mostra_mensagem_compreensivel(self):
        app = self.iniciar()
        app.text_input[0].input("pessoa")
        app.text_input[1].input("senha-ficticia")
        next(item for item in app.button if item.label == "Entrar").click().run()
        self.assertFalha(app)
        self.assertNotIn(CHAVE_USUARIO, app.session_state)

    def test_cada_perfil_ve_somente_sua_area_e_sair_limpa_sessao(self):
        from streamlit import navigation

        for ator, titulo in [("QA-ATOR-A", "Área do cidadão"), ("QA-ATOR-R", "Área do revisor"),
                             ("QA-ATOR-G", "Área do gestor")]:
            with self.subTest(ator=ator):
                with mock.patch("streamlit.navigation", wraps=navigation) as navegar:
                    app = self.entrar(self.iniciar(), ator)
                self.assertFalse(app.exception)
                self.assertEqual(app.title[0].value, titulo)
                self.assertEqual(list(navegar.call_args.args[0]), ["Atendimento"])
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
    """Exerce Streamlit e HTTP com o SQLite e as contas fictícias da API06."""

    @classmethod
    def setUpClass(cls):
        from tests import test_api06

        cls.senha_fixture = test_api06.SENHA_TESTE
        test_api06.Api06HTTPTests.setUpClass.__func__(cls)
        cls.addClassCleanup(test_api06.Api06HTTPTests.tearDownClass.__func__, cls)
        test_api06.auth.provisionar(cls.db, "QA-ATOR-MULTI", "Pessoa fictícia multiperfil",
                                    [Perfil.CIDADAO, Perfil.GESTOR], cls.senha_fixture)

    def iniciar(self, **variaveis):
        self.api_url = self.base
        return super().iniciar(EDUORIENTA_APP_ENV="homologacao", EDUORIENTA_UI_PERFIS_DEMO="false", **variaveis)

    def test_tela_inicial_mostra_login_e_cadastro_sem_status_da_api(self):
        app = self.iniciar()
        self.assertFalse(app.exception)
        self.assertFalse(app.success)
        self.assertNotIn("API disponível", self.textos(app))
        self.assertEqual([botao.label for botao in app.button], ["Entrar", "Cadastrar"])

    def login(self, app, identificador, senha=None):
        app.text_input(key="_login_usuario").input(identificador)
        app.text_input(key="_login_senha").input(senha if senha is not None else self.senha_fixture)
        next(item for item in app.button if item.label == "Entrar").click().run()
        self.assertFalse(app.exception)
        return app

    def test_login_incorreto_mostra_aviso_e_limpa_o_campo(self):
        app = self.login(self.iniciar(), "QA-ATOR-A", "senha-ficticia-errada")
        self.assertEqual([aviso.value for aviso in app.error], ["Usuário ou senha inválidos."])
        self.assertEqual(app.text_input(key="_login_senha").value, "")
        self.assertNotIn(CHAVE_USUARIO, app.session_state)
        self.assertNotIn(CHAVE_SESSAO_API, app.session_state)

    def test_cidadao_cria_conta_na_tela_de_login_e_entra_com_a_propria_senha(self):
        app = self.iniciar()
        self.assertIn("Não tem conta? Faça o cadastro", self.textos(app))
        self.assertEqual([campo.key for campo in app.text_input], ["_login_usuario", "_login_senha"])
        next(botao for botao in app.button if botao.label == "Cadastrar").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Cadastro")
        next(botao for botao in app.button if botao.label == "Voltar para o login").click().run()
        self.assertEqual(app.title[0].value, "Entrar")
        next(botao for botao in app.button if botao.label == "Cadastrar").click().run()
        identificador = "QA-AUTOCADASTRO-UI"
        app.text_input(key="_cadastro_usuario").input(identificador)
        app.text_input(key="_cadastro_nome").input("Pessoa fictícia do autocadastro")
        app.text_input(key="_cadastro_senha").input(self.senha_fixture)
        app.text_input(key="_cadastro_confirmacao").input("Senha que não confere")
        next(botao for botao in app.button if botao.label == "Criar conta").click().run()
        self.assertEqual(app.title[0].value, "Cadastro")
        self.assertIn("repita a mesma senha", self.textos(app))
        app.text_input(key="_cadastro_confirmacao").input(self.senha_fixture)
        next(botao for botao in app.button if botao.label == "Criar conta").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Entrar")
        self.assertTrue(any("Conta criada" in aviso.value for aviso in app.success))
        self.assertEqual(app.text_input(key="_login_usuario").value, identificador)
        self.assertEqual(app.text_input(key="_login_senha").value, "")
        self.assertNotIn(CHAVE_SESSAO_API, app.session_state)
        app = self.login(app, identificador)
        self.assertEqual(app.title[0].value, "Área do cidadão")
        self.assertEqual(app.session_state[CHAVE_USUARIO].perfis, (Perfil.CIDADAO,))

    def test_login_real_dos_tres_perfis_e_selecao_multiperfil(self):
        for identificador, titulo in (("QA-ATOR-A", "Área do cidadão"), ("QA-ATOR-R", "Área do revisor"),
                                      ("QA-ATOR-G", "Área do gestor")):
            with self.subTest(identificador=identificador):
                app = self.login(self.iniciar(), identificador)
                self.assertEqual(app.title[0].value, titulo)
                self.assertEqual(app.session_state[CHAVE_USUARIO].origem, "api")
                self.assertNotIn("_login_senha", app.session_state)
        app = self.login(self.iniciar(), "QA-ATOR-MULTI")
        app.session_state["rascunho"] = "dados do cidadão"
        app.sidebar.selectbox(key="_perfil_api").set_value(Perfil.GESTOR).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Área do gestor")
        self.assertNotIn("rascunho", app.session_state)

    def test_cadastro_autenticado_pela_tela_e_login_das_novas_contas(self):
        from streamlit.testing.v1 import AppTest

        def roteiro_cadastro():
            from ui.tela_usuarios import pagina_cadastro_usuarios

            pagina_cadastro_usuarios()

        casos = (
            ("QA-ATOR-G", "QA-CIDADAO-B-UI", Perfil.CIDADAO, "Área do cidadão"),
            ("QA-ATOR-R", "QA-REVISOR-UI", Perfil.REVISOR_INDIVIDUAL, "Área do revisor"),
        )
        cliente = ClienteAPI(self.base, 5)
        for operador, identificador, perfil, area in casos:
            with self.subTest(perfil=perfil):
                estado = {}
                entrar_api(estado, cliente, operador, self.senha_fixture)
                app = AppTest.from_function(roteiro_cadastro, default_timeout=20)
                app.session_state["_config"] = UISettings(api_url=self.base)
                for chave, valor in estado.items():
                    app.session_state[chave] = valor
                app.run()
                self.assertEqual(app.title[0].value, "Cadastro de usuários")
                campos = {campo.label: campo for campo in app.text_input}
                campos["Usuário de acesso"].input(identificador)
                campos["Nome de exibição"].input("Conta fictícia do cadastro")
                campos["Senha inicial"].input(self.senha_fixture)
                campos["Repita a senha inicial"].input(self.senha_fixture)
                if perfil == Perfil.CIDADAO:
                    app.checkbox[0].set_value(True)
                else:
                    self.assertFalse(app.checkbox)
                next(botao for botao in app.button if botao.label == "Cadastrar usuário").click().run()
                self.assertFalse(app.exception)
                self.assertTrue(any("cadastrada" in aviso.value for aviso in app.success))
                nova_conta = self.login(self.iniciar(), identificador)
                self.assertEqual(nova_conta.title[0].value, area)
                self.assertEqual(nova_conta.session_state[CHAVE_USUARIO].perfil, perfil)
                if perfil == Perfil.CIDADAO:
                    sessao = nova_conta.session_state[CHAVE_SESSAO_API]
                    self.assertEqual(cliente.obter_lista_json(
                        "/api/v1/solicitacoes?como_cidadao=true", token=sessao.token,
                    ), [])

    def test_logout_revoga_apenas_a_sessao_da_aba(self):
        a = self.login(self.iniciar(), "QA-ATOR-A")
        b = self.login(self.iniciar(), "QA-ATOR-B")
        cliente = ClienteAPI(self.base, 3)
        token_a = a.session_state[CHAVE_SESSAO_API].token
        token_b = b.session_state[CHAVE_SESSAO_API].token
        a.session_state["rascunho"] = "dados do cidadão A"
        next(item for item in a.sidebar.button if item.label == "Sair").click().run()
        self.assertFalse(a.exception)
        self.assertEqual(a.title[0].value, "Entrar")
        self.assertNotIn(CHAVE_SESSAO_API, a.session_state)
        self.assertNotIn("rascunho", a.session_state)
        with self.assertRaises(FalhaConexao) as erro:
            cliente.identidade(token_a)
        self.assertEqual(erro.exception.status_http, 401)
        self.assertEqual(cliente.identidade(token_b).id, "QA-ATOR-B")
        b.run()
        self.assertEqual(b.title[0].value, "Área do cidadão")

    def test_sessao_revogada_no_servidor_fecha_as_paginas_protegidas(self):
        app = self.login(self.iniciar(), "QA-ATOR-R")
        ClienteAPI(self.base, 3).sair(app.session_state[CHAVE_SESSAO_API].token)
        app.run()
        self.assertEqual(app.title[0].value, "Entrar")
        self.assertIn("acesso foi revogado", self.textos(app))
        self.assertNotIn(CHAVE_SESSAO_API, app.session_state)

    def test_falha_temporaria_na_revalidacao_oculta_a_area_ate_confirmar_a_sessao(self):
        app = self.login(self.iniciar(), "QA-ATOR-R")
        with mock.patch.object(ClienteAPI, "identidade", side_effect=FalhaConexao("A API está indisponível.")):
            app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Confirme sua sessão")
        self.assertIn("A API está indisponível", self.textos(app))
        self.assertIn(CHAVE_SESSAO_API, app.session_state)
        next(item for item in app.button if item.label == "Tentar novamente").click().run()
        self.assertEqual(app.title[0].value, "Área do revisor")

    def test_cliente_le_health_real(self):
        estado = ClienteAPI(self.base, 3).estado()
        self.assertTrue(estado.contratos_compativeis)
        self.assertEqual(estado.ambiente, "homologacao")
