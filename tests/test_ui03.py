"""UI03 (#20): Minhas solicitacoes e complemento no mesmo protocolo (caso ficticio QA-C09)."""

import csv
from datetime import datetime
from hashlib import sha256
import importlib.util
import json
import mimetypes
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from app.contracts.v1 import RespostaPublicaV1
from app.contracts.v1.enums import FormatoEntrada, Situacao
from ui import acompanhamento as acp
from ui import solicitacao as regras
from ui.conexao import ClienteAPI, FalhaConexao
from ui.config import UISettings
from ui.sessao import PERFIS_DEMO, Usuario

ROOT = Path(__file__).resolve().parents[1]
QA01 = ROOT / "tests" / "qa01"
ILEGIVEL = "QA-ENT-09_pdf_digitalizado_ilegivel.pdf"
LEGIVEL = "QA-ENT-04_pdf_digitalizado_legivel.pdf"
CORROMPIDO = "QA-ENT-10_pdf_corrompido.pdf"
TEM_STREAMLIT = importlib.util.find_spec("streamlit") is not None
CHAVE_UPLOAD_A = "acp_comp_LAB-EDU-0001_arquivos"


def original(nome):
    return (QA01 / "originais" / nome).read_bytes()


def ler_csv(nome):
    with (QA01 / "dados" / nome).open(encoding="utf-8-sig", newline="") as arquivo:
        return list(csv.DictReader(arquivo, delimiter=";"))


def sem_escape(texto):
    return texto.replace("\\", "")


def anexo_legivel():
    preparado = regras.avaliar_arquivo(LEGIVEL, original(LEGIVEL))
    anexos, erros = regras.preparar_anexos([(preparado, FormatoEntrada.PDF_DIGITALIZADO)])
    assert not erros
    return anexos


def envio(nome, conteudo, formato=None):
    preparado = regras.avaliar_arquivo(nome, conteudo)
    anexos, erros = regras.preparar_anexos([(preparado, formato)])
    assert not erros
    return anexos


class CasosQA01Tests(unittest.TestCase):
    def test_casos_correspondem_aos_dados_da_qa01_antes_do_complemento(self):
        corte = datetime.fromisoformat(acp.CORTE_SIMULACAO)
        envios = [linha for linha in ler_csv("envios_gabarito.csv") if datetime.fromisoformat(linha["aberto_em"]) <= corte]
        eventos = {linha["evento"] for linha in ler_csv("eventos_gabarito.csv")
                   if datetime.fromisoformat(linha["instante"]) <= corte}
        casos = {acp.REFERENCIA_QA[item.protocolo]: item for item in acp.casos_qa01()}
        self.assertEqual(set(casos), {linha["protocolo_referencia"] for linha in envios})
        for linha in envios:
            caso = casos[linha["protocolo_referencia"]]
            self.assertEqual(caso.solicitacao.solicitante_id, linha["ator"])
            self.assertEqual(caso.solicitacao.categoria, linha["servico"])
            self.assertEqual(caso.solicitacao.chave_idempotencia, linha["chave_reenvio"])
            self.assertEqual({anexo.id for anexo in caso.anexos}, {linha["entrada"]} - {""})
        referencias = {evento.referencia for caso in casos.values() for evento in caso.historico}
        self.assertEqual(referencias - {linha["envio"] for linha in envios}, eventos)
        # QA-EVT-05 (complemento recebido) ainda nao ocorreu no recorte.
        self.assertNotIn("QA-EVT-05", eventos)

    def test_anexo_inicial_de_a_e_o_original_qa_ent_09(self):
        anexo = next(item for item in acp.casos_qa01() if item.protocolo == "LAB-EDU-0001").anexos[0]
        self.assertEqual(anexo.nome_original, ILEGIVEL)
        self.assertEqual(anexo.tamanho_bytes, len(original(ILEGIVEL)))
        self.assertEqual(anexo.sha256, sha256(original(ILEGIVEL)).hexdigest())

    def test_pendencia_de_a_aponta_o_pdf_ilegivel(self):
        caso = next(item for item in acp.casos_qa01() if item.protocolo == "LAB-EDU-0001")
        self.assertEqual(caso.solicitacao.situacao, Situacao.AGUARDANDO_COMPLEMENTACAO)
        self.assertTrue(caso.aceita_complemento)
        self.assertEqual(caso.pendencias[0].anexo_id, "QA-ENT-09")
        self.assertIn("página 1", caso.pendencias[0].descricao)
        self.assertIsNone(caso.resposta_liberada)


