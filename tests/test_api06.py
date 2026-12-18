"""API06: identidades reais de teste, isolamento e originais privados."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import asyncio
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4
import zipfile

from sqlalchemy import delete, func, select

from app.contracts.v1 import SolicitacaoCriarV1
from app.contracts.v1.enums import Categoria, FormatoEntrada, Perfil, Vinculo
from app.core.cadastro_origem import CABECALHO_ORIGEM, cabecalhos_origem
from app.core.config import Settings
from app.main import create_app
from app.operational import auth
from app.operational.files import ArquivoInvalido, ArquivosPrivados, LIMITE_BYTES, guardar_anexo, validar_arquivo
from app.operational.permissions import autorizar_solicitacao
from app.persistence import Database
from app.persistence.models import (
    Anexo, CredencialUsuario, Evento, Idempotencia, LimiteLogin, PapelUsuario, SessaoAutenticada, Solicitacao, Usuario,
    VinculoUsuario, utc_now,
)
from app.persistence.repository import RepositorioOperacional

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/qa01/originais"
SENHA_TESTE = "DADO-FICTICIO-apenas-testes-2026"
CHAVE_ORIGEM_TESTE = "DADO-FICTICIO-assinatura-de-origem-2026"


def preparar(db, identificador="QA-ATOR-A", perfil=Perfil.CIDADAO):
    auth.provisionar(db, identificador, "Pessoa ficticia " + identificador, [perfil], SENHA_TESTE)
    if perfil == Perfil.CIDADAO:
        RepositorioOperacional(db).registrar_vinculo(identificador, identificador,
                                                    Vinculo.ESTUDANTE_MAIOR, verificado=True)
    return auth.Actor(identificador, "Pessoa ficticia " + identificador, frozenset([perfil]))


def pedido(db, pessoa):
    return RepositorioOperacional(db).criar_solicitacao(SolicitacaoCriarV1(
        titular_id=pessoa.id, solicitante_id=pessoa.id, vinculo=Vinculo.ESTUDANTE_MAIOR,
        mensagem="DADO FICTICIO - historico", categoria=Categoria.SED04, ano_letivo=None,
        chave_idempotencia=str(uuid4()),
    )).dados


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "operacional.sqlite3")
        self.db.migrate()
        self.a = preparar(self.db)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def entrar(self, **kwargs):
        return auth.entrar(self.db, self.a.id, SENHA_TESTE, "cliente-ficticio", **kwargs)

    def test_hash_com_salt_e_token_nao_sao_credenciais_em_texto_aberto(self):
        a, b = auth.derivar_senha(SENHA_TESTE), auth.derivar_senha(SENHA_TESTE)
        self.assertNotEqual(a, b)
        self.assertNotIn(SENHA_TESTE, a)
        self.assertTrue(auth.conferir_senha(SENHA_TESTE, a))
        self.assertFalse(auth.conferir_senha("senha incorreta", a))
        token, pessoa, _ = self.entrar()
        with self.db.session() as session:
            row = session.scalar(select(SessaoAutenticada))
            self.assertNotEqual(row.token_sha256, token)
            self.assertEqual(row.token_sha256, hashlib.sha256(token.encode()).hexdigest())
            self.assertNotIn(SENHA_TESTE, session.get(CredencialUsuario, pessoa.id).senha_hash)

    def test_recebimento_identifica_representante_autenticado_e_preserva_titular(self):
        representante = preparar(self.db, "QA-ATOR-REP")
        repo = RepositorioOperacional(self.db, registrar_recebimentos=True)
        repo.registrar_vinculo(self.a.id, representante.id, Vinculo.REPRESENTANTE, verificado=True)
        entrada = SolicitacaoCriarV1(
            titular_id=self.a.id, solicitante_id=representante.id, vinculo=Vinculo.REPRESENTANTE,
            mensagem="DADO FICTICIO - representacao verificada", categoria=Categoria.SED04,
            ano_letivo=None, chave_idempotencia="recebimento-representado")
        primeiro = repo.criar_solicitacao(entrada)
        repo.criar_solicitacao(entrada)
        with self.db.session() as session:
            eventos = list(session.scalars(select(Evento).where(
                Evento.tipo == "solicitacao_recebida", Evento.protocolo == primeiro.dados.protocolo
            ).order_by(Evento.id)))
            self.assertEqual([e.ator_id for e in eventos], [representante.id, representante.id])
            self.assertEqual([e.detalhes["reenvio"] for e in eventos], [False, True])
        self.assertEqual(primeiro.dados.titular_id, self.a.id)

    def test_sessao_sobrevive_reabertura_e_logout_revoga_token(self):
        token, _, _ = self.entrar()
        outra = Database(self.db.path)
        try:
            self.assertEqual(auth.autenticar(outra, token).id, self.a.id)
            auth.sair(outra, token)
            with self.assertRaises(auth.AcessoRecusado):
                auth.autenticar(self.db, token)
        finally:
            outra.close()

    def test_expiracao_inatividade_e_revogacao_de_perfil_sao_verificadas_no_servidor(self):
        instante = utc_now()
        token, _, _ = self.entrar(agora=lambda: instante)
        with self.assertRaises(auth.AcessoRecusado):
            auth.autenticar(self.db, token, agora=lambda: instante + timedelta(hours=9))
        with self.db.transaction() as session:
            session.get(Usuario, self.a.id).ativo = False
        with self.assertRaises(auth.AcessoRecusado):
            auth.autenticar(self.db, token)
        with self.db.transaction() as session:
            session.get(Usuario, self.a.id).ativo = True
            session.execute(delete(PapelUsuario).where(PapelUsuario.usuario_id == self.a.id))
        with self.assertRaises(auth.AcessoRecusado):
            auth.autenticar(self.db, token)

    def test_troca_de_senha_invalida_sessoes_anteriores(self):
        token, _, _ = self.entrar()
        auth.provisionar(self.db, self.a.id, self.a.nome, self.a.perfis, SENHA_TESTE + "-nova")
        with self.assertRaises(auth.AcessoRecusado):
            auth.autenticar(self.db, token)

    def test_tentativas_falhas_persistem_e_expiram_sem_expor_conta(self):
        instante = utc_now()
        for _ in range(8):
            with self.assertRaises(auth.AcessoRecusado) as erro:
                auth.entrar(self.db, "conta-inexistente", SENHA_TESTE, "origem", agora=lambda: instante)
            self.assertEqual(erro.exception.status, 401)
        with self.assertRaises(auth.AcessoRecusado) as erro:
            auth.entrar(self.db, self.a.id, SENHA_TESTE, "origem", agora=lambda: instante)
        self.assertEqual(erro.exception.status, 429)
        token, _, _ = auth.entrar(self.db, self.a.id, SENHA_TESTE, "origem",
                                  agora=lambda: instante + timedelta(minutes=16))
        self.assertTrue(token)

    def test_login_proprio_nao_zera_orcamento_de_palpite_contra_terceiro(self):
        for _ in range(7):
            with self.assertRaises(auth.AcessoRecusado):
                auth.entrar(self.db, "outra-conta", SENHA_TESTE, "origem")
        auth.entrar(self.db, self.a.id, SENHA_TESTE, "origem")
        with self.assertRaises(auth.AcessoRecusado):
            auth.entrar(self.db, "outra-conta", SENHA_TESTE, "origem")
        with self.assertRaises(auth.AcessoRecusado) as erro:
            auth.entrar(self.db, self.a.id, SENHA_TESTE, "origem")
        self.assertEqual(erro.exception.status, 429)


class ArquivosTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "operacional.sqlite3")
        self.db.migrate()
        self.a = preparar(self.db)
        self.p = pedido(self.db, self.a)
        self.files = ArquivosPrivados(Path(self.tmp.name) / "privado")
        self.dados = (FIXTURES / "QA-ENT-03_pdf_textual.pdf").read_bytes()
        self.sha = hashlib.sha256(self.dados).hexdigest()

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def guardar(self, chave="reenvio-1", pessoa=None):
        return guardar_anexo(self.db, self.files, pessoa or self.a, self.p.protocolo,
                              "original.pdf", FormatoEntrada.PDF_TEXTUAL, self.dados, self.sha, chave)

    def test_reenvios_concorrentes_nao_duplicam_original_ou_metadados(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            resultados = list(pool.map(lambda _: self.guardar(), range(3)))
        self.assertEqual(len({r[0].id for r in resultados}), 1)
        self.assertEqual(sum(not r[1] for r in resultados), 1)
        with self.db.session() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Anexo)), 1)
        self.assertEqual(self.files.ler(resultados[0][0]), self.dados)
        self.assertEqual(len(list((self.files.raiz / "anexos").iterdir())), 1)

    def test_b_nao_acessa_pedido_ou_adiciona_anexo_de_a_e_gestor_nao_le_originais(self):
        b = preparar(self.db, "QA-ATOR-B")
        gestor = preparar(self.db, "QA-ATOR-G", Perfil.GESTOR)
        for pessoa in (b, gestor):
            with self.assertRaises(auth.AcessoRecusado):
                self.guardar(pessoa=pessoa)
            with self.db.session() as session, self.assertRaises(auth.AcessoRecusado):
                autorizar_solicitacao(session, pessoa, self.p.protocolo)

    def test_vinculo_revogado_bloqueia_pedido_mesmo_com_sessao_valida(self):
        from app.persistence.models import VinculoUsuario
        with self.db.transaction() as session:
            session.get(VinculoUsuario, (self.a.id, self.a.id, Vinculo.ESTUDANTE_MAIOR)).ativo = False
        with self.assertRaises(auth.AcessoRecusado):
            self.guardar()

    def test_multiperfil_nao_transforma_revisor_em_titular_de_outro_pedido(self):
        b = preparar(self.db, "QA-ATOR-B")
        with self.db.transaction() as session:
            session.add(PapelUsuario(usuario_id=b.id, perfil=Perfil.REVISOR_INDIVIDUAL))
        with self.db.session() as session:
            self.assertEqual(autorizar_solicitacao(session, b, self.p.protocolo).protocolo, self.p.protocolo)
            with self.assertRaises(auth.AcessoRecusado):
                autorizar_solicitacao(session, b, self.p.protocolo, permitir_revisor=False)

    def test_original_imutavel_e_tamper_detectado_no_download(self):
        anexo, _ = self.guardar()
        with self.assertRaises(FileExistsError):
            self.files.gravar(anexo.id, b"outro")
        self.files.caminho_anexo(anexo.id).write_bytes(b"alteracao simulada")
        with self.assertRaises(ArquivoInvalido):
            self.files.ler(anexo)

    def test_hash_formato_tamanho_e_nome_sao_validados_antes_de_gravar(self):
        for nome, formato, dados, sha in (
            ("../fora.pdf", FormatoEntrada.PDF_TEXTUAL, self.dados, self.sha),
            ("ok.pdf", FormatoEntrada.PDF_TEXTUAL, self.dados, "0" * 64),
            ("ok.pdf", FormatoEntrada.JSON, self.dados, self.sha),
            ("ok.pdf", FormatoEntrada.PDF_TEXTUAL, b"", hashlib.sha256(b"").hexdigest()),
            ("ok.pdf", FormatoEntrada.PDF_TEXTUAL, b"x" * (LIMITE_BYTES + 1), "0" * 64),
        ):
            with self.subTest(nome=nome, formato=formato), self.assertRaises(ArquivoInvalido):
                validar_arquivo(nome, formato, dados, sha)
        self.assertFalse(self.files.raiz.exists())

    def test_tipos_originais_ficticios_e_malformados(self):
        for arquivo, formato in (
            ("QA-ENT-01_texto_digitado.txt", FormatoEntrada.TEXTO),
            ("QA-ENT-02_audio_sintetico.wav", FormatoEntrada.AUDIO),
            ("QA-ENT-04_pdf_digitalizado_legivel.pdf", FormatoEntrada.PDF_DIGITALIZADO),
            ("QA-ENT-05_documento.docx", FormatoEntrada.DOCX),
            ("QA-ENT-06_entrada_estruturada.json", FormatoEntrada.JSON),
            ("QA-ENT-07_planilha.xlsx", FormatoEntrada.XLSX),
            ("QA-ENT-08_registros.csv", FormatoEntrada.CSV),
        ):
            dados = (FIXTURES / arquivo).read_bytes()
            with self.subTest(arquivo=arquivo):
                self.assertTrue(validar_arquivo(arquivo, formato, dados, hashlib.sha256(dados).hexdigest()))
        for nome, formato, dados in (
            ("a.json", FormatoEntrada.JSON, b'{"a":1,"a":2}'),
            ("a.json", FormatoEntrada.JSON, b'{"a":NaN}'),
            ("a.csv", FormatoEntrada.CSV, b'a,b\n1,2,3'),
            ("a.pdf", FormatoEntrada.PDF_TEXTUAL, b'%PDF-1.4\n%%EOF'),
        ):
            with self.subTest(nome=nome), self.assertRaises(ArquivoInvalido):
                validar_arquivo(nome, formato, dados, hashlib.sha256(dados).hexdigest())

    def test_zip_com_travessia_e_recusado_e_root_publica_e_recusada(self):
        with BytesIO() as buffer:
            with zipfile.ZipFile(buffer, "w") as pacote:
                pacote.writestr("../fora", "nao extrair")
            dados = buffer.getvalue()
        with self.assertRaises(ArquivoInvalido):
            validar_arquivo("a.docx", FormatoEntrada.DOCX, dados, hashlib.sha256(dados).hexdigest())
        with self.assertRaises(ArquivoInvalido):
            ArquivosPrivados(ROOT / "app/static/anexos")

    def test_zip_deflate_corrompido_e_xml_entidade_geram_recusa_controlada(self):
        for xml, corromper in ((b"<workbook/>", True), (b'<!DOCTYPE a [<!ENTITY x "a">]><workbook/>', False)):
            with BytesIO() as buffer:
                with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as pacote:
                    pacote.writestr("xl/workbook.xml", xml)
                    pacote.writestr("[Content_Types].xml", "<Types/>")
                dados = bytearray(buffer.getvalue())
            if corromper:
                comeco = 30 + len("xl/workbook.xml")
                dados[comeco:comeco+4] = b"\xff" * 4
            dados = bytes(dados)
            with self.assertRaises(ArquivoInvalido):
                validar_arquivo("a.xlsx", FormatoEntrada.XLSX, dados, hashlib.sha256(dados).hexdigest())


class CriacaoDuranteRecebimentoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = create_app(Settings(database_path=Path(tmp.name) / "operacional.sqlite3",
                                       private_path=Path(tmp.name) / "privado"))
        self.db = self.app.state.operational_database
        self.addCleanup(self.db.close)
        self.db.migrate()
        self.a = preparar(self.db)
        with self.db.transaction() as session:
            session.add(PapelUsuario(usuario_id=self.a.id, perfil=Perfil.GESTOR))
        self.token, _, _ = auth.entrar(self.db, self.a.id, SENHA_TESTE, "cliente-ficticio")
        self.entrada = dict(titular_id=self.a.id, solicitante_id=self.a.id, vinculo="estudante_maior",
                            mensagem="DADO FICTICIO - corpo recebido em partes", categoria="SED04",
                            ano_letivo=None, chave_idempotencia=str(uuid4()))

    async def criar(self, ao_receber=None):
        """A primeira leitura ocorre depois da autenticacao da dependencia."""
        mensagens, recebido = [], False

        async def receive():
            nonlocal recebido
            if not recebido:
                recebido = True
                if ao_receber is not None:
                    ao_receber()
                return {"type": "http.request", "body": json.dumps(self.entrada).encode(), "more_body": False}
            await asyncio.Future()

        async def send(mensagem):
            mensagens.append(mensagem)

        scope = dict(type="http", asgi={"version": "3.0", "spec_version": "2.3"}, http_version="1.1",
                     method="POST", scheme="http", path="/api/v1/solicitacoes", raw_path=b"/api/v1/solicitacoes",
                     root_path="", query_string=b"", server=("teste", 80), client=("127.0.0.1", 1234),
                     headers=[(b"content-type", b"application/json"),
                              (b"authorization", ("Bearer " + self.token).encode())])
        await asyncio.wait_for(self.app(scope, receive, send), timeout=5)
        inicio = next(m for m in mensagens if m["type"] == "http.response.start")
        corpo = b"".join(m.get("body", b"") for m in mensagens if m["type"] == "http.response.body")
        return inicio["status"], json.loads(corpo)

    def totais(self):
        with self.db.session() as session:
            return tuple(session.scalar(select(func.count()).select_from(modelo))
                         for modelo in (Solicitacao, Idempotencia, Evento))

    async def test_perfil_revogado_durante_corpo_bloqueia_criacao_e_replay(self):
        def revogar():
            with self.db.transaction() as session:
                session.execute(delete(PapelUsuario).where(PapelUsuario.usuario_id == self.a.id,
                                                            PapelUsuario.perfil == Perfil.CIDADAO))

        status, _ = await self.criar()
        self.assertEqual(status, 200)
        antes = self.totais()
        status, _ = await self.criar(revogar)
        self.assertEqual(status, 403)
        self.assertEqual(self.totais(), antes, "Replay recusado nao registra recebimento.")
        with self.db.transaction() as session:
            session.add(PapelUsuario(usuario_id=self.a.id, perfil=Perfil.CIDADAO))
        self.entrada["chave_idempotencia"] = str(uuid4())
        status, _ = await self.criar(revogar)
        self.assertEqual(status, 403)
        self.assertEqual(self.totais(), antes)

    async def test_logout_durante_corpo_bloqueia_criacao(self):
        antes = self.totais()
        status, _ = await self.criar(lambda: auth.sair(self.db, self.token))
        self.assertEqual(status, 401)
        self.assertEqual(self.totais(), antes)

    async def test_expiracao_durante_corpo_bloqueia_criacao(self):
        def expirar():
            with self.db.transaction() as session:
                row = session.get(SessaoAutenticada, hashlib.sha256(self.token.encode()).hexdigest())
                row.criada_em = utc_now() - timedelta(hours=1)
                row.expira_em = utc_now() - timedelta(seconds=1)

        antes = self.totais()
        status, _ = await self.criar(expirar)
        self.assertEqual(status, 401)
        self.assertEqual(self.totais(), antes)

    async def test_representante_desativado_durante_corpo_bloqueia_criacao(self):
        titular = await asyncio.to_thread(preparar, self.db, "QA-TITULAR")
        RepositorioOperacional(self.db).registrar_vinculo(titular.id, self.a.id, Vinculo.REPRESENTANTE,
                                                         verificado=True)
        self.entrada.update(titular_id=titular.id, vinculo="representante")

        def desativar():
            with self.db.transaction() as session:
                session.get(Usuario, self.a.id).ativo = False

        antes = self.totais()
        status, _ = await self.criar(desativar)
        self.assertEqual(status, 401)
        self.assertEqual(self.totais(), antes)

    async def test_representante_ativo_preserva_titular_reenvio_e_auditoria(self):
        titular = await asyncio.to_thread(preparar, self.db, "QA-TITULAR")
        RepositorioOperacional(self.db).registrar_vinculo(titular.id, self.a.id, Vinculo.REPRESENTANTE,
                                                         verificado=True)
        self.entrada.update(titular_id=titular.id, vinculo="representante")
        primeiro, original = await self.criar()
        segundo, replay = await self.criar()
        self.assertEqual((primeiro, segundo), (200, 200))
        self.assertEqual(original, replay)
        self.assertEqual(original["titular_id"], titular.id)
        self.assertEqual(original["solicitante_id"], self.a.id)
        with self.db.session() as session:
            eventos = list(session.scalars(select(Evento).where(
                Evento.tipo == "solicitacao_recebida", Evento.protocolo == original["protocolo"]
            ).order_by(Evento.id)))
            self.assertEqual([e.ator_id for e in eventos], [self.a.id, self.a.id])
            self.assertEqual([e.detalhes["reenvio"] for e in eventos], [False, True])


class Api06HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Database(Path(cls.tmp.name) / "operacional.sqlite3")
        cls.db.migrate()
        a = preparar(cls.db)
        preparar(cls.db, "QA-ATOR-B")
        preparar(cls.db, "QA-ATOR-R", Perfil.REVISOR_INDIVIDUAL)
        preparar(cls.db, "QA-ATOR-G", Perfil.GESTOR)
        cls.protocolo = pedido(cls.db, a).protocolo
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        cls.base = f"http://127.0.0.1:{port}"
        env = os.environ.copy()
        env.update(EDUORIENTA_APP_ENV="homologacao", EDUORIENTA_DATABASE_PATH=str(cls.db.path),
                   EDUORIENTA_PRIVATE_PATH=str(Path(cls.tmp.name) / "privado"))
        env["EDUORIENTA_CADASTRO_CHAVE_ORIGEM"] = CHAVE_ORIGEM_TESTE
        cls.log = tempfile.TemporaryFile()
        cls.process = subprocess.Popen([sys.executable, "-B", "-m", "uvicorn", "app.main:app", "--host",
                                        "127.0.0.1", "--port", str(port), "--workers", "1",
                                        "--log-level", "warning"],
                                       cwd=ROOT, env=env, stdout=cls.log, stderr=subprocess.STDOUT)
        limite = time.monotonic() + 15
        while time.monotonic() < limite:
            try:
                with urlopen(cls.base + "/health", timeout=0.5):
                    break
            except (URLError, OSError):
                if cls.process.poll() is not None:
                    break
                time.sleep(0.05)
        else:
            cls.process.terminate()
        if cls.process.poll() is not None:
            cls.log.seek(0)
            raise RuntimeError(cls.log.read().decode(errors="replace"))

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        cls.process.wait(timeout=5)
        cls.log.close()
        cls.db.close()
        prazo = time.monotonic() + 5
        while True:
            try:
                cls.tmp.cleanup()
                return
            except PermissionError as erro:
                # O arquivo pode permanecer ocupado momentaneamente no Windows.
                if getattr(erro, "winerror", None) != 32 or time.monotonic() >= prazo:
                    raise
                time.sleep(0.25)

    def chamada(self, rota, *, dados=None, token=None, metodo=None, headers=None):
        cabecalhos = dict(headers or {})
        if isinstance(dados, dict):
            cabecalhos["Content-Type"] = "application/json"
            dados = json.dumps(dados).encode()
        if token:
            cabecalhos["Authorization"] = "Bearer " + token
        pedido_http = Request(self.base + "/api/v1" + rota, data=dados, headers=cabecalhos, method=metodo)
        try:
            resposta = urlopen(pedido_http, timeout=10)
        except HTTPError as erro:
            resposta = erro
        with resposta:
            corpo = resposta.read()
            return resposta.status, corpo, resposta.headers

    def login(self, identificador):
        status, corpo, _ = self.chamada("/auth/login", dados={"usuario_id": identificador, "senha": SENHA_TESTE})
        self.assertEqual(status, 200, corpo)
        return json.loads(corpo)["access_token"]

    def test_autocadastro_permite_login_sem_conceder_vinculo_ou_perfil_privilegiado(self):
        rota = "/auth/cadastro-cidadao"
        identificador = "QA-AUTOCADASTRO"
        dados = {"usuario_id": identificador, "nome": "Cidadão fictício", "senha": SENHA_TESTE}
        self.assertEqual(self.chamada(rota, dados=dict(dados, perfil="gestor"))[0], 422)
        self.assertEqual(self.chamada(rota, dados=dict(dados, estudante_maior_verificado=True))[0], 422)
        status, corpo, cabecalhos = self.chamada(rota, dados=dados)
        self.assertEqual(status, 201, corpo)
        self.assertEqual(cabecalhos["Cache-Control"], "no-store")
        self.assertEqual(json.loads(corpo), {"id": identificador, "nome": dados["nome"], "perfis": ["cidadao"]})
        self.assertEqual(self.chamada(rota, dados=dict(dados, senha=SENHA_TESTE + "-nova"))[0], 409)
        self.assertEqual(self.chamada(rota, dados=dict(dados, usuario_id="QA-ATOR-G"))[0], 409)
        cidadao = self.login(identificador)
        self.assertEqual(self.chamada(f"/solicitacoes/{self.protocolo}", token=cidadao)[0], 404)
        pedido = dict(titular_id=identificador, solicitante_id=identificador, vinculo="estudante_maior",
                      categoria="SED04", ano_letivo=None, mensagem="Pedido fictício sem vínculo.",
                      chave_idempotencia=str(uuid4()))
        self.assertEqual(self.chamada("/solicitacoes", token=cidadao, dados=pedido)[0], 404)
        with self.db.session() as session:
            self.assertIsNone(session.get(VinculoUsuario, (identificador, identificador, Vinculo.ESTUDANTE_MAIOR)))
            evento, = session.scalars(select(Evento).where(
                Evento.tipo == "cidadao_autocadastrado", Evento.ator_id == identificador,
            ))
            self.assertEqual(evento.detalhes, {})

    def test_limite_de_autocadastro_nao_compartilha_as_tentativas_de_login(self):
        dados = {"usuario_id": "QA-CADASTRO-LIMITADO", "nome": "Conta de teste", "senha": SENHA_TESTE}
        chave = hashlib.sha256(b"cadastro:127.0.0.1").hexdigest()
        with self.db.transaction() as session:
            session.merge(LimiteLogin(chave=chave, falhas=auth.LIMITE_CADASTRO_ORIGEM - 1, janela_em=utc_now()))
        try:
            rota = "/auth/cadastro-cidadao"
            self.assertEqual(self.chamada(rota, dados=dict(dados, usuario_id="QA-ATOR-A"))[0], 409)
            self.assertEqual(self.chamada(rota, dados=dados)[0], 429)
            self.assertEqual(self.chamada("/auth/me", token=self.login("QA-ATOR-A"))[0], 200)
        finally:
            with self.db.transaction() as session:
                session.execute(delete(LimiteLogin).where(LimiteLogin.chave == chave))

    def test_autocadastro_distingue_origens_assinadas_e_respeita_limite_global(self):
        rota = "/auth/cadastro-cidadao"
        dados = {"usuario_id": "QA-AUTOCADASTRO-ORIGEM", "nome": "Conta de teste", "senha": SENHA_TESTE}
        origem_a, origem_b = "192.0.2.10", "192.0.2.11"
        origem_local = hashlib.sha256(b"cadastro:127.0.0.1").hexdigest()
        chave_a = hashlib.sha256(f"cadastro:{origem_a}".encode()).hexdigest()
        chave_b = hashlib.sha256(f"cadastro:{origem_b}".encode()).hexdigest()
        global_ = auth.CHAVE_CADASTRO_GLOBAL
        instante = utc_now()
        limite = auth.LIMITE_CADASTRO_ORIGEM
        with self.db.transaction() as session:
            session.merge(LimiteLogin(chave=origem_local, falhas=limite, janela_em=instante))
            session.merge(LimiteLogin(chave=chave_a, falhas=limite, janela_em=instante))
            session.merge(LimiteLogin(chave=global_, falhas=auth.LIMITE_CADASTRO_GLOBAL - 1, janela_em=instante))
        try:
            assinatura_a = cabecalhos_origem(origem_a, CHAVE_ORIGEM_TESTE)
            assinatura_b = cabecalhos_origem(origem_b, CHAVE_ORIGEM_TESTE)
            self.assertEqual(self.chamada(rota, dados=dados, headers=assinatura_a)[0], 429)
            adulterado = {**assinatura_a, CABECALHO_ORIGEM: origem_b}
            self.assertEqual(self.chamada(rota, dados=dados, headers=adulterado)[0], 429)
            self.assertEqual(self.chamada(rota, dados=dados, headers=assinatura_b)[0], 201)
            assinatura_c = cabecalhos_origem("192.0.2.12", CHAVE_ORIGEM_TESTE)
            self.assertEqual(self.chamada(rota, dados=dados, headers=assinatura_c)[0], 429)
        finally:
            with self.db.transaction() as session:
                session.execute(delete(LimiteLogin).where(
                    LimiteLogin.chave.in_([origem_local, chave_a, chave_b, global_]),
                ))

    def test_gestor_cadastra_cidadao_com_vinculo_proprio_e_auditoria(self):
        gestor = self.login("QA-ATOR-G")
        identificador = "QA-CADASTRO-CIDADAO"
        dados = {"usuario_id": identificador, "nome": "Cidadão fictício do cadastro",
                 "perfil": "cidadao", "senha": SENHA_TESTE, "estudante_maior_verificado": True}
        status, corpo, cabecalhos = self.chamada("/usuarios", token=gestor, dados=dados)
        self.assertEqual(status, 201, corpo)
        self.assertEqual(cabecalhos["Cache-Control"], "no-store")
        self.assertEqual(json.loads(corpo), {"id": identificador, "nome": dados["nome"], "perfis": ["cidadao"]})
        cidadao = self.login(identificador)
        self.assertEqual(self.chamada(
            "/usuarios", token=gestor, dados=dict(dados, senha=SENHA_TESTE + "-outra"),
        )[0], 409)
        self.assertEqual(self.chamada("/auth/me", token=cidadao)[0], 200)
        self.assertEqual(self.chamada(f"/solicitacoes/{self.protocolo}", token=cidadao)[0], 404)

        entrada = dict(titular_id=identificador, solicitante_id=identificador, vinculo="estudante_maior",
                       categoria="SED04", ano_letivo=None, mensagem="Pedido fictício em nome próprio.",
                       chave_idempotencia=str(uuid4()))
        status, corpo, _ = self.chamada("/solicitacoes", token=cidadao, dados=entrada)
        self.assertEqual(status, 200, corpo)
        self.assertEqual(json.loads(corpo)["titular_id"], identificador)
        with self.db.session() as session:
            evento, = session.scalars(select(Evento).where(
                Evento.tipo == "usuario_cadastrado", Evento.detalhes["usuario_id"].as_string() == identificador,
            ))
            self.assertEqual(evento.ator_id, "QA-ATOR-G")
            self.assertEqual(evento.detalhes, {"usuario_id": identificador, "perfil": "cidadao",
                                              "estudante_maior_verificado": True})

    def test_cadastro_respeita_perfil_sessao_e_vinculo(self):
        gestor = self.login("QA-ATOR-G")
        revisor = self.login("QA-ATOR-R")
        cidadao = self.login("QA-ATOR-A")
        identificador = "QA-CADASTRO-REVISOR"
        dados = {"usuario_id": identificador, "nome": "Revisor fictício do cadastro",
                 "perfil": "revisor_individual", "senha": SENHA_TESTE}
        self.assertEqual(self.chamada("/usuarios", dados=dados)[0], 401)
        self.assertEqual(self.chamada("/usuarios", token=cidadao, dados=dados)[0], 403)
        self.assertEqual(self.chamada("/usuarios", token=gestor, dados=dados)[0], 403)
        self.assertEqual(self.chamada("/usuarios", token=revisor, dados=dict(dados, perfil="cidadao"))[0], 403)
        self.assertEqual(self.chamada("/usuarios", token=gestor, dados=dict(dados, perfil="gestor"))[0], 422)
        self.assertEqual(self.chamada(
            "/usuarios", token=revisor, dados=dict(dados, estudante_maior_verificado=True),
        )[0], 422)
        status, corpo, _ = self.chamada("/usuarios", token=revisor, dados=dados)
        self.assertEqual(status, 201, corpo)
        self.assertEqual(json.loads(corpo)["perfis"], ["revisor_individual"])
        self.assertEqual(self.chamada("/auth/me", token=self.login(identificador))[0], 200)
        with self.db.session() as session:
            self.assertIsNone(session.get(VinculoUsuario, (identificador, identificador, Vinculo.ESTUDANTE_MAIOR)))
        self.assertEqual(self.chamada("/auth/logout", token=revisor, metodo="POST")[0], 204)
        self.assertEqual(self.chamada("/usuarios", token=revisor, dados=dados)[0], 401)

    def test_upload_download_isolamento_e_logout_reais(self):
        a, b, revisor, gestor = [self.login(id) for id in ("QA-ATOR-A", "QA-ATOR-B", "QA-ATOR-R", "QA-ATOR-G")]
        dados = (FIXTURES / "QA-ENT-03_pdf_textual.pdf").read_bytes()
        rota = f"/solicitacoes/{self.protocolo}/anexos?" + urlencode({"nome": "original.pdf", "formato": "pdf_textual"})
        headers = {"X-Content-SHA256": hashlib.sha256(dados).hexdigest(), "Idempotency-Key": str(uuid4())}
        status, corpo, _ = self.chamada(rota, dados=dados, token=a, headers=headers)
        self.assertEqual(status, 200, corpo)
        anexo = json.loads(corpo)
        self.assertNotIn("caminho", anexo)
        for credencial in (b, gestor):
            for recurso in (f"/solicitacoes/{self.protocolo}", f"/anexos/{anexo['id']}", f"/anexos/{anexo['id']}/conteudo"):
                self.assertEqual(self.chamada(recurso, token=credencial)[0], 404)
        self.assertEqual(self.chamada(f"/anexos/{anexo['id']}/conteudo")[0], 401)
        for credencial in (a, revisor):
            self.assertEqual(self.chamada(f"/anexos/{anexo['id']}/conteudo", token=credencial)[1], dados)
        self.assertEqual(self.chamada("/auth/logout", token=a, metodo="POST")[0], 204)
        self.assertEqual(self.chamada("/auth/me", token=a)[0], 401)
        self.assertEqual(self.chamada(f"/solicitacoes/{self.protocolo}/resposta", token=b)[0], 404)

    def test_criacao_usa_solicitante_da_sessao_e_reenvio_retorna_mesmo_protocolo(self):
        token = self.login("QA-ATOR-A")
        dados = dict(titular_id="QA-ATOR-A", solicitante_id="QA-ATOR-A", vinculo="estudante_maior",
                     mensagem="DADO FICTICIO - pedido HTTP", categoria="SED04", ano_letivo=None,
                     chave_idempotencia=str(uuid4()))
        a = self.chamada("/solicitacoes", token=token, dados=dados)
        b = self.chamada("/solicitacoes", token=token, dados=dados)
        self.assertEqual(a[0], 200, a[1])
        self.assertEqual(json.loads(a[1])["protocolo"], json.loads(b[1])["protocolo"])
        self.assertEqual(b[2]["Idempotency-Replayed"], "true")
        with self.db.session() as session:
            receipts = list(session.scalars(select(Evento).where(
                Evento.protocolo == json.loads(a[1])["protocolo"], Evento.tipo == "solicitacao_recebida"
            ).order_by(Evento.id)))
            self.assertEqual([e.detalhes["reenvio"] for e in receipts], [False, True])
        dados["solicitante_id"] = "QA-ATOR-B"
        self.assertEqual(self.chamada("/solicitacoes", token=token, dados=dados)[0], 403)

    def test_arquivo_ruim_e_credenciais_invalidas_nao_expoem_dados_nem_impedem_novo_envio(self):
        token = self.login("QA-ATOR-A")
        rota = f"/solicitacoes/{self.protocolo}/anexos?nome=ruim.pdf&formato=pdf_textual"
        status, corpo, _ = self.chamada(rota, token=token, dados=b"nao e PDF", headers={
            "X-Content-SHA256": hashlib.sha256(b"nao e PDF").hexdigest(), "Idempotency-Key": str(uuid4())})
        self.assertEqual(status, 422, corpo)
        self.assertEqual(json.loads(corpo)["codigo"], "ARQUIVO_INVALIDO")
        status, corpo, _ = self.chamada("/auth/login", dados={"usuario_id": "inexistente", "senha": SENHA_TESTE})
        self.assertEqual(status, 401)
        self.assertNotIn(SENHA_TESTE.encode(), corpo)
        self.assertEqual(self.chamada("/auth/me", token=token)[0], 200)

    def test_cabecalho_de_idempotencia_vazio_tem_erro_de_validacao(self):
        token = self.login("QA-ATOR-A")
        dados = (FIXTURES / "QA-ENT-03_pdf_textual.pdf").read_bytes()
        status, corpo, _ = self.chamada(f"/solicitacoes/{self.protocolo}/anexos?nome=original.pdf&formato=pdf_textual",
                                       token=token, dados=dados, headers={
                                           "X-Content-SHA256": hashlib.sha256(dados).hexdigest(),
                                           "Idempotency-Key": "   "})
        self.assertEqual(status, 422, corpo)


class LimpezaApi06HTTPTests(unittest.TestCase):
    def test_repete_limpeza_apos_erro_de_compartilhamento(self):
        fixture = Mock()
        ocupado = PermissionError("Arquivo temporário ocupado")
        ocupado.winerror = 32
        fixture.tmp.cleanup.side_effect = [ocupado, None]

        with patch.object(time, "sleep") as espera:
            Api06HTTPTests.tearDownClass.__func__(fixture)

        self.assertEqual(fixture.mock_calls, [
            call.process.terminate(), call.process.wait(timeout=5), call.log.close(), call.db.close(),
            call.tmp.cleanup(), call.tmp.cleanup(),
        ])
        espera.assert_called_once_with(0.25)

    def test_falha_de_limpeza_persistente_e_reportada(self):
        fixture = Mock()
        ocupado = PermissionError("Arquivo temporário ocupado")
        ocupado.winerror = 32
        fixture.tmp.cleanup.side_effect = ocupado

        with patch.object(time, "monotonic", side_effect=[0, 0, 5]), patch.object(time, "sleep"):
            with self.assertRaises(PermissionError) as erro:
                Api06HTTPTests.tearDownClass.__func__(fixture)

        self.assertIs(erro.exception, ocupado)
        self.assertEqual(fixture.tmp.cleanup.call_count, 2)


if __name__ == "__main__":
    unittest.main()
