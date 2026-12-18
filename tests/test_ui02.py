"""UI02 (#19): tela Nova solicitacao com os originais ficticios da QA01."""

from http.client import HTTPResponse
import importlib.util
from io import BytesIO
import json
import mimetypes
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from urllib.error import HTTPError

from sqlalchemy import select

from app.contracts.v1 import AnexoV1, SolicitacaoCriarV1, SolicitacaoV1
from app.contracts.v1.enums import Categoria, FormatoEntrada, Vinculo
from app.persistence.models import Anexo, Solicitacao
from ui import solicitacao as regras
from ui.conexao import ClienteAPI, FalhaConexao

ROOT = Path(__file__).resolve().parents[1]
ORIGINAIS = ROOT / "tests" / "qa01" / "originais"
TEM_STREAMLIT = importlib.util.find_spec("streamlit") is not None

# Os sete formatos enviados como arquivo; o oitavo (texto digitado) vai no campo de mensagem.
ARQUIVOS = {
    "QA-ENT-02_audio_sintetico.wav": FormatoEntrada.AUDIO,
    "QA-ENT-03_pdf_textual.pdf": FormatoEntrada.PDF_TEXTUAL,
    "QA-ENT-04_pdf_digitalizado_legivel.pdf": FormatoEntrada.PDF_DIGITALIZADO,
    "QA-ENT-05_documento.docx": FormatoEntrada.DOCX,
    "QA-ENT-06_entrada_estruturada.json": FormatoEntrada.JSON,
    "QA-ENT-07_planilha.xlsx": FormatoEntrada.XLSX,
    "QA-ENT-08_registros.csv": FormatoEntrada.CSV,
}
CORROMPIDO = "QA-ENT-10_pdf_corrompido.pdf"


def original(nome):
    return (ORIGINAIS / nome).read_bytes()


def texto_digitado():
    return original("QA-ENT-01_texto_digitado.txt").decode("utf-8-sig")


def exemplo(nome):
    return json.loads((ROOT / "app" / "examples" / "v1" / (nome + ".json")).read_text(encoding="utf-8"))


def sem_escape(texto):
    return texto.replace("\\", "")


def confirmada_para(solicitacao, **alteracoes):
    dados = {
        **solicitacao.model_dump(), "protocolo": "LAB-EDU-0042", "situacao": "recebida", "versao": 1,
        "criada_em": "2026-12-13T10:00:00-04:00", "atualizada_em": "2026-12-13T10:00:00-04:00", **alteracoes,
    }
    return SolicitacaoV1.model_validate(dados)


