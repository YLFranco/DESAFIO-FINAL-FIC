"""IA03 + API06: anexos QA01 enviados por HTTP real, extraidos, persistidos e isolados.

O servidor, a autenticacao, o armazenamento privado e o banco sao os da API06. Nao existe ainda rota
ou servico que dispare a extracao: ``processar`` compoe, so nestes testes, a sequencia que o futuro
orquestrador devera seguir (autorizar, conferir o original, extrair, persistir). O provedor de
transcricao e simulado; nenhum teste acessa a OpenAI nem equivale a uma transcricao real.
"""

import hashlib
import io
import json
import os
from pathlib import Path
import stat
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4
import wave

from sqlalchemy import func, select

from app.contracts.v1 import AnexoV1, ExtracaoV1
from app.contracts.v1.enums import ErroCodigo, EstadoCampo, Perfil
from app.operational import auth
from app.operational.files import ArquivoInvalido, ArquivosPrivados
from app.operational.permissions import autorizar_solicitacao
from app.persistence import Database
from app.persistence.models import Anexo, Evento, Extracao, VinculoUsuario
from app.persistence.repository import ConflitoPersistencia, RepositorioOperacional
from app.services.documentos import audio
from app.services.documentos.audio import (
    PoliticaProcessamentoExterno, adaptar_anexo_audio, conceitos_audio_qa01, transcrever_anexo,
)
from app.services.documentos.docx import adaptar_anexo_docx, campos_docx_qa01, extrair_docx
from tests import test_api06 as api06

ROOT = Path(__file__).resolve().parents[1]
DOCX, WAV = "QA-ENT-05_documento.docx", "QA-ENT-02_audio_sintetico.wav"
POLITICA_FIXTURES = PoliticaProcessamentoExterno.do_ambiente({audio.VAR_POLITICA: "fixtures_ficticias"})
POLITICA_PADRAO = PoliticaProcessamentoExterno.do_ambiente({})


class ProvedorSimulado:
    """Substitui a OpenAI com uma resposta ficticia no formato verbose_json."""

    def __init__(self):
        self.chamadas = []

    def transcrever(self, dados, nome, mime, parametros):
        self.chamadas.append((hashlib.sha256(dados).hexdigest(), nome, mime, parametros))
        metricas = {"avg_logprob": -0.2, "no_speech_prob": 0.01, "compression_ratio": 1.2}
        return {"text": "Caso de teste. Solicito matrícula para 2027.", "language": "portuguese", "segments": [
            {"start": 0.0, "end": 2.0, "text": "Caso de teste.", **metricas},
            {"start": 2.0, "end": 7.5, "text": " Solicito matrícula para 2027.", **metricas}]}


