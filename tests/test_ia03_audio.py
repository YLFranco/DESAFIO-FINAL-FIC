"""IA03: transcrição de áudio com cliente simulado (CI) e execução real controlada opcional."""

import hashlib
import importlib.util
import io
import json
import logging
import math
import os
import struct
import sys
import tempfile
import types
import unittest
import wave
from datetime import UTC, datetime
from pathlib import Path

from app.contracts.v1.enums import ErroCodigo, EstadoCampo, FormatoEntrada
from app.contracts.v1.models import AnexoV1, ExtracaoV1
from app.services.documentos import audio
from app.services.documentos.audio import (
    ClienteOpenAITranscricao, FalhaProvedor, PoliticaProcessamentoExterno, adaptar_anexo_audio,
    conceitos_audio_qa01, transcrever_anexo,
)
from app.services.documentos.midia import CampoMidia
from app.services.documentos.modelos_midia import LimitesAudio

QA = Path(__file__).resolve().parent / "qa01"
WAV_QA = QA / "originais" / "QA-ENT-02_audio_sintetico.wav"
SEGREDO = "sk-teste-nao-real-0123456789"


def wav(segundos=2.0, taxa=16000):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(taxa)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 8))) for i in range(int(segundos * taxa))))
    return buffer.getvalue()


def anexo_de(dados, nome="LAB-EDU-0002 Maria da Silva.wav", **troca):
    base = dict(id="anexo-audio", protocolo="LAB-EDU-0002", formato=FormatoEntrada.AUDIO, nome_original=nome,
                tipo_mime="audio/wav", tamanho_bytes=max(1, len(dados)), sha256=hashlib.sha256(dados).hexdigest(),
                recebido_em=datetime(2026, 12, 14, tzinfo=UTC))
    return AnexoV1(**{**base, **troca})


def resposta(*segmentos, texto=None):
    segs = [{"id": i, "start": s, "end": e, "text": t, "avg_logprob": -0.2, "no_speech_prob": 0.01,
             "compression_ratio": 1.2} for i, (s, e, t) in enumerate(segmentos)]
    return {"text": texto if texto is not None else " ".join(t for _, _, t in segmentos), "language": "portuguese",
            "duration": 2.0, "segments": segs}