class SimulacaoTests(unittest.TestCase):
    def setUp(self):
        self.instante = datetime.fromisoformat("2026-12-13T16:33:00-04:00")
        self.simulacao = acp.SimulacaoLocal(agora=lambda: self.instante)

    def test_cada_cidadao_ve_apenas_os_proprios_casos(self):
        self.assertEqual([item.protocolo for item in self.simulacao.listar("QA-ATOR-A")], ["LAB-EDU-0001"])
        self.assertEqual([item.protocolo for item in self.simulacao.listar("QA-ATOR-B")], ["LAB-EDU-0002"])
        self.assertEqual(self.simulacao.listar("QA-ATOR-R"), [])

    def test_complemento_mantem_protocolo_anexo_e_historico(self):
        antes = self.simulacao.listar("QA-ATOR-A")[0]
        enviados = anexo_legivel()
        depois = acp.confirmar_complemento(
            antes, self.simulacao.complementar("LAB-EDU-0001", "QA-ATOR-A", enviados, "CH-1"), enviados,
        )
        self.assertEqual(depois.protocolo, "LAB-EDU-0001")
        self.assertEqual(depois.anexos[0], antes.anexos[0])
        self.assertEqual([item.nome_original for item in depois.anexos], [ILEGIVEL, LEGIVEL])
        self.assertEqual(depois.anexos[1].sha256, sha256(original(LEGIVEL)).hexdigest())
        self.assertEqual(depois.anexos[1].formato, FormatoEntrada.PDF_DIGITALIZADO)
        self.assertEqual(depois.historico[:len(antes.historico)], antes.historico)
        self.assertIn("Complemento recebido", depois.historico[-1].descricao)
        # A situacao so muda com a confirmacao do processamento pela API; a data acompanha o evento.
        self.assertEqual(depois.solicitacao.model_dump(exclude={"atualizada_em"}),
                         antes.solicitacao.model_dump(exclude={"atualizada_em"}))
        self.assertEqual(depois.solicitacao.atualizada_em, self.instante)
        self.assertEqual(depois.historico[-1].instante, self.instante)
        self.assertEqual(depois.pendencias[0].situacao, "complemento_enviado")
        self.assertFalse(depois.aceita_complemento)
        self.assertEqual(self.simulacao.listar("QA-ATOR-A")[0], depois)

    def test_repeticao_com_a_mesma_chave_nao_duplica(self):
        primeira = self.simulacao.complementar("LAB-EDU-0001", "QA-ATOR-A", anexo_legivel(), "CH-1")
        segunda = self.simulacao.complementar("LAB-EDU-0001", "QA-ATOR-A", anexo_legivel(), "CH-1")
        self.assertEqual(primeira, segunda)
        self.assertEqual(len(segunda.anexos), 2)

    def test_b_nao_complementa_nem_altera_o_protocolo_de_a(self):
        with self.assertRaises(acp.AcessoNegado):
            self.simulacao.complementar("LAB-EDU-0001", "QA-ATOR-B", anexo_legivel(), "CH-B")
        with self.assertRaises(acp.AcessoNegado):
            self.simulacao.complementar("LAB-EDU-9999", "QA-ATOR-A", anexo_legivel(), "CH-X")
        self.assertEqual(len(self.simulacao.listar("QA-ATOR-A")[0].anexos), 1)

    def test_confirmacao_recusa_retorno_que_nao_preserva_o_anterior(self):
        antes = self.simulacao.listar("QA-ATOR-A")[0]
        enviados = anexo_legivel()
        valido = self.simulacao.complementar("LAB-EDU-0001", "QA-ATOR-A", enviados, "CH-1").model_dump(mode="json")
        casos = {
            "outro_protocolo": lambda dados: dados["solicitacao"].update(protocolo="LAB-EDU-0002") or [
                anexo.update(protocolo="LAB-EDU-0002") for anexo in dados["anexos"]],
            "titular_alterado": lambda dados: dados["solicitacao"].update(titular_id="EST-TESTE-002"),
            "vinculo_alterado": lambda dados: dados["solicitacao"].update(vinculo="representante"),
            "anexo_anterior_removido": lambda dados: dados["anexos"].pop(0),
            "historico_alterado": lambda dados: dados["historico"].pop(1),
            "arquivo_nao_confirmado": lambda dados: dados["anexos"].pop(),
        }
        for caso, alterar in casos.items():
            with self.subTest(caso=caso):
                dados = json.loads(json.dumps(valido))
                alterar(dados)
                with self.assertRaises(ValueError):
                    acp.confirmar_complemento(antes, dados, enviados)

    def test_titular_e_vinculo_alterados_sao_recusados_separadamente(self):
        antes = self.simulacao.listar("QA-ATOR-A")[0]
        enviados = anexo_legivel()
        valido = self.simulacao.complementar("LAB-EDU-0001", "QA-ATOR-A", enviados, "CH-1").model_dump(mode="json")
        for campo, valor, mensagem in (("titular_id", "EST-TESTE-002", "outro estudante"),
                                       ("vinculo", "representante", "outro vínculo")):
            with self.subTest(campo=campo):
                dados = json.loads(json.dumps(valido))
                dados["solicitacao"][campo] = valor
                with self.assertRaisesRegex(ValueError, mensagem):
                    acp.confirmar_complemento(antes, dados, enviados)

    def _complemento(self, enviados):
        antes = self.simulacao.listar("QA-ATOR-A")[0]
        dados = self.simulacao.complementar("LAB-EDU-0001", "QA-ATOR-A", enviados, "CH-1").model_dump(mode="json")
        return antes, dados

    def test_arquivos_com_os_mesmos_bytes_exigem_um_anexo_novo_cada(self):
        conteudo = "nome;ano\nESTUDANTE FICTICIO;2027\n".encode()
        enviados = envio("a.csv", conteudo) + envio("b.csv", conteudo)
        self.assertEqual(enviados[0].sha256, enviados[1].sha256)
        antes, dados = self._complemento(enviados)
        self.assertEqual(len(acp.confirmar_complemento(antes, dados, enviados).anexos), 3)
        for omitido in ("a.csv", "b.csv"):
            with self.subTest(omitido=omitido):
                parcial = json.loads(json.dumps(dados))
                parcial["anexos"] = [item for item in parcial["anexos"] if item["nome_original"] != omitido]
                with self.assertRaisesRegex(ValueError, "não confirma"):
                    acp.confirmar_complemento(antes, parcial, enviados)

    def test_ocorrencias_iguais_confirmadas_por_ids_distintos(self):
        enviados = envio("a.csv", b"x;y\n1;2\n") * 2
        antes, dados = self._complemento(enviados)
        self.assertEqual(len({item["id"] for item in dados["anexos"][1:]}), 2)
        self.assertEqual(len(acp.confirmar_complemento(antes, dados, enviados).anexos), 3)
        # O mesmo ID novo repetido conta uma unica vez e nao confirma as duas ocorrencias.
        repetido = json.loads(json.dumps(dados))
        repetido["anexos"][2] = dict(repetido["anexos"][1])
        with self.assertRaisesRegex(ValueError, "não confirma"):
            acp.confirmar_complemento(antes, repetido, enviados)

    def test_mesmo_id_novo_com_nomes_diferentes_e_recusado_nas_duas_ordens(self):
        conteudo = b"x;y\n1;2\n"
        enviados = envio("a.csv", conteudo) + envio("b.csv", conteudo)
        antes, dados = self._complemento(enviados)
        anterior, novo_a, novo_b = dados["anexos"]
        self.assertEqual((novo_a["nome_original"], novo_b["nome_original"]), ("a.csv", "b.csv"))
        for ordem in ((novo_a, novo_b), (novo_b, novo_a)):
            with self.subTest(primeiro=ordem[0]["nome_original"]):
                repetido = json.loads(json.dumps(dados))
                repetido["anexos"] = [anterior, dict(ordem[0]), dict(ordem[1], id=ordem[0]["id"])]
                with self.assertRaisesRegex(ValueError, "divergentes"):
                    acp.confirmar_complemento(antes, repetido, enviados)

    def test_anexo_ja_existente_nao_confirma_arquivo_reenviado(self):
        enviados = envio(ILEGIVEL, original(ILEGIVEL), FormatoEntrada.PDF_DIGITALIZADO)
        antes, dados = self._complemento(enviados)
        acp.confirmar_complemento(antes, dados, enviados)
        dados["anexos"].pop()  # sobra apenas QA-ENT-09, com os mesmos metadados do arquivo enviado
        with self.assertRaisesRegex(ValueError, "não confirma"):
            acp.confirmar_complemento(antes, dados, enviados)

    def test_interface_descarta_protocolo_de_outra_pessoa(self):
        todos = acp.casos_qa01()
        self.assertEqual([item.protocolo for item in acp.do_cidadao(todos, "QA-ATOR-A")], ["LAB-EDU-0001"])

    def test_resposta_so_aparece_quando_liberada(self):
        caso = next(item for item in acp.casos_qa01() if item.protocolo == "LAB-EDU-0001")
        exemplo = json.loads((ROOT / "app" / "examples" / "v1" / "resposta_publica.json").read_text(encoding="utf-8"))
        liberada = caso.model_copy(update={"resposta": RespostaPublicaV1.model_validate(exemplo)})
        self.assertIsNotNone(liberada.resposta_liberada)
        pendente = RespostaPublicaV1(protocolo="LAB-EDU-0001", situacao="aguardando_revisao", texto=None, fontes=[])
        self.assertIsNone(caso.model_copy(update={"resposta": pendente}).resposta_liberada)