class ArquivosTests(unittest.TestCase):
    def test_originais_dos_sete_formatos_de_arquivo_sao_aceitos(self):
        for nome, esperado in ARQUIVOS.items():
            with self.subTest(arquivo=nome):
                avaliado = regras.avaliar_arquivo(nome, original(nome))
                self.assertIsInstance(avaliado, regras.AnexoPreparado)
                tipo_pdf = esperado if avaliado.exige_tipo_pdf else None
                self.assertEqual(avaliado.formato(tipo_pdf), esperado)
                self.assertEqual(avaliado.tamanho_bytes, (ORIGINAIS / nome).stat().st_size)

    def test_pdfs_validos_restantes_sao_aceitos(self):
        for nome in ["QA-ENT-09_pdf_digitalizado_ilegivel.pdf", "QA-ENT-11_documento_nao_confiavel.pdf"]:
            with self.subTest(arquivo=nome):
                self.assertIsInstance(regras.avaliar_arquivo(nome, original(nome)), regras.AnexoPreparado)

    def test_pdf_corrompido_identifica_o_arquivo(self):
        avaliado = regras.avaliar_arquivo(CORROMPIDO, original(CORROMPIDO))
        self.assertIsInstance(avaliado, regras.ArquivoRecusado)
        self.assertIn("corrompido", avaliado.motivo)
        self.assertIn(CORROMPIDO, sem_escape(avaliado.mensagem()))

    def test_recusas(self):
        casos = {
            ("programa.exe", b"MZ"): "não é aceito",
            ("sem_extensao", b"dados"): "não é aceito",
            ("vazio.csv", b""): "vazio",
            ("grande.csv", b"a" * (regras.LIMITE_BYTES + 1)): "10 MB",
            ("falso.pdf", b"PK\x03\x04"): "não corresponde a um PDF",
            ("falso.docx", original("QA-ENT-07_planilha.xlsx")): "não corresponde a um arquivo DOCX",
            ("quebrado.xlsx", b"PK\x03\x04quebrado"): "corrompido",
            ("ruim.json", b"{chave: 1"): "malformado",
            ("latin1.csv", "ação".encode("latin-1")): "UTF-8",
            ("vazio2.csv", b"\n,\n"): "não contém registros",
            ("audio.wav", original("QA-ENT-03_pdf_textual.pdf")): "WAV",
            ("audio.mp3", b"texto"): "MP3",
            ("audio.m4a", b"texto qualquer"): "M4A",
        }
        for (nome, conteudo), trecho in casos.items():
            with self.subTest(arquivo=nome):
                avaliado = regras.avaliar_arquivo(nome, conteudo)
                self.assertIsInstance(avaliado, regras.ArquivoRecusado)
                self.assertIn(trecho, avaliado.motivo)

    def test_limite_exato_e_caminho_no_nome(self):
        self.assertIsInstance(regras.avaliar_arquivo("limite.csv", b"a" * regras.LIMITE_BYTES), regras.AnexoPreparado)
        self.assertEqual(regras.avaliar_arquivo("C:\\pasta\\..\\x.csv", b"a,b").nome, "x.csv")

    def test_pdf_exige_tipo_escolhido(self):
        pdf = regras.avaliar_arquivo("QA-ENT-03_pdf_textual.pdf", original("QA-ENT-03_pdf_textual.pdf"))
        anexos, erros = regras.preparar_anexos([(pdf, None)])
        self.assertEqual(anexos, [])
        self.assertIn("QA-ENT-03_pdf_textual.pdf", sem_escape(erros[0]))
        anexos, erros = regras.preparar_anexos([(pdf, FormatoEntrada.PDF_DIGITALIZADO)])
        self.assertEqual((anexos[0].formato, erros), (FormatoEntrada.PDF_DIGITALIZADO, []))

    def test_markdown_do_nome_e_neutralizado(self):
        self.assertEqual(regras.texto_seguro("**a**[b](c)"), r"\*\*a\*\*\[b\]\(c\)")


class SolicitacaoTests(unittest.TestCase):
    campos = dict(
        titular_id="EST-TESTE-001", solicitante_id="QA-ATOR-A", vinculo=Vinculo.RESPONSAVEL_LEGAL,
        mensagem="DADO FICTÍCIO — SEM VALIDADE. Solicito conferência dos documentos para matrícula no ciclo 2027.",
        categoria=Categoria.SED10, ano_letivo=2027, chave_idempotencia="QA-REC-A",
    )

    def test_campos_da_tela_reproduzem_o_exemplo_do_contrato(self):
        solicitacao, erros = regras.montar_solicitacao(**self.campos)
        self.assertEqual(erros, [])
        self.assertEqual(solicitacao.model_dump(mode="json"), exemplo("solicitacao_criar"))

    def test_sed10_inicia_a_lista_e_todas_as_categorias_tem_rotulo(self):
        self.assertEqual(list(regras.ROTULO_CATEGORIA)[0], Categoria.SED10)
        self.assertEqual(set(regras.ROTULO_CATEGORIA), set(Categoria))
        self.assertEqual(set(regras.ROTULO_VINCULO), set(Vinculo))
        self.assertEqual(set(regras.ROTULO_FORMATO), set(FormatoEntrada))

    def test_campos_obrigatorios(self):
        solicitacao, erros = regras.montar_solicitacao(
            titular_id=" ", solicitante_id="QA-ATOR-A", vinculo=None, mensagem="",
            categoria=Categoria.SED10, ano_letivo=None, chave_idempotencia="k",
        )
        self.assertIsNone(solicitacao)
        self.assertEqual(len(erros), 4)

    def test_ano_opcional_fora_dos_servicos_de_matricula(self):
        campos = {**self.campos, "categoria": Categoria.NAO_CLASSIFICADA, "ano_letivo": None}
        self.assertEqual(regras.montar_solicitacao(**campos)[1], [])

    def test_registro_pendente_nao_gera_protocolo(self):
        solicitacao = SolicitacaoCriarV1.model_validate(exemplo("solicitacao_criar"))
        with self.assertRaises(regras.RegistroIndisponivel):
            regras.criar_registro(None, None).registrar(solicitacao, [])

    def test_protocolo_so_com_resposta_correspondente(self):
        solicitacao = SolicitacaoCriarV1.model_validate(exemplo("solicitacao_criar"))
        self.assertEqual(regras.confirmar_registro(solicitacao, confirmada_para(solicitacao)).protocolo, "LAB-EDU-0042")
        with self.assertRaises(ValueError):
            regras.confirmar_registro(solicitacao, confirmada_para(solicitacao, chave_idempotencia="outra"))
        with self.assertRaises(ValueError):
            regras.confirmar_registro(solicitacao, {"protocolo": "LAB-EDU-0042"})

    def test_chaves_de_idempotencia_sao_unicas(self):
        self.assertNotEqual(regras.nova_chave_idempotencia(), regras.nova_chave_idempotencia())