def impressao(raiz):
    return {str(p.relative_to(raiz)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(raiz.rglob("*")) if p.is_file()}


def wav_silencioso(segundos):
    with io.BytesIO() as buffer:
        with wave.open(buffer, "wb") as saida:
            saida.setnchannels(1)
            saida.setsampwidth(1)
            saida.setframerate(8000)
            saida.writeframes(b"\x80" * (8000 * segundos))
        return buffer.getvalue()


class IA03ComAPI06Tests(unittest.TestCase):
    # Reaproveita o servidor Uvicorn e o cliente HTTP da API06 sem herdar (e repetir) seus testes.
    chamada = api06.Api06HTTPTests.chamada

    @classmethod
    def setUpClass(cls):
        api06.Api06HTTPTests.setUpClass.__func__(cls)
        cls.addClassCleanup(api06.Api06HTTPTests.tearDownClass.__func__, cls)
        cls.files = ArquivosPrivados(Path(cls.tmp.name) / "privado")
        cls.a, cls.b, cls.revisor, cls.gestor = [auth.Actor(id, id, frozenset([perfil])) for id, perfil in (
            ("QA-ATOR-A", Perfil.CIDADAO), ("QA-ATOR-B", Perfil.CIDADAO),
            ("QA-ATOR-R", Perfil.REVISOR_INDIVIDUAL), ("QA-ATOR-G", Perfil.GESTOR))]
        # Um login real por pessoa; a derivacao de senha e propositalmente lenta.
        cls.tokens = {p.id: api06.Api06HTTPTests.login(cls(), p.id) for p in (cls.a, cls.b, cls.gestor)}
        cls.protocolo_b = api06.pedido(cls.db, cls.b).protocolo

    def setUp(self):
        self.repo = RepositorioOperacional(self.db)
        self.provedor = ProvedorSimulado()
        # Qualquer tentativa de construir o cliente real da OpenAI derruba o teste.
        real = patch.object(audio, "ClienteOpenAITranscricao", side_effect=AssertionError("chamada externa"))
        self.cliente_real = real.start()
        self.addCleanup(real.stop)

    def login(self, identificador):
        return self.tokens.get(identificador) or api06.Api06HTTPTests.login(self, identificador)

    def enviar(self, token, protocolo, nome, formato, dados=None):
        dados = (api06.FIXTURES / nome).read_bytes() if dados is None else dados
        return self.chamada(f"/solicitacoes/{protocolo}/anexos?" + urlencode({"nome": nome, "formato": formato}),
                            dados=dados, token=token, headers={"X-Content-SHA256": hashlib.sha256(dados).hexdigest(),
                                                               "Idempotency-Key": str(uuid4())})

    def anexar(self, *args, **kwargs):
        status, corpo, _ = self.enviar(*args, **kwargs)
        self.assertEqual(status, 200, corpo)
        return AnexoV1.model_validate_json(corpo)

    def processar(self, pessoa, anexo_id, *, politica=POLITICA_FIXTURES):
        """Autoriza pela API06 antes de qualquer leitura; so depois chama a IA03 e persiste."""
        with self.db.session() as session:
            row = session.get(Anexo, anexo_id)
            autorizar_solicitacao(session, pessoa, row.protocolo)
        anexo = self.repo.obter_anexo(anexo_id)
        self.files.ler(anexo)
        caminho = self.files.caminho_anexo(anexo.id)
        if anexo.formato == "docx":
            doc = extrair_docx(caminho, anexo)
            extracao = adaptar_anexo_docx(doc, anexo, campos_docx_qa01(doc))
        else:
            doc = transcrever_anexo(caminho, anexo, politica=politica, cliente=self.provedor, ambiente={})
            extracao = adaptar_anexo_audio(doc, anexo, conceitos_audio_qa01(doc))
        return doc, self.repo.salvar_extracao(extracao)

    def total_extracoes(self, anexo_id):
        with self.db.session() as session:
            return session.scalar(select(func.count()).select_from(Extracao).where(Extracao.anexo_id == anexo_id))

    def conferir_rastro(self, anexo, doc, extracao, nome):
        """Original intacto, resultado recuperavel apos reabrir o banco e eventos ligados ao protocolo."""
        original = (api06.FIXTURES / nome).read_bytes()
        self.assertEqual((anexo.sha256, anexo.tamanho_bytes), (hashlib.sha256(original).hexdigest(), len(original)))
        self.assertEqual((doc.sha256, doc.hash_preservado), (anexo.sha256, True))
        self.assertEqual(self.files.caminho_anexo(anexo.id).read_bytes(), original)
        reaberto = Database(self.db.path)
        try:
            repo = RepositorioOperacional(reaberto)
            self.assertEqual(repo.obter_extracao(extracao.id), extracao)
            self.assertEqual(repo.obter_anexo(anexo.id), anexo)
            with reaberto.session() as session:
                eventos = [(e.tipo, e.detalhes) for e in session.scalars(select(Evento).where(
                    Evento.protocolo == anexo.protocolo, Evento.tipo.in_(["anexo_registrado", "extracao_registrada"])
                ).order_by(Evento.id))]
        finally:
            reaberto.close()
        self.assertIn(("anexo_registrado", {"anexo_id": anexo.id}), eventos)
        self.assertIn(("extracao_registrada", {"extracao_id": extracao.id, "versao": extracao.versao}), eventos)
        self.assertEqual(extracao.id, str(doc.execucao_id))
        for campo in extracao.campos:
            self.assertEqual((campo.origem.anexo_id, campo.origem.formato), (anexo.id, anexo.formato))

    def test_docx_do_upload_privado_a_extracao_persistida(self):
        token = self.login(self.a.id)
        status, corpo, _ = self.enviar(token, self.protocolo, DOCX, "docx")
        self.assertEqual(status, 200, corpo)
        anexo = AnexoV1.model_validate_json(corpo)
        self.assertNotIn(self.tmp.name.encode(), corpo)
        caminho = self.files.caminho_anexo(anexo.id)
        self.assertEqual(caminho.name, anexo.id + ".bin")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(caminho.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(caminho.parent.stat().st_mode), 0o700)

        doc, extracao = self.processar(self.a, anexo.id)
        self.assertEqual((extracao.estado, extracao.erro), ("concluida", None))
        self.assertIn("Solicito conferência dos documentos para a matrícula escolar.", doc.texto_tratado)
        self.assertEqual({c.nome: (c.valor, c.origem.localizador) for c in extracao.campos}, {
            "categoria_de_teste": ("SED10", "corpo, tabela 1, linha 2, coluna 2 [t1:l2:c2]"),
            "ciclo": (2027, "corpo, tabela 1, linha 3, coluna 2 [t1:l3:c2]"),
            "estudante": ("EST-TESTE-001", "corpo, tabela 1, linha 4, coluna 2 [t1:l4:c2]")})
        self.conferir_rastro(anexo, doc, extracao, DOCX)
        self.assertEqual(self.chamada(f"/anexos/{anexo.id}/conteudo", token=token)[1],
                         (api06.FIXTURES / DOCX).read_bytes())

    def test_audio_com_provedor_simulado_persiste_somente_conteudo_a_confirmar(self):
        anexo = self.anexar(self.login(self.a.id), self.protocolo, WAV, "audio")
        doc, extracao = self.processar(self.a, anexo.id)
        self.assertEqual((extracao.estado, doc.fixture_autorizada), ("concluida", "QA-ENT-02"))
        self.assertEqual({c.nome: (c.valor, c.estado, c.origem.inicio_segundos, c.origem.fim_segundos)
                          for c in extracao.campos}, {
            "servico_mencionado": ("matrícula", EstadoCampo.A_CONFIRMAR, 2.0, 7.5),
            "ciclo": (2027, EstadoCampo.A_CONFIRMAR, 2.0, 7.5)})
        self.assertEqual([c[:3] for c in self.provedor.chamadas], [(anexo.sha256, "audio.wav", "audio/wav")])
        self.assertNotIn(anexo.id, str(self.provedor.chamadas))
        self.cliente_real.assert_not_called()
        self.conferir_rastro(anexo, doc, extracao, WAV)

    def test_audio_sem_autorizacao_do_servidor_nao_sai_e_gera_falha_rastreavel(self):
        token = self.login(self.a.id)
        fixture = self.anexar(token, self.protocolo, WAV, "audio")
        # O nome de uma fixture nao autoriza outros bytes.
        outro = self.anexar(token, self.protocolo, WAV, "audio", wav_silencioso(1))
        for anexo, politica, tipo in ((fixture, POLITICA_PADRAO, "processamento_externo_desabilitado"),
                                      (outro, POLITICA_FIXTURES, "anexo_nao_autorizado")):
            with self.subTest(tipo=tipo):
                _, extracao = self.processar(self.a, anexo.id, politica=politica)
                salva = self.repo.obter_extracao(extracao.id)
                self.assertEqual((salva.estado, salva.campos, salva.erro.codigo),
                                 ("falha", [], ErroCodigo.EXTRACAO_INCOMPLETA))
                self.assertEqual([d.tipo for d in salva.erro.detalhes], [tipo])
        self.assertEqual(self.provedor.chamadas, [])
        self.cliente_real.assert_not_called()

    def test_cidadaos_com_o_mesmo_arquivo_tem_anexos_e_extracoes_independentes(self):
        token_a, token_b = self.login(self.a.id), self.login(self.b.id)
        de_a = self.anexar(token_a, self.protocolo, DOCX, "docx")
        de_b = self.anexar(token_b, self.protocolo_b, DOCX, "docx")
        self.assertEqual(de_a.sha256, de_b.sha256)
        self.assertNotEqual(de_a.id, de_b.id)
        doc_a, extracao_a = self.processar(self.a, de_a.id)
        doc_b, extracao_b = self.processar(self.b, de_b.id)
        self.assertNotEqual(doc_a.documento_id, doc_b.documento_id)
        self.assertNotIn(de_a.id, extracao_b.model_dump_json())
        self.assertNotIn(de_b.id, extracao_a.model_dump_json())
        # Bytes identicos nao permitem vincular a extracao de A ao anexo de B.
        with self.assertRaises(ValueError):
            adaptar_anexo_docx(doc_a, de_b, campos_docx_qa01(doc_a))
        for token, proprio, alheio in ((token_a, de_a, de_b), (token_b, de_b, de_a)):
            ids = {item["id"] for item in json.loads(
                self.chamada(f"/solicitacoes/{proprio.protocolo}/anexos", token=token)[1])}
            self.assertIn(proprio.id, ids)
            self.assertNotIn(alheio.id, ids)

    def test_usuario_nao_autorizado_nao_envia_le_nem_processa_anexo_de_outro(self):
        token_b = self.login(self.b.id)
        for nome, formato in ((DOCX, "docx"), (WAV, "audio")):
            anexo = self.anexar(self.login(self.a.id), self.protocolo, nome, formato)
            for pessoa, token in ((self.b, token_b), (self.gestor, self.login(self.gestor.id))):
                with self.subTest(pessoa=pessoa.id, formato=formato):
                    for rota in (f"/anexos/{anexo.id}", f"/anexos/{anexo.id}/conteudo",
                                 f"/solicitacoes/{self.protocolo}/anexos"):
                        self.assertEqual(self.chamada(rota, token=token)[0], 404)
                    self.assertEqual(self.enviar(token, self.protocolo, nome, formato)[0], 404)
                    with self.assertRaises(auth.AcessoRecusado):
                        self.processar(pessoa, anexo.id)
            self.assertEqual(self.chamada(f"/anexos/{anexo.id}/conteudo")[0], 401)
            self.assertEqual(self.total_extracoes(anexo.id), 0)
        self.assertEqual(self.provedor.chamadas, [])
        # O revisor individual tem acesso previsto pela API06.
        self.assertEqual(self.processar(self.revisor, anexo.id)[1].estado, "concluida")

    def test_vinculo_revogado_apos_upload_bloqueia_processamento(self):
        c = api06.preparar(self.db, "QA-ATOR-C")
        protocolo = api06.pedido(self.db, c).protocolo
        anexo = self.anexar(self.login(c.id), protocolo, DOCX, "docx")
        with self.db.transaction() as session:
            for vinculo in session.scalars(select(VinculoUsuario).where(VinculoUsuario.titular_id == c.id)):
                vinculo.ativo = False
        with self.assertRaises(auth.AcessoRecusado):
            self.processar(c, anexo.id)
        self.assertEqual(self.total_extracoes(anexo.id), 0)

    def test_original_adulterado_e_recusado_pela_api06_e_pela_ia03(self):
        anexo = self.anexar(self.login(self.a.id), self.protocolo, DOCX, "docx")
        caminho = self.files.caminho_anexo(anexo.id)
        caminho.write_bytes(caminho.read_bytes() + b"alteracao simulada")
        with self.assertRaises(ArquivoInvalido):
            self.processar(self.a, anexo.id)
        self.assertEqual(self.total_extracoes(anexo.id), 0)
        # Mesmo sem a conferencia previa da API06, a IA03 nao aproveita o conteudo.
        extracao = adaptar_anexo_docx(extrair_docx(caminho, anexo), anexo)
        self.assertEqual((extracao.estado, extracao.campos, extracao.erro.codigo),
                         ("falha", [], ErroCodigo.ARQUIVO_INVALIDO))
        self.assertEqual([d.tipo for d in extracao.erro.detalhes], ["integridade_divergente"])

    def test_contratos_publicos_v1_preservados(self):
        token = self.login(self.a.id)
        for nome, formato in ((DOCX, "docx"), (WAV, "audio")):
            with self.subTest(formato=formato):
                status, corpo, _ = self.enviar(token, self.protocolo, nome, formato)
                self.assertEqual(status, 200, corpo)
                anexo = json.loads(corpo)
                _, extracao = self.processar(self.a, anexo["id"])
                with self.db.session() as session:
                    payload = session.get(Extracao, extracao.id).payload
                for dados, arquivo, modelo in ((anexo, "anexo", AnexoV1), (payload, "extracao", ExtracaoV1)):
                    esquema = json.loads((ROOT / f"contracts/v1/{arquivo}.schema.json").read_text(encoding="utf-8"))
                    self.assertEqual(set(dados), set(esquema["properties"]))
                    self.assertEqual(modelo.model_validate(dados).model_dump(mode="json"), dados)
                    self.assertEqual(dados["versao_contrato"], "1.0.0")

    def test_anexos_particulares_nao_entram_no_acervo_institucional(self):
        antes = impressao(ROOT / "acervo")
        token = self.login(self.a.id)
        for nome, formato in ((DOCX, "docx"), (WAV, "audio")):
            anexo = self.anexar(token, self.protocolo, nome, formato)
            doc, _ = self.processar(self.a, anexo.id)
            self.assertEqual((anexo.origem, doc.origem), ("anexo_particular", "anexo_particular"))
            # A origem faz parte da identidade e nao pode ser trocada para a institucional.
            with self.assertRaises(ValueError):
                type(doc).model_validate({**doc.model_dump(), "origem": "acervo_institucional"})
            with self.assertRaises(ValueError):
                AnexoV1.model_validate({**anexo.model_dump(), "origem": "acervo_institucional"})
            self.assertFalse(self.files.caminho_anexo(anexo.id).is_relative_to(ROOT))
            for arquivo in (ROOT / "acervo").rglob("*.csv"):
                conteudo = arquivo.read_text(encoding="utf-8-sig")
                self.assertNotIn(anexo.id, conteudo)
                self.assertNotIn(anexo.sha256, conteudo)
        self.assertEqual(impressao(ROOT / "acervo"), antes)

    def test_divergencia_conhecida_de_formatos_de_audio_falha_sem_envio_externo(self):
        """Registra a divergencia atual API06 x IA03; nao a resolve. Ver docs/extracao-audio-docx.md."""
        token = self.login(self.a.id)
        for nome, dados, tipo, codigo in (
            ("relato-ficticio.mp3", b"ID3\x04" + bytes(64), "formato_audio_nao_suportado",
             ErroCodigo.EXTRACAO_INCOMPLETA),
            ("relato-ficticio.m4a", b"\x00\x00\x00\x18ftypM4A " + bytes(64), "formato_audio_nao_suportado",
             ErroCodigo.EXTRACAO_INCOMPLETA),
            ("longo-ficticio.wav", wav_silencioso(601), "limite_duracao", ErroCodigo.ARQUIVO_INVALIDO),
        ):
            with self.subTest(nome=nome):
                anexo = self.anexar(token, self.protocolo, nome, "audio", dados)
                _, extracao = self.processar(self.a, anexo.id)
                self.assertEqual((extracao.estado, extracao.erro.codigo), ("falha", codigo))
                self.assertEqual([d.tipo for d in extracao.erro.detalhes], [tipo])
        self.assertEqual(self.provedor.chamadas, [])

    def test_comportamento_atual_falha_persistida_impede_gravar_nova_tentativa(self):
        """Registra o comportamento atual da persistencia, a alinhar com o Dev 3; nao o altera."""
        anexo = self.anexar(self.login(self.a.id), self.protocolo, WAV, "audio")
        _, falha = self.processar(self.a, anexo.id, politica=POLITICA_PADRAO)
        self.assertEqual(falha.estado, "falha")
        with self.assertRaisesRegex(ConflitoPersistencia, "Versao de extracao ja registrada"):
            self.processar(self.a, anexo.id)
        self.assertEqual(len(self.provedor.chamadas), 1)  # a transcricao ocorreu, mas o resultado se perdeu
        self.assertEqual(self.total_extracoes(anexo.id), 1)
        self.assertEqual(self.repo.obter_extracao(falha.id), falha)


if __name__ == "__main__":
    unittest.main()