class IntegracaoTests(unittest.TestCase):
    def test_simulacao_somente_com_perfil_ficticio_em_ambiente_local(self):
        local = UISettings(app_env="local", perfis_demo=True)
        estado = {}
        primeira = acp.criar_consulta(local, PERFIS_DEMO[0], estado)
        self.assertIsInstance(primeira, acp.SimulacaoLocal)
        self.assertIs(acp.criar_consulta(local, PERFIS_DEMO[0], estado), primeira)
        api = Usuario("U-1", "Pessoa", PERFIS_DEMO[0].perfil, "api")
        self.assertIsInstance(acp.criar_consulta(local, api, {}), acp.ConsultaPendente)
        homologacao = UISettings(app_env="homologacao", perfis_demo=False)
        self.assertIsInstance(acp.criar_consulta(homologacao, PERFIS_DEMO[0], {}), acp.ConsultaPendente)

    def test_rotas_pendentes_nao_consultam_nem_gravam(self):
        pendente = acp.ConsultaPendente()
        with self.assertRaisesRegex(acp.ConsultaIndisponivel, "sessão de cidadão"):
            pendente.listar("QA-ATOR-A")
        with self.assertRaisesRegex(acp.ConsultaIndisponivel, "sessão de cidadão"):
            pendente.complementar("LAB-EDU-0001", "QA-ATOR-A", anexo_legivel(), "CH-1")