def roteiro_tela():
    from ui.tela_solicitacao import pagina_nova_solicitacao

    pagina_nova_solicitacao()


class RegistroFalso:
    def __init__(self, resultado=None, erro=None):
        self.resultado, self.erro, self.chamadas = resultado, erro, []

    def registrar(self, solicitacao, anexos, *, anterior=None, confirmar_remocao=False):
        self.chamadas.append((solicitacao, anexos))
        if self.erro:
            raise self.erro
        resultado = self.resultado(solicitacao) if callable(self.resultado) else self.resultado
        return regras.ProgressoRegistro(regras.confirmar_registro(solicitacao, resultado))


def resposta_truncada(status: int) -> HTTPResponse:
    class Conexao:
        def makefile(self, modo):
            return BytesIO(f"HTTP/1.1 {status} Teste\r\nContent-Length: 50\r\n\r\nabc123".encode("ascii"))

    resposta = HTTPResponse(Conexao())
    resposta.begin()
    return resposta


class RespostaTruncadaTests(unittest.TestCase):
    def test_corpo_de_erro_truncado_preserva_o_status_http(self):
        erro = HTTPError("http://127.0.0.1:9/health", 503, "Teste", {}, resposta_truncada(503))
        cliente = ClienteAPI("http://127.0.0.1:9", 1, abrir=mock.Mock(side_effect=erro))
        with self.assertRaises(FalhaConexao) as falha:
            cliente.estado()
        self.assertEqual(falha.exception.status_http, 503)


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class TelaNovaSolicitacaoTests(unittest.TestCase):
    def abrir(self, ator="QA-ATOR-A"):
        from streamlit.testing.v1 import AppTest

        from ui.config import UISettings
        from ui.sessao import PERFIS_DEMO

        app = AppTest.from_function(roteiro_tela, default_timeout=20)
        app.session_state["usuario"] = next(item for item in PERFIS_DEMO if item.id == ator)
        app.session_state["_config"] = UISettings(app_env="local", perfis_demo=True, api_url="http://127.0.0.1:9")
        return app.run()

    def preencher(self, app):
        app.radio(key="sol_vinculo").set_value(Vinculo.RESPONSAVEL_LEGAL)
        app.text_input(key="sol_titular").input("EST-TESTE-001")
        app.text_area(key="sol_mensagem").input(texto_digitado())
        return app.run()

    @staticmethod
    def anexar(app, nomes):
        arquivos = [(nome, original(nome), mimetypes.guess_type(nome)[0] or "application/octet-stream") for nome in nomes]
        app.file_uploader(key="sol_arquivos").set_value(arquivos)
        return app.run()

    @staticmethod
    def tipos_pdf(app):
        for radio in app.radio:
            if radio.label.startswith("Tipo do PDF"):
                nome = sem_escape(radio.label)
                radio.set_value(FormatoEntrada.PDF_TEXTUAL if "textual" in nome else FormatoEntrada.PDF_DIGITALIZADO)
        return app.run()

    @staticmethod
    def registrar(app):
        return next(item for item in app.button if item.label == "Registrar solicitação").click().run()

    @staticmethod
    def textos(grupo):
        return sem_escape(" ".join(str(item.value) for item in grupo))

    def campos_preservados(self, app):
        self.assertEqual(app.text_input(key="sol_titular").value, "EST-TESTE-001")
        self.assertEqual(app.text_area(key="sol_mensagem").value, texto_digitado())
        self.assertEqual(app.radio(key="sol_vinculo").value, Vinculo.RESPONSAVEL_LEGAL)

    def test_tela_inicia_no_sed10_e_mostra_formatos_e_limite(self):
        app = self.abrir()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Nova solicitação")
        self.assertEqual(app.selectbox(key="sol_categoria").value, Categoria.SED10)
        self.assertEqual(app.selectbox(key="sol_ano_obrigatorio").value, 2027)
        tabela = self.textos(app.markdown)
        for nome, _ in regras.FORMATOS_ACEITOS:
            self.assertIn(nome, tabela)
        legendas = self.textos(app.caption)
        self.assertIn("Limite de 10 MB por arquivo", legendas)
        self.assertIn("WAV PCM de até 10 minutos (8 a 48 kHz, 1 ou 2 canais)", legendas)
        self.assertIn("MP3 e M4A são aceitos como anexos para conferência humana", legendas)

    def test_oito_formatos_geram_previa_local_sem_protocolo(self):
        app = self.tipos_pdf(self.anexar(self.preencher(self.abrir()), list(ARQUIVOS)))
        self.assertEqual(self.textos(app.error), "")
        app = self.registrar(app)
        self.assertFalse(app.exception)
        self.assertIn("Teste local", self.textos(app.warning))
        self.assertIn("Perfil fictício de demonstração", self.textos(app.info))
        self.assertEqual(len(app.success), 0)
        self.assertNotIn("LAB-EDU", self.textos(app.markdown))
        enviado = json.loads(app.json[0].value)
        self.assertEqual(enviado["solicitacao"]["mensagem"], texto_digitado().strip())
        self.assertEqual(enviado["solicitacao"]["categoria"], "SED10")
        self.assertEqual({item["nome_original"]: item["formato"] for item in enviado["anexos"]},
                         {nome: formato.value for nome, formato in ARQUIVOS.items()})
        self.campos_preservados(app)

    def test_repeticao_reusa_a_chave_de_idempotencia(self):
        app = self.registrar(self.preencher(self.abrir()))
        primeira = json.loads(app.json[0].value)["solicitacao"]["chave_idempotencia"]
        app = self.registrar(app)
        self.assertEqual(json.loads(app.json[0].value)["solicitacao"]["chave_idempotencia"], primeira)

    def test_arquivo_corrompido_e_identificado_e_recuperado(self):
        app = self.anexar(self.preencher(self.abrir()), [CORROMPIDO, "QA-ENT-03_pdf_textual.pdf"])
        self.assertIn(CORROMPIDO, self.textos(app.error))
        self.campos_preservados(app)
        app = self.registrar(app)
        self.assertIn(f"Remova o arquivo recusado «{CORROMPIDO}»", self.textos(app.error))
        self.assertIn("Indique se o PDF «QA-ENT-03_pdf_textual.pdf»", self.textos(app.error))
        self.assertEqual(len(app.json), 0)
        self.campos_preservados(app)
        # A pessoa remove o arquivo com falha e mantem o valido.
        app = self.tipos_pdf(self.anexar(app, ["QA-ENT-03_pdf_textual.pdf"]))
        self.assertEqual(self.textos(app.error), "")
        app = self.registrar(app)
        anexos = json.loads(app.json[0].value)["anexos"]
        self.assertEqual([(item["nome_original"], item["formato"]) for item in anexos],
                         [("QA-ENT-03_pdf_textual.pdf", "pdf_textual")])
        self.campos_preservados(app)

    def test_campos_obrigatorios_sem_perder_o_preenchido(self):
        app = self.abrir()
        app.text_input(key="sol_titular").input("EST-TESTE-001")
        app = self.registrar(app.run())
        erros = self.textos(app.error)
        self.assertIn("vínculo", erros)
        self.assertIn("Descreva o seu pedido", erros)
        self.assertEqual(app.text_input(key="sol_titular").value, "EST-TESTE-001")

    def test_protocolo_aparece_somente_apos_confirmacao_da_api(self):
        falso = RegistroFalso(resultado=confirmada_para)
        with mock.patch.object(regras, "criar_registro", return_value=falso):
            app = self.registrar(self.anexar(self.preencher(self.abrir()), ["QA-ENT-06_entrada_estruturada.json"]))
        self.assertFalse(app.exception)
        self.assertIn("Protocolo **LAB-EDU-0042**", self.textos(app.success))
        solicitacao, anexos = falso.chamadas[0]
        self.assertEqual(solicitacao.solicitante_id, "QA-ATOR-A")
        self.assertEqual(anexos[0].conteudo, original("QA-ENT-06_entrada_estruturada.json"))
        self.assertFalse(app.text_input)
        next(item for item in app.button if item.label == "Abrir outra solicitação").click().run()
        self.assertEqual(app.text_input(key="sol_titular").value, "")
        self.assertNotEqual(app.session_state["sol_chave"], solicitacao.chave_idempotencia)

    def test_falhas_da_api_nao_mostram_protocolo_e_preservam_campos(self):
        casos = {
            "conexao": RegistroFalso(erro=FalhaConexao("Não foi possível conectar à API.")),
            "resposta_divergente": RegistroFalso(
                resultado=lambda solicitacao: confirmada_para(solicitacao, titular_id="EST-TESTE-999")),
            "resposta_invalida": RegistroFalso(resultado={"protocolo": "LAB-EDU-0042"}),
        }
        for caso, falso in casos.items():
            with self.subTest(caso=caso), mock.patch.object(regras, "criar_registro", return_value=falso):
                app = self.registrar(self.preencher(self.abrir()))
                self.assertFalse(app.exception)
                self.assertEqual(len(app.success), 0)
                self.assertIn("continuam preenchidos", self.textos(app.error))
                self.campos_preservados(app)

    def abrir_api(self):
        from streamlit.testing.v1 import AppTest

        from app.core.config import Settings
        from app.main import create_app
        from app.persistence.repository import RepositorioOperacional
        from tests.test_api06 import SENHA_TESTE, preparar
        from tests.test_audit_http import servir
        from ui.config import UISettings
        from ui.conexao import ClienteAPI
        from ui.sessao import entrar_api

        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        api = create_app(Settings(database_path=Path(pasta.name) / "pedidos.sqlite3", private_path=Path(pasta.name) / "privado"))
        db = api.state.operational_database
        self.addCleanup(db.close)
        db.migrate()
        preparar(db)
        preparar(db, "QA-ATOR-B")
        preparar(db, "EST-TESTE-001")
        RepositorioOperacional(db).registrar_vinculo(
            "EST-TESTE-001", "QA-ATOR-A", Vinculo.RESPONSAVEL_LEGAL, verificado=True,
        )
        cliente = ClienteAPI(servir(self, api), 5)
        estado = {}
        entrar_api(estado, cliente, "QA-ATOR-A", SENHA_TESTE)
        app = AppTest.from_function(roteiro_tela, default_timeout=20)
        for chave, valor in estado.items():
            app.session_state[chave] = valor
        app.session_state["_config"] = UISettings(api_url=cliente.base_url)
        return self.preencher(app.run()), api, db, cliente

    def test_login_real_envia_sete_originais_e_reenvia_sem_duplicar(self):
        from tests.test_api06 import SENHA_TESTE

        app, api, db, cliente = self.abrir_api()
        app = self.tipos_pdf(self.anexar(app, list(ARQUIVOS)))
        chave_pedido = app.session_state["sol_chave"]
        envio = ClienteAPI.enviar_anexo

        def enviar_com_resposta_perdida(cliente, protocolo, anexo, *, token):
            resultado = envio(cliente, protocolo, anexo, token=token)
            if anexo.formato == FormatoEntrada.PDF_TEXTUAL:
                raise FalhaConexao("A confirmação do envio não chegou.")
            return resultado

        with mock.patch.object(ClienteAPI, "enviar_anexo", enviar_com_resposta_perdida):
            app = self.registrar(app)
        self.assertFalse(app.exception)
        self.assertFalse(app.success)
        self.assertIn("Envio de «QA-ENT-03_pdf_textual.pdf» sem confirmação", self.textos(app.warning))
        self.campos_preservados(app)
        self.assertEqual(chave_pedido, app.session_state["sol_chave"])
        progresso = app.session_state["sol_parcial"]
        protocolo = progresso.solicitacao.protocolo
        self.assertEqual([item.nome_original for item in progresso.recebidos], ["QA-ENT-02_audio_sintetico.wav"])
        app = self.registrar(app)
        self.assertFalse(app.exception)
        self.assertIn(f"Protocolo **{protocolo}**", self.textos(app.success))
        with db.session() as session:
            self.assertEqual(list(session.scalars(select(Solicitacao.protocolo))), [protocolo])
            salvos = [AnexoV1.model_validate(item.payload) for item in session.scalars(select(Anexo))]
        self.assertEqual(len(salvos), len(ARQUIVOS))
        token_b = cliente.entrar("QA-ATOR-B", SENHA_TESTE).access_token
        for item in salvos:
            self.assertEqual(item.protocolo, protocolo)
            self.assertEqual(item.formato, ARQUIVOS[item.nome_original])
            self.assertEqual(api.state.private_files.ler(item), original(item.nome_original))
            with self.assertRaises(FalhaConexao) as outra_pessoa:
                cliente.obter_json(f"/api/v1/anexos/{item.id}", token=token_b)
            self.assertEqual(outra_pessoa.exception.status_http, 404)

    def test_remover_arquivo_apos_falha_antes_da_gravacao_exige_confirmacao(self):
        nome = "QA-ENT-06_entrada_estruturada.json"
        app, _, db, _ = self.abrir_api()
        app = self.anexar(app, [nome])
        with mock.patch.object(ClienteAPI, "enviar_anexo", side_effect=FalhaConexao("Conexão interrompida.")):
            app = self.registrar(app)
        progresso = app.session_state["sol_parcial"]
        self.assertEqual(progresso.pendentes[0][0], nome)
        self.assertFalse(progresso.recebidos)
        self.campos_preservados(app)

        app.file_uploader(key="sol_arquivos").set_value([]).run()
        enviar = next(item for item in app.button if item.label == "Registrar solicitação")
        self.assertTrue(enviar.disabled)
        self.assertFalse(app.success)
        next(item for item in app.button if item.label == "Concluir com a seleção atual").click().run()
        self.assertFalse(app.exception)
        self.assertIn(progresso.solicitacao.protocolo, self.textos(app.success))
        self.assertIn(f"sem confirmação para {nome}", self.textos(app.info))
        self.assertNotIn("Arquivos com recebimento confirmado", self.textos(app.caption))
        with db.session() as session:
            self.assertEqual(list(session.scalars(select(Solicitacao.protocolo))), [progresso.solicitacao.protocolo])
            self.assertFalse(list(session.scalars(select(Anexo))))

    def test_substituicao_confirma_somente_o_arquivo_recebido(self):
        original_pendente = "QA-ENT-06_entrada_estruturada.json"
        substituto = "QA-ENT-08_registros.csv"
        app, _, db, _ = self.abrir_api()
        app = self.anexar(app, [original_pendente])
        with mock.patch.object(ClienteAPI, "enviar_anexo", side_effect=FalhaConexao("Conexão interrompida.")):
            app = self.registrar(app)
        protocolo = app.session_state["sol_parcial"].solicitacao.protocolo
        app = self.anexar(app, [substituto])
        next(item for item in app.button if item.label == "Concluir com a seleção atual").click().run()
        self.assertFalse(app.exception)
        self.assertIn(protocolo, self.textos(app.success))
        self.assertIn(f"sem confirmação para {original_pendente}", self.textos(app.info))
        confirmada = app.session_state["ui02_confirmada"]
        self.assertEqual([item.nome_original for item in confirmada.recebidos], [substituto])
        with db.session() as session:
            salvos = [AnexoV1.model_validate(payload) for payload in session.scalars(select(Anexo.payload))]
        self.assertEqual([(item.protocolo, item.nome_original) for item in salvos], [(protocolo, substituto)])

    def test_nova_solicitacao_com_falha_oculta_a_confirmacao_anterior(self):
        app, _, db, _ = self.abrir_api()
        app = self.registrar(app)
        primeira = app.session_state["ui02_confirmada"].solicitacao.protocolo
        self.assertIn("Solicitação de texto, sem anexos", self.textos(app.caption))
        self.assertNotIn("Arquivos com recebimento confirmado", self.textos(app.caption))
        self.assertFalse(app.text_area)
        next(item for item in app.button if item.label == "Abrir outra solicitação").click().run()
        app = self.preencher(app)
        app.text_area(key="sol_mensagem").input("Segundo pedido fictício.").run()
        with mock.patch.object(ClienteAPI, "enviar_json", side_effect=FalhaConexao("Conexão interrompida.")):
            app = self.registrar(app)
        self.assertIn("continuam preenchidos", self.textos(app.error))
        self.assertNotIn(primeira, self.textos(app.success))
        self.assertFalse(app.success)
        self.assertEqual(app.text_area(key="sol_mensagem").value, "Segundo pedido fictício.")
        with db.session() as session:
            self.assertEqual(list(session.scalars(select(Solicitacao.protocolo))), [primeira])

    def test_corpo_de_upload_truncado_reenvia_o_mesmo_original(self):
        nome = "QA-ENT-06_entrada_estruturada.json"
        app, api, db, _ = self.abrir_api()
        app = self.anexar(app, [nome])
        chave_pedido = app.session_state["sol_chave"]
        chaves_anexo = []
        iniciar = ClienteAPI.__init__

        def iniciar_cliente(cliente, *args, **kwargs):
            iniciar(cliente, *args, **kwargs)
            abrir = cliente._abrir_protegido

            def abrir_com_interrupcao(pedido, **opcoes):
                resposta = abrir(pedido, **opcoes)
                if "/anexos?" in pedido.full_url:
                    chaves_anexo.append(dict(pedido.header_items())["Idempotency-key"])
                    if len(chaves_anexo) == 1:
                        resposta.close()
                        return resposta_truncada(200)
                return resposta

            cliente._abrir_protegido = abrir_com_interrupcao

        with mock.patch.object(ClienteAPI, "__init__", iniciar_cliente):
            app = self.registrar(app)
            self.assertFalse(app.exception)
            self.assertFalse(app.success)
            self.assertIn(f"Envio de «{nome}» sem confirmação", self.textos(app.warning))
            self.campos_preservados(app)
            self.assertEqual(app.session_state["sol_chave"], chave_pedido)
            progresso = app.session_state["sol_parcial"]
            self.assertEqual(progresso.pendentes[0][0], nome)
            with db.session() as session:
                self.assertEqual(len(list(session.scalars(select(Anexo.id)))), 1)
            app = self.registrar(app)

        self.assertFalse(app.exception)
        self.assertIn(progresso.solicitacao.protocolo, self.textos(app.success))
        self.assertIn("Arquivos com recebimento confirmado (1)", self.textos(app.caption))
        self.assertEqual(len(chaves_anexo), 2)
        self.assertEqual(chaves_anexo[0], chaves_anexo[1])
        with db.session() as session:
            pedidos = session.execute(select(Solicitacao.protocolo, Solicitacao.chave_idempotencia)).all()
            salvos = [AnexoV1.model_validate(payload) for payload in session.scalars(select(Anexo.payload))]
        self.assertEqual(pedidos, [(progresso.solicitacao.protocolo, chave_pedido)])
        self.assertEqual(len(salvos), 1)
        self.assertEqual(api.state.private_files.ler(salvos[0]), original(nome))

    def test_outros_perfis_nao_veem_o_formulario(self):
        app = self.abrir("QA-ATOR-R")
        self.assertIn("não está disponível", self.textos(app.error))
        self.assertEqual(len(app.text_area), 0)


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class NavegacaoCidadaoTests(unittest.TestCase):
    def test_area_do_cidadao_leva_a_nova_solicitacao(self):
        from streamlit.testing.v1 import AppTest

        ambiente = {"EDUORIENTA_APP_ENV": "local", "EDUORIENTA_UI_PERFIS_DEMO": "true",
                    "EDUORIENTA_API_URL": "http://127.0.0.1:9", "EDUORIENTA_API_TIMEOUT": "1"}
        with mock.patch.dict(os.environ, ambiente):
            app = AppTest.from_file(str(ROOT / "ui" / "streamlit_app.py"), default_timeout=20).run()
            app.radio[0].set_value("QA-ATOR-A")
            next(item for item in app.button if item.label == "Entrar com perfil fictício").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Área do cidadão")
        self.assertIn("Ir para Nova solicitação", [item.label for item in app.get("page_link")])