class ClienteFalso:
    def __init__(self, *respostas):
        self.respostas = list(respostas)
        self.chamadas = []

    def transcrever(self, audio_bytes, nome, mime, parametros):
        self.chamadas.append({"bytes": len(audio_bytes), "nome": nome, "mime": mime, "parametros": parametros})
        r = self.respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class BaseAudio(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.esperas = []

    def executar(self, dados, cliente, *, autorizar=True, anexo=None, ambiente=None, limites=None, **kw):
        caminho = kw.pop("caminho", None) or self.raiz / "entrada.wav"
        if caminho.parent == self.raiz and not caminho.name.startswith("nao"):
            caminho.write_bytes(dados)
        anexo = anexo or anexo_de(dados)
        registro = {hashlib.sha256(dados).hexdigest(): "SINTETICO-TESTE"} if autorizar else {}
        politica = kw.pop("politica", PoliticaProcessamentoExterno(fixtures_ficticias=True, registro=registro))
        doc = transcrever_anexo(caminho, anexo, politica=politica, cliente=cliente,
                                ambiente={} if ambiente is None else ambiente, limites=limites,
                                dormir=self.esperas.append, **kw)
        return doc, anexo

    def assert_falha_sem_chamada(self, doc, anexo, cliente, tipo, codigo=ErroCodigo.EXTRACAO_INCOMPLETA):
        self.assertEqual(doc.estado, "falha")
        self.assertEqual([d.tipo for d in doc.diagnosticos], [tipo])
        self.assertFalse(doc.processamento_externo)
        if cliente is not None:
            self.assertEqual(cliente.chamadas, [])
        ex = adaptar_anexo_audio(doc, anexo)
        self.assertEqual((ex.estado, ex.campos, ex.erro.codigo), ("falha", [], codigo))
        ExtracaoV1.model_validate(json.loads(ex.model_dump_json()))
        return ex


class TestSegmentos(BaseAudio):
    def test_segmentos_validos_viram_campos_a_confirmar(self):
        cliente = ClienteFalso(resposta((0.0, 1.2, " Solicito matrícula "), (1.2, 2.0, "para 2027.")))
        doc, anexo = self.executar(wav(), cliente)
        self.assertEqual(doc.estado, "concluida")
        self.assertEqual([(s.id, s.inicio_s, s.fim_s, s.confirmacao) for s in doc.segmentos],
                         [("s1", 0.0, 1.2, "a_confirmar"), ("s2", 1.2, 2.0, "a_confirmar")])
        self.assertEqual(doc.segmentos[0].texto_bruto, " Solicito matrícula ")
        self.assertEqual(doc.segmentos[0].texto_tratado, "Solicito matrícula")
        campos = conceitos_audio_qa01(doc)
        ex = adaptar_anexo_audio(doc, anexo, campos)
        self.assertEqual([(c.nome, c.valor, c.estado, c.origem.inicio_segundos, c.origem.fim_segundos)
                          for c in ex.campos],
                         [("servico_mencionado", "matrícula", EstadoCampo.A_CONFIRMAR, 0.0, 1.2),
                          ("ciclo", 2027, EstadoCampo.A_CONFIRMAR, 1.2, 2.0)])
        self.assertEqual(ex.metodo, "openai:whisper-1")
        with self.assertRaisesRegex(ValueError, "a_confirmar"):
            adaptar_anexo_audio(doc, anexo, [CampoMidia("ciclo", 2027, EstadoCampo.APRESENTADO_LEGIVEL, "s2")])
        with self.assertRaisesRegex(ValueError, "inventado"):
            adaptar_anexo_audio(doc, anexo, [CampoMidia("ciclo", 2027, EstadoCampo.A_CONFIRMAR, "s9")])
        ExtracaoV1.model_validate(json.loads(ex.model_dump_json()))

    def test_parametros_enviados_sem_metadados_sensiveis(self):
        cliente = ClienteFalso(resposta((0.0, 1.0, "teste")))
        self.executar(wav(), cliente)
        chamada = cliente.chamadas[0]
        self.assertEqual((chamada["nome"], chamada["mime"]), ("audio.wav", "audio/wav"))
        self.assertEqual(chamada["parametros"], {"model": "whisper-1", "response_format": "verbose_json",
                                                 "language": "pt", "temperature": 0.0,
                                                 "timestamp_granularities": ["segment"]})
        enviado = json.dumps(chamada, ensure_ascii=False)
        for proibido in ("Maria", "LAB-EDU", "anexo-audio", "matrícula", "2027", "prompt"):
            self.assertNotIn(proibido, enviado)

    def test_segmentos_invalidos_sao_descartados_sem_reconstrucao(self):
        segs = resposta((0.0, 0.8, "ok"))
        segs["segments"] += [{"start": 1.5, "end": 1.0, "text": "invertido"},
                             {"start": float("nan"), "end": 1.0, "text": "nan"},
                             {"start": 0.9, "end": 9.0, "text": "além da duração"},
                             {"start": "0", "end": 1, "text": "tipo errado"},
                             {"start": 1.0, "end": 1.5}, "não é objeto"]
        doc, anexo = self.executar(wav(), ClienteFalso(segs))
        self.assertEqual(doc.estado, "parcial")
        self.assertEqual([s.texto_tratado for s in doc.segmentos], ["ok"])
        self.assertIn("segmento_invalido", [d.tipo for d in doc.diagnosticos])
        self.assertEqual(adaptar_anexo_audio(doc, anexo).erro.codigo, ErroCodigo.EXTRACAO_INCOMPLETA)

    def test_trecho_incerto_e_sem_fala(self):
        r = resposta((0.0, 1.0, "talvez matrícula"), (1.0, 2.0, "..."))
        r["segments"][0]["avg_logprob"] = -1.4
        r["segments"][1].update(no_speech_prob=0.9, avg_logprob=-1.6)
        doc, _ = self.executar(wav(), ClienteFalso(r))
        self.assertEqual([(s.qualidade, s.confirmacao) for s in doc.segmentos],
                         [("incerta", "a_confirmar"), ("sem_fala", "ilegivel")])
        self.assertTrue(any("incerta" in a for a in doc.alertas))

    def test_resposta_sem_segmentos(self):
        doc, anexo = self.executar(wav(), ClienteFalso({"text": "Solicito matrícula para 2027."}))
        self.assertEqual(doc.estado, "parcial")
        self.assertEqual(doc.texto_tratado, "Solicito matrícula para 2027.")
        self.assertEqual(doc.segmentos, [])
        self.assertEqual(conceitos_audio_qa01(doc), [])
        self.assertEqual([d.tipo for d in doc.diagnosticos], ["sem_segmentos"])
        self.assertEqual(adaptar_anexo_audio(doc, anexo).campos, [])

    def test_resposta_malformada(self):
        for r in (None, {"segments": []}, {"text": 3}, {"text": "x", "segments": "abc"}):
            doc, anexo = self.executar(wav(), ClienteFalso(r))
            self.assertEqual([d.tipo for d in doc.diagnosticos], ["provedor_resposta_malformada"])
            self.assertEqual((doc.texto_bruto, doc.segmentos), ("", []))
            self.assertEqual(adaptar_anexo_audio(doc, anexo).estado, "falha")


class TestFalhasProvedor(BaseAudio):
    def test_timeout_com_tentativas_limitadas(self):
        cliente = ClienteFalso(FalhaProvedor("timeout", "t", True), resposta((0.0, 1.0, "ok")))
        doc, _ = self.executar(wav(), cliente)
        self.assertEqual((doc.estado, doc.tentativas_provedor, len(self.esperas)), ("concluida", 2, 1))
        cliente = ClienteFalso(*[FalhaProvedor("timeout", "t", True)] * 5)
        doc, anexo = self.executar(wav(), cliente, limites=LimitesAudio(tentativas=3))
        self.assertEqual((len(cliente.chamadas), doc.estado), (3, "falha"))
        self.assertEqual([d.tipo for d in doc.diagnosticos], ["provedor_timeout"])
        self.assertEqual(adaptar_anexo_audio(doc, anexo).erro.codigo, ErroCodigo.EXTRACAO_INCOMPLETA)

    def test_limite_de_requisicoes_e_conexao(self):
        for tipo in ("limite_requisicoes", "falha_conexao"):
            cliente = ClienteFalso(*[FalhaProvedor(tipo, "x", True)] * 3)
            doc, _ = self.executar(wav(), cliente)
            self.assertEqual((len(cliente.chamadas), [d.tipo for d in doc.diagnosticos]), (2, [f"provedor_{tipo}"]))

    def test_falha_de_autenticacao_nao_repete(self):
        cliente = ClienteFalso(FalhaProvedor("credencial_invalida", "x", False))
        doc, _ = self.executar(wav(), cliente)
        self.assertEqual((len(cliente.chamadas), [d.tipo for d in doc.diagnosticos]),
                         (1, ["provedor_credencial_invalida"]))

    def test_erro_inesperado_do_cliente(self):
        doc, _ = self.executar(wav(), ClienteFalso(RuntimeError(SEGREDO)))
        self.assertEqual([d.tipo for d in doc.diagnosticos], ["provedor_erro_cliente"])
        self.assertNotIn(SEGREDO, doc.model_dump_json())

    def test_mapeamento_das_excecoes_do_sdk(self):
        class Base(Exception):
            pass

        class Status(Base):
            def __init__(self, codigo):
                self.status_code = codigo
        sdk = types.SimpleNamespace(**{n: type(n, (Base,), {}) for n in (
            "APITimeoutError", "APIConnectionError", "RateLimitError", "AuthenticationError", "PermissionDeniedError")})
        sdk.APIStatusError = Status
        esperado = {sdk.APITimeoutError(): ("timeout", True), sdk.APIConnectionError(): ("falha_conexao", True),
                    sdk.RateLimitError(): ("limite_requisicoes", True),
                    sdk.AuthenticationError(): ("credencial_invalida", False),
                    sdk.PermissionDeniedError(): ("credencial_invalida", False),
                    Status(503): ("erro_provedor", True), Status(400): ("erro_provedor", False)}
        for exc, (tipo, retentavel) in esperado.items():
            cliente = ClienteOpenAITranscricao.__new__(ClienteOpenAITranscricao)
            cliente._openai = sdk
            cliente._cliente = types.SimpleNamespace(audio=types.SimpleNamespace(transcriptions=types.SimpleNamespace(
                create=lambda exc=exc, **_: (_ for _ in ()).throw(exc))))
            with self.assertRaises(FalhaProvedor) as ctx:
                cliente.transcrever(b"x", "audio.wav", "audio/wav", {})
            self.assertEqual((ctx.exception.tipo, ctx.exception.retentavel), (tipo, retentavel))


class TestBarreirasAntesDaChamada(BaseAudio):
    def test_sem_chave_nao_chama(self):
        fabrica = []
        doc, anexo = self.executar(wav(), None, ambiente={}, fabrica_cliente=lambda *a: fabrica.append(a))
        self.assert_falha_sem_chamada(doc, anexo, None, "credencial_ausente")
        self.assertEqual(fabrica, [])

    def test_sdk_ausente_vira_erro_estruturado(self):
        def sem_sdk(*_):
            raise ImportError("openai")
        doc, anexo = self.executar(wav(), None, ambiente={"OPENAI_API_KEY": SEGREDO}, fabrica_cliente=sem_sdk)
        self.assert_falha_sem_chamada(doc, anexo, None, "dependencia_ausente")

    def test_processamento_externo_desabilitado_por_padrao(self):
        cliente = ClienteFalso()
        dados = WAV_QA.read_bytes()
        politica = PoliticaProcessamentoExterno.do_ambiente({})
        doc, anexo = self.executar(dados, cliente, politica=politica)
        self.assert_falha_sem_chamada(doc, anexo, cliente, "processamento_externo_desabilitado")

    def test_anexo_nao_autorizado_mesmo_com_metadados_de_ficticio(self):
        cliente = ClienteFalso()
        dados = wav()
        anexo = anexo_de(dados, nome="QA-ENT-02_audio_sintetico.wav")
        politica = PoliticaProcessamentoExterno.do_ambiente({"EDUORIENTA_ASR_EXTERNO": "fixtures_ficticias"})
        doc, _ = self.executar(dados, cliente, anexo=anexo, politica=politica)
        self.assert_falha_sem_chamada(doc, anexo, cliente, "anexo_nao_autorizado")

    def test_registro_do_servidor_corresponde_a_fixture(self):
        sha = hashlib.sha256(WAV_QA.read_bytes()).hexdigest()
        self.assertEqual(audio.FIXTURES_FICTICIAS, {sha: "QA-ENT-02"})
        politica = PoliticaProcessamentoExterno.do_ambiente({"EDUORIENTA_ASR_EXTERNO": "fixtures_ficticias"})
        self.assertEqual(politica.autorizar(sha), "QA-ENT-02")
        for valor in ("1", "true", "anexos_reais", "FIXTURES"):
            self.assertFalse(PoliticaProcessamentoExterno.do_ambiente({"EDUORIENTA_ASR_EXTERNO": valor})
                             .fixtures_ficticias)

    def test_audio_vazio_corrompido_e_formato(self):
        cliente = ClienteFalso()
        self.assert_falha_sem_chamada(*self.executar(b"", cliente), cliente, "arquivo_vazio", ErroCodigo.ARQUIVO_INVALIDO)
        for dados, tipo in ((b"ID3" + b"\0" * 100, "formato_audio_invalido"),
                            (wav()[:44], "audio_vazio"),
                            (wav()[:60] + b"\xff" * 4, "audio_corrompido"),
                            (b"RIFF\x00\x00\x00\x00WAVEfmt " + b"\x00" * 40, "audio_corrompido")):
            doc, anexo = self.executar(dados, cliente)
            self.assertEqual([d.tipo for d in doc.diagnosticos], [tipo], tipo)
            self.assertEqual(adaptar_anexo_audio(doc, anexo).estado, "falha")
        self.assertEqual(cliente.chamadas, [])

    def test_formato_valido_nao_suportado_difere_de_arquivo_invalido(self):
        cliente = ClienteFalso()
        for nome, dados in (("id3", b"ID3\x04" + bytes(64)), ("quadro_mp3", b"\xff\xfb\x90\x00" + bytes(64)),
                            ("m4a", b"\x00\x00\x00\x18ftypM4A " + bytes(64)), ("wav_96khz", wav(0.1, 96000))):
            with self.subTest(nome=nome):
                doc, anexo = self.executar(dados, cliente)
                ex = self.assert_falha_sem_chamada(doc, anexo, cliente, "formato_audio_nao_suportado")
                self.assertIn("leitura humana", ex.erro.detalhes[0].mensagem)
        # Conteúdo irreconhecível, inclusive UTF-16 (FF FE) e ID3 sem versão, continua inválido.
        for dados in (b"texto qualquer, sem audio", b"\xff\xfe" + "texto".encode("utf-16-le") * 4, b"ID3" + bytes(64)):
            with self.subTest(dados=dados[:4]):
                doc, anexo = self.executar(dados, cliente)
                self.assert_falha_sem_chamada(doc, anexo, cliente, "formato_audio_invalido", ErroCodigo.ARQUIVO_INVALIDO)

    def test_limites(self):
        cliente = ClienteFalso()
        doc, anexo = self.executar(wav(3.0), cliente, limites=LimitesAudio(duracao_s=2.0))
        self.assert_falha_sem_chamada(doc, anexo, cliente, "limite_duracao", ErroCodigo.ARQUIVO_INVALIDO)
        doc, anexo = self.executar(wav(), cliente, limites=LimitesAudio(bytes_audio=1000))
        self.assert_falha_sem_chamada(doc, anexo, cliente, "limite_bytes", ErroCodigo.ARQUIVO_INVALIDO)

    def test_formato_declarado_nao_audio(self):
        cliente = ClienteFalso()
        dados = wav()
        doc, anexo = self.executar(dados, cliente, anexo=anexo_de(dados, formato=FormatoEntrada.DOCX))
        self.assertEqual([d.tipo for d in doc.diagnosticos], ["formato_invalido"])
        self.assertEqual(cliente.chamadas, [])


class TestIntegridadeAudio(BaseAudio):
    def setUp(self):
        super().setUp()
        self.dados = wav()
        self.anexo = anexo_de(self.dados)

    def test_sha_e_tamanho_divergentes_sem_chamada(self):
        for troca in ({"sha256": "0" * 64}, {"tamanho_bytes": len(self.dados) + 1}):
            cliente = ClienteFalso()
            anexo = self.anexo.model_copy(update=troca)
            doc, _ = self.executar(self.dados, cliente, anexo=anexo)
            ex = self.assert_falha_sem_chamada(doc, anexo, cliente, "integridade_divergente", ErroCodigo.ARQUIVO_INVALIDO)
            self.assertIn("Nenhum campo foi extraído", " ".join(ex.alertas))

    def test_arquivo_ausente(self):
        cliente = ClienteFalso()
        doc, anexo = self.executar(self.dados, cliente, caminho=self.raiz / "nao-existe.wav", anexo=self.anexo)
        self.assert_falha_sem_chamada(doc, anexo, cliente, "arquivo_indisponivel", ErroCodigo.ARQUIVO_INVALIDO)

    def test_troca_posterior_de_metadados_e_id(self):
        doc, anexo = self.executar(self.dados, ClienteFalso(resposta((0.0, 1.0, "ok"))), anexo=self.anexo)
        self.assertEqual(doc.estado, "concluida")
        with self.assertRaisesRegex(ValueError, "Identidade"):
            adaptar_anexo_audio(doc, anexo.model_copy(update={"sha256": "1" * 64}))
        with self.assertRaisesRegex(ValueError, "contexto"):
            adaptar_anexo_audio(doc, anexo.model_copy(update={"id": "outro"}))
        with self.assertRaisesRegex(ValueError, "contexto"):
            adaptar_anexo_audio(doc, anexo.model_copy(update={"formato": FormatoEntrada.DOCX}))

    def test_resultado_aproveitavel_com_integridade_divergente(self):
        doc, anexo = self.executar(self.dados, ClienteFalso(resposta((0.0, 1.0, "ok"))), anexo=self.anexo)
        doc.hash_preservado = False
        with self.assertRaisesRegex(ValueError, "Integridade"):
            adaptar_anexo_audio(doc, anexo)

    def test_origem_permanece_anexo_particular(self):
        doc, _ = self.executar(self.dados, ClienteFalso(resposta((0.0, 1.0, "ok"))), anexo=self.anexo)
        self.assertEqual(doc.origem, "anexo_particular")
        with self.assertRaises(Exception):
            doc.model_copy(update={"origem": "acervo_institucional"}).model_validate(
                {**doc.model_dump(), "origem": "acervo_institucional"})


class TestLogs(BaseAudio):
    def test_logs_sem_audio_transcricao_credencial_ou_metadados(self):
        dados = wav()
        with self.assertLogs("eduorienta.ia03.audio", level=logging.DEBUG) as capt:
            self.executar(dados, ClienteFalso(FalhaProvedor("timeout", "t", True),
                                              resposta((0.0, 1.0, "Solicito matrícula EST-TESTE-001"))),
                          ambiente={"OPENAI_API_KEY": SEGREDO})
            self.executar(dados, None, ambiente={"OPENAI_API_KEY": SEGREDO},
                          fabrica_cliente=lambda *a: ClienteFalso(resposta((0.0, 1.0, "fala secreta"))))
        saida = "\n".join(capt.output)
        for proibido in (SEGREDO, "matrícula", "EST-TESTE", "fala secreta", "Maria", "LAB-EDU",
                         hashlib.sha256(dados).hexdigest()):
            self.assertNotIn(proibido, saida)
        self.assertIn("envio_externo", saida)


class TestQAENT02Simulado(BaseAudio):
    def test_fluxo_com_resposta_simulada_nao_substitui_execucao_real(self):
        dados = WAV_QA.read_bytes()
        anexo = anexo_de(dados, nome=WAV_QA.name)
        politica = PoliticaProcessamentoExterno.do_ambiente({"EDUORIENTA_ASR_EXTERNO": "fixtures_ficticias"})
        cliente = ClienteFalso(resposta((0.0, 3.2, "Caso de teste."), (3.2, 7.4, "Solicito matrícula para 2027.")))
        doc, _ = self.executar(dados, cliente, anexo=anexo, politica=politica)
        self.assertEqual((doc.estado, doc.fixture_autorizada, round(doc.duracao_local_s, 3)),
                         ("concluida", "QA-ENT-02", 7.525))
        ex = adaptar_anexo_audio(doc, anexo, conceitos_audio_qa01(doc))
        self.assertEqual({c.nome for c in ex.campos}, {"servico_mencionado", "ciclo"})
        self.assertNotIn("estudante", {c.nome for c in ex.campos})


@unittest.skipUnless(os.environ.get("EDUORIENTA_ASR_EXTERNO") == "fixtures_ficticias"
                     and os.environ.get("OPENAI_API_KEY") and importlib.util.find_spec("openai"),
                     "Execução real QA-ENT-02 pendente: exige política, credencial autorizada e SDK openai.")
class TestQAENT02Real(unittest.TestCase):
    def test_transcricao_real_controlada(self):
        dados = WAV_QA.read_bytes()
        anexo = anexo_de(dados, nome=WAV_QA.name)
        doc = transcrever_anexo(WAV_QA, anexo)
        self.assertTrue(doc.processamento_externo)
        self.assertIn(doc.estado, {"concluida", "parcial"}, [d.tipo for d in doc.diagnosticos])
        ex = adaptar_anexo_audio(doc, anexo, conceitos_audio_qa01(doc))
        nomes = {c.nome for c in ex.campos}
        self.assertTrue({"servico_mencionado", "ciclo"} <= nomes, doc.texto_tratado)
        self.assertTrue(all(c.estado == EstadoCampo.A_CONFIRMAR for c in ex.campos))
        self.assertNotRegex(doc.texto_tratado, r"EST-TESTE-[0-9]+")
        print(json.dumps({"texto": doc.texto_tratado, "segmentos": [(s.inicio_s, s.fim_s, s.texto_tratado)
                          for s in doc.segmentos], "campos": [c.model_dump(mode="json") for c in ex.campos]},
                         ensure_ascii=False), file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