def roteiro_tela():
    from ui.tela_acompanhamento import pagina_minhas_solicitacoes

    pagina_minhas_solicitacoes()


class ConsultaComFalha:
    """Lista os casos da QA01, mas o envio do complemento falha nas primeiras tentativas."""

    def __init__(self, falhas):
        self.simulacao, self.falhas, self.chaves = acp.SimulacaoLocal(), list(falhas), []

    def listar(self, usuario_id):
        return self.simulacao.listar(usuario_id)

    def complementar(self, protocolo, usuario_id, anexos, chave):
        self.chaves.append(chave)
        if self.falhas:
            falha = self.falhas.pop(0)
            if isinstance(falha, Exception):
                raise falha
            return falha
        return self.simulacao.complementar(protocolo, usuario_id, anexos, chave)


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class TelaMinhasSolicitacoesTests(unittest.TestCase):
    def abrir(self, ator="QA-ATOR-A"):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_function(roteiro_tela, default_timeout=20)
        app.session_state["usuario"] = next(item for item in PERFIS_DEMO if item.id == ator)
        app.session_state["_config"] = UISettings(app_env="local", perfis_demo=True, api_url="http://127.0.0.1:9")
        return app.run()

    @staticmethod
    def textos(grupo):
        return sem_escape(" ".join(str(item.value) for item in grupo))

    @staticmethod
    def abrir_protocolo(app, protocolo):
        app.selectbox(key="acp_protocolo").set_value(protocolo)
        return app.run()

    @staticmethod
    def anexar(app, nomes):
        arquivos = [(nome, original(nome), mimetypes.guess_type(nome)[0] or "application/octet-stream") for nome in nomes]
        app.file_uploader(key=CHAVE_UPLOAD_A).set_value(arquivos)
        return app.run()

    @staticmethod
    def tipo_pdf(app, formato=FormatoEntrada.PDF_DIGITALIZADO):
        radio = next(item for item in app.radio if sem_escape(item.label) == f"Tipo do PDF {LEGIVEL}")
        radio.set_value(formato)
        return app.run()

    @staticmethod
    def enviar(app):
        return next(item for item in app.button if item.label == "Enviar complemento").click().run()

    def anexos_registrados(self, app):
        return [linha for linha in self.textos(app.markdown).split("- ") if "recebido em" in linha]

    def test_cidadao_a_ve_apenas_o_proprio_protocolo_e_a_pendencia(self):
        app = self.abrir()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Minhas solicitações")
        self.assertIn("Simulação local", self.textos(app.warning))
        self.assertEqual(app.selectbox(key="acp_protocolo").options, ["LAB-EDU-0001 (QA-PROT-A)"])
        self.assertNotIn("LAB-EDU-0002", self.textos(app.markdown))
        app = self.abrir_protocolo(app, "LAB-EDU-0001")
        markdown = self.textos(app.markdown)
        self.assertIn("SED10 · Documentação para matrícula", markdown)
        self.assertIn("Aguardando complemento", markdown)
        self.assertIn("Pendência documental aberta", markdown)
        self.assertIn("Reenvio reconhecido", markdown)
        self.assertIn("QA-ENT-09", self.textos(app.warning))
        self.assertIn("Envie uma cópia legível", self.textos(app.warning))
        self.assertIn("última atualização: 11/12/2026 08:15", markdown)
        self.assertEqual(len(self.anexos_registrados(app)), 1)
        self.assertIn(ILEGIVEL, self.anexos_registrados(app)[0])
        self.assertIn("Ainda não há resposta liberada", self.textos(app.caption))

    def test_cidadao_b_ve_apenas_o_proprio_protocolo(self):
        app = self.abrir("QA-ATOR-B")
        self.assertEqual(app.selectbox(key="acp_protocolo").options, ["LAB-EDU-0002 (QA-PROT-B)"])
        app = self.abrir_protocolo(app, "LAB-EDU-0002")
        texto = self.textos(app.markdown) + self.textos(app.warning)
        self.assertNotIn("LAB-EDU-0001", texto)
        self.assertNotIn("QA-ENT-09", texto)
        self.assertNotIn("EST-TESTE-001", texto)

    def test_complemento_com_qa_ent_04_mantem_protocolo_e_anexo_anterior(self):
        app = self.tipo_pdf(self.anexar(self.abrir_protocolo(self.abrir(), "LAB-EDU-0001"), [LEGIVEL]))
        self.assertEqual(self.textos(app.error), "")
        app = self.enviar(app)
        self.assertFalse(app.exception)
        self.assertIn("Simulação: complemento anexado ao protocolo LAB-EDU-0001", self.textos(app.success))
        self.assertEqual(app.selectbox(key="acp_protocolo").value, "LAB-EDU-0001")
        anexos = self.anexos_registrados(app)
        self.assertEqual(len(anexos), 2)
        self.assertIn(ILEGIVEL, anexos[0])
        self.assertIn(LEGIVEL, anexos[1])
        self.assertIn("PDF digitalizado", anexos[1])
        markdown = self.textos(app.markdown)
        self.assertIn("Pendência documental aberta", markdown)
        self.assertIn("Complemento recebido (simulação)", markdown)
        self.assertIn("Aguardando complemento", markdown)
        pendencia = self.textos(app.info)
        self.assertIn("Complemento enviado · aguardando conferência", pendencia)
        self.assertIn("Aguarde a conferência", pendencia)
        self.assertNotIn("Envie", pendencia)
        self.assertNotIn("Envie uma cópia legível", self.textos(app.warning))
        # Ultima atualizacao (lista e detalhe) = horario do evento de recebimento do complemento.
        ultimo_evento = [linha for linha in markdown.split("- ") if "Complemento recebido" in linha][0].split(" · ")[0]
        self.assertIn(f"última atualização: {ultimo_evento}", markdown)
        self.assertIn(f"| {ultimo_evento} |", markdown)
        # Sem pendencia aberta, o envio de complemento sai da tela.
        self.assertEqual([item for item in app.button if item.label == "Enviar complemento"], [])

    def test_falha_no_envio_preserva_a_selecao_e_a_chave(self):
        consulta = ConsultaComFalha([FalhaConexao("Não foi possível conectar à API."), {"protocolo": "LAB-EDU-0001"}])
        with mock.patch.object(acp, "criar_consulta", return_value=consulta):
            app = self.tipo_pdf(self.anexar(self.abrir_protocolo(self.abrir(), "LAB-EDU-0001"), [LEGIVEL]))
            for _ in range(2):
                app = self.enviar(app)
                self.assertFalse(app.exception)
                self.assertIn("seleção de arquivos foi mantida", self.textos(app.error))
                self.assertEqual(len(app.success), 0)
                self.assertEqual([item.name for item in app.file_uploader(key=CHAVE_UPLOAD_A).value], [LEGIVEL])
                radio = next(item for item in app.radio if sem_escape(item.label) == f"Tipo do PDF {LEGIVEL}")
                self.assertEqual(radio.value, FormatoEntrada.PDF_DIGITALIZADO)
                self.assertEqual(len(self.anexos_registrados(app)), 1)
            app = self.enviar(app)
        self.assertIn("no protocolo LAB-EDU-0001", self.textos(app.success))
        self.assertEqual(len(self.anexos_registrados(app)), 2)
        self.assertEqual(len(set(consulta.chaves)), 1, "a nova tentativa reusa a chave de idempotência")

    def test_arquivo_recusado_no_complemento_nao_e_enviado(self):
        consulta = ConsultaComFalha([])
        with mock.patch.object(acp, "criar_consulta", return_value=consulta):
            app = self.tipo_pdf(self.anexar(self.abrir_protocolo(self.abrir(), "LAB-EDU-0001"), [CORROMPIDO, LEGIVEL]))
            self.assertIn(CORROMPIDO, self.textos(app.error))
            app = self.enviar(app)
        self.assertIn(f"Remova o arquivo recusado «{CORROMPIDO}»", self.textos(app.error))
        self.assertEqual(consulta.chaves, [])
        self.assertEqual(len(self.anexos_registrados(app)), 1)

    def test_envio_sem_arquivo_pede_selecao(self):
        app = self.enviar(self.abrir_protocolo(self.abrir(), "LAB-EDU-0001"))
        self.assertIn("Selecione ao menos um arquivo", self.textos(app.error))

    def test_sem_simulacao_a_tela_informa_a_sessao_necessaria(self):
        with mock.patch.object(acp, "criar_consulta", return_value=acp.ConsultaPendente()):
            app = self.abrir()
        self.assertIn("sessão de cidadão", self.textos(app.info))
        self.assertEqual(len(app.selectbox), 0)

    def test_outros_perfis_nao_veem_a_tela(self):
        app = self.abrir("QA-ATOR-R")
        self.assertIn("não está disponível", self.textos(app.error))
        self.assertEqual(len(app.selectbox), 0)

    def test_api_consulta_complemento_reenvio_reinicio_e_resposta_publica(self):
        from streamlit.testing.v1 import AppTest

        from app.contracts.v1 import MinutaIndividualV1, SolicitacaoCriarV1, SolicitacaoV1
        from app.contracts.v1.enums import Categoria, DecisaoRevisao, Perfil, Vinculo
        from app.core.config import Settings
        from app.main import create_app
        from app.operational.auth import provisionar
        from app.operational.review import ServicoProcessamento, ServicoRevisao, fingerprint
        from tests.test_api06 import SENHA_TESTE, preparar
        from tests.test_audit_http import servir
        from ui.sessao import CHAVE_SESSAO_API, entrar_api

        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        config = Settings(database_path=Path(pasta.name) / "pedido.sqlite3", private_path=Path(pasta.name) / "privado")

        def iniciar():
            rodada = unittest.TestCase()
            self.addCleanup(rodada.doCleanups)
            api = create_app(config)
            rodada.addCleanup(api.state.operational_database.close)
            cliente = ClienteAPI(servir(rodada, api), 5)
            estado = {}
            return rodada, api, cliente, estado

        rodada, api, cliente, estado = iniciar()
        db = api.state.operational_database
        db.migrate()
        preparar(db)
        revisor = preparar(db, "QA-ATOR-R", Perfil.REVISOR_INDIVIDUAL)
        provisionar(db, "QA-ATOR-B", "Cidadão B fictício", [Perfil.CIDADAO, Perfil.REVISOR_INDIVIDUAL], SENHA_TESTE)
        cidadao = entrar_api(estado, cliente, "QA-ATOR-A", SENHA_TESTE)
        sessao = estado[CHAVE_SESSAO_API]
        entrada = SolicitacaoCriarV1(titular_id=cidadao.id, solicitante_id=cidadao.id, vinculo=Vinculo.ESTUDANTE_MAIOR,
                                     categoria=Categoria.SED10, ano_letivo=2027, mensagem="Pedido fictício de matrícula.",
                                     chave_idempotencia="QA-UI03-PEDIDO")
        pedido = SolicitacaoV1.model_validate(cliente.enviar_json(
            "/api/v1/solicitacoes", entrada.model_dump(mode="json"), token=sessao.token, status_esperado=200,
        ))
        original_ilegivel, = envio(ILEGIVEL, original(ILEGIVEL), FormatoEntrada.PDF_DIGITALIZADO)
        inicial = cliente.enviar_anexo(pedido.protocolo, original_ilegivel, token=sessao.token)
        servico = ServicoRevisao(db, revisor)
        servico.transicionar(pedido.protocolo, 1, Situacao.EM_PROCESSAMENTO, "Início da análise", "QA-UI03-INICIO")
        servico.transicionar(pedido.protocolo, 2, Situacao.AGUARDANDO_COMPLEMENTACAO,
                             "Justificativa interna QA-RESTRITA", "QA-UI03-PENDENCIA")
        rota = f"/api/v1/solicitacoes/{pedido.protocolo}/andamento"
        token_b = cliente.entrar("QA-ATOR-B", SENHA_TESTE).access_token
        self.assertEqual(cliente.obter_lista_json("/api/v1/solicitacoes?como_cidadao=true", token=token_b), [])
        with self.assertRaises(FalhaConexao) as bloqueio:
            cliente.obter_json(rota, token=token_b)
        self.assertEqual(bloqueio.exception.status_http, 404)
        self.assertNotIn("QA-RESTRITA", str(cliente.obter_json(rota, token=sessao.token)))

        app = AppTest.from_function(roteiro_tela, default_timeout=20)
        for chave, valor in estado.items():
            app.session_state[chave] = valor
        app.session_state["_config"] = UISettings(api_url=cliente.base_url)
        app = self.abrir_protocolo(app.run(), pedido.protocolo)
        self.assertNotIn("QA-PROT-A", self.textos(app.markdown))
        self.assertIn(ILEGIVEL, self.anexos_registrados(app)[0])
        app = self.tipo_pdf(self.anexar(app, [LEGIVEL]))
        enviar = ClienteAPI.enviar_anexo

        def perder_confirmacao(cliente, protocolo, anexo, **opcoes):
            enviar(cliente, protocolo, anexo, **opcoes)
            raise FalhaConexao("Confirmação do upload perdida.")

        with mock.patch.object(ClienteAPI, "enviar_anexo", perder_confirmacao):
            app = self.enviar(app)
        self.assertIn("seleção de arquivos foi mantida", self.textos(app.error))
        app = self.enviar(app)
        self.assertFalse(app.exception)
        self.assertIn("Complemento recebido pela API", self.textos(app.success))
        self.assertEqual(len(self.anexos_registrados(app)), 2)

        original_apos_envio = acp.ConsultaAPI(cliente, sessao).detalhar(pedido.protocolo, cidadao.id)
        rodada.doCleanups()
        _, api, cliente, estado = iniciar()
        db = api.state.operational_database
        entrar_api(estado, cliente, cidadao.id, SENHA_TESTE)
        sessao = estado[CHAVE_SESSAO_API]
        consulta = acp.ConsultaAPI(cliente, sessao)
        self.assertEqual(consulta.detalhar(pedido.protocolo, cidadao.id), original_apos_envio)
        reenvio = consulta.complementar(pedido.protocolo, cidadao.id, anexo_legivel(), "QA-UI03-NOVA-SESSAO")
        self.assertEqual(reenvio, original_apos_envio)
        self.assertIn(inicial, reenvio.anexos)
        self.assertEqual(reenvio.pendencias[0].situacao, "complemento_enviado")

        worker = ServicoProcessamento(db)
        trabalhador = worker.transicionar(pedido.protocolo, reenvio.solicitacao.versao, Situacao.EM_PROCESSAMENTO)
        self.assertEqual(trabalhador.protocolo, pedido.protocolo)
        minuta = json.loads((ROOT / "app/examples/v1/minuta_individual.json").read_text(encoding="utf-8"))
        minuta.update(protocolo=pedido.protocolo, id="QA-MIN-UI03", versao=1, revisao=None,
                      situacao="aguardando_revisao", criada_em=trabalhador.atualizada_em)
        pendente = worker.salvar_minuta(MinutaIndividualV1.model_validate(minuta))
        servico = ServicoRevisao(db, revisor)
        servico.revisar(pendente.id, 1, DecisaoRevisao.APROVADA, "QA-RESTRITA-APROVACAO",
                        fingerprint(pendente), "QA-UI03-REVISAO", protocolo=pedido.protocolo)
        em_revisao = cliente.obter_json(rota, token=sessao.token)
        self.assertEqual(em_revisao["solicitacao"]["situacao"], Situacao.AGUARDANDO_REVISAO)
        self.assertIsNone(em_revisao["resposta"])
        self.assertNotIn("QA-RESTRITA", str(em_revisao))
        servico.liberar(pendente.id, 1, fingerprint(pendente), "QA-UI03-ENTREGA", protocolo=pedido.protocolo)
        liberado = consulta.detalhar(pedido.protocolo, cidadao.id)
        self.assertEqual(liberado.resposta_liberada.texto, pendente.texto)
        self.assertEqual(liberado.pendencias[0].situacao, "resolvida")


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class NavegacaoTests(unittest.TestCase):
    def test_area_do_cidadao_leva_a_minhas_solicitacoes_e_sair_reinicia_a_simulacao(self):
        from streamlit.testing.v1 import AppTest

        ambiente = {"EDUORIENTA_APP_ENV": "local", "EDUORIENTA_UI_PERFIS_DEMO": "true",
                    "EDUORIENTA_API_URL": "http://127.0.0.1:9", "EDUORIENTA_API_TIMEOUT": "1"}
        with mock.patch.dict(os.environ, ambiente):
            app = AppTest.from_file(str(ROOT / "ui" / "streamlit_app.py"), default_timeout=20).run()
            app.radio[0].set_value("QA-ATOR-A")
            next(item for item in app.button if item.label == "Entrar com perfil fictício").click().run()
            self.assertIn("Ir para Minhas solicitações", [item.label for item in app.get("page_link")])
            app.session_state[acp.CHAVE_SIMULACAO] = acp.SimulacaoLocal()
            next(item for item in app.button if item.label == "Sair").click().run()
        self.assertFalse(app.exception)
        self.assertNotIn(acp.CHAVE_SIMULACAO, app.session_state)
