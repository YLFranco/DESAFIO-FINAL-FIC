"""Transcrição de áudio de anexos pela API OpenAI (whisper-1), com barreiras antes da chamada externa.

Ordem obrigatória: identidade/vínculo → hash e tamanho → formato real (WAV PCM) e limites →
autorização de processamento externo vinda do servidor → credencial → chamada ao provedor.
Qualquer recusa gera diagnóstico estruturado sem chamada externa.

Autorização: nesta entrega, só fixtures fictícias cujo SHA-256 *observado* consta do registro do
servidor (``FIXTURES_FICTICIAS``) podem sair para o provedor, e só com a política habilitada pelo
ambiente do servidor. Nenhum campo enviado pelo usuário (nome, MIME, metadados) declara um anexo
como fictício. O envio de anexos reais permanece desabilitado até avaliação institucional e
integração com a API06.

Todo trecho de ASR segue ``a_confirmar``: temperatura zero reduz variação, não garante exatidão.
O modelo ``whisper-1`` está em processo de substituição pelo provedor; ver docs/extracao-audio-docx.md.
"""

import logging
import math
import os
import re
import struct
import time
import unicodedata
import wave
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
from platform import python_version
from uuid import uuid4

from app.contracts.v1.enums import ErroCodigo, EstadoCampo, FormatoEntrada
from app.contracts.v1.models import OrigemExtracaoV1

from .midia import (
    AnexoRecusado, CampoMidia, campo_v1, conferir_vinculo, finalizar, ler_original, montar_extracao,
    registrar_recusa, vinculo,
)
from .modelos_midia import DocumentoAudio, LimitesAudio, SegmentoAudio, VERSAO_EXTRACAO_AUDIO
from .ocr import problema
from .pdf import identidade_documento

log = logging.getLogger("eduorienta.ia03.audio")

MODELO = "whisper-1"
PARAMETROS_PROVEDOR = {"model": MODELO, "response_format": "verbose_json", "language": "pt",
                       "temperature": 0.0, "timestamp_granularities": ["segment"]}
# Registro do servidor: SHA-256 dos bytes de fixtures fictícias autorizadas (QA01). Não vem do usuário.
FIXTURES_FICTICIAS = {
    "b912377cd155fd500b03fa72f6883cd78a94bf242a4f4f73d3b42ca5562813f0": "QA-ENT-02",
}
NOME_ENVIO = "audio.wav"  # nunca o nome original
MIME_ENVIO = "audio/wav"
CODIFICACOES_WAV = {2: "ADPCM", 3: "IEEE float", 6: "A-law", 7: "mu-law", 0x11: "IMA ADPCM", 0x55: "MP3"}
SUFIXO_GUID_WAV = bytes.fromhex("000000001000800000aa00389b71")  # WAVE_FORMAT_EXTENSIBLE
VAR_POLITICA = "EDUORIENTA_ASR_EXTERNO"
VAR_CHAVE = "OPENAI_API_KEY"


# --------------------------------------------------------------------------- política e erros

@dataclass(frozen=True)
class PoliticaProcessamentoExterno:
    """Contexto confiável do servidor. ``anexos_reais`` não é aceito nesta entrega."""
    fixtures_ficticias: bool = False
    registro: dict = field(default_factory=dict)

    @classmethod
    def do_ambiente(cls, ambiente=None):
        ambiente = os.environ if ambiente is None else ambiente
        valor = ambiente.get(VAR_POLITICA, "desabilitado").strip().lower()
        return cls(fixtures_ficticias=valor == "fixtures_ficticias", registro=dict(FIXTURES_FICTICIAS))

    def autorizar(self, sha256_observado):
        if not self.fixtures_ficticias:
            raise AnexoRecusado("processamento_externo_desabilitado",
                                "Processamento externo de áudio desabilitado no servidor.", ErroCodigo.EXTRACAO_INCOMPLETA)
        rotulo = self.registro.get(sha256_observado)
        if not rotulo:
            raise AnexoRecusado("anexo_nao_autorizado",
                                "Anexo sem autorização para processamento externo. Envio de anexos reais "
                                "desabilitado até avaliação institucional.", ErroCodigo.EXTRACAO_INCOMPLETA)
        return rotulo


class FalhaProvedor(Exception):
    def __init__(self, tipo, mensagem, retentavel):
        super().__init__(mensagem)
        self.tipo = tipo
        self.retentavel = retentavel


class ClienteOpenAITranscricao:
    """Cliente encapsulado. O SDK só é importado aqui; testes injetam um substituto."""

    def __init__(self, api_key, timeout_s):
        import openai  # noqa: PLC0415 - dependência opcional, carregada só na chamada real
        self._openai = openai
        self._cliente = openai.OpenAI(api_key=api_key, timeout=timeout_s, max_retries=0)

    def transcrever(self, audio, nome, mime, parametros):
        o = self._openai
        try:
            resposta = self._cliente.audio.transcriptions.create(file=(nome, audio, mime), **parametros)
        except o.APITimeoutError:
            raise FalhaProvedor("timeout", "Tempo limite do provedor excedido.", True) from None
        except o.APIConnectionError:
            raise FalhaProvedor("falha_conexao", "Falha de conexão com o provedor.", True) from None
        except o.RateLimitError:
            raise FalhaProvedor("limite_requisicoes", "Limite de requisições do provedor atingido.", True) from None
        except (o.AuthenticationError, o.PermissionDeniedError):
            raise FalhaProvedor("credencial_invalida", "Credencial recusada pelo provedor.", False) from None
        except o.APIStatusError as exc:
            retentavel = getattr(exc, "status_code", 0) >= 500
            raise FalhaProvedor("erro_provedor", f"Provedor respondeu com erro HTTP {exc.status_code}.",
                                retentavel) from None
        if hasattr(resposta, "model_dump"):
            return resposta.model_dump()
        return resposta


def _versao_sdk():
    try:
        return version("openai")
    except PackageNotFoundError:
        return "não instalado"


# --------------------------------------------------------------------------- validação local

def _nao_suportado(mensagem):
    # Arquivo reconhecido, porém fora do que a IA03 transcreve: não é defeito do arquivo.
    return AnexoRecusado("formato_audio_nao_suportado", mensagem + " Encaminhe para leitura humana.",
                         ErroCodigo.EXTRACAO_INCOMPLETA)


def _contem_mp3_ou_m4a(dados):
    """Só a assinatura: ID3v2.2 a v2.4, quadro MPEG Layer III ou caixa ``ftyp``. Não atesta integridade."""
    return len(dados) >= 16 and (
        dados[:3] == b"ID3" and dados[3] in {2, 3, 4}
        or dados[0] == 0xFF and dados[1] & 0xE6 == 0xE2
        or dados[4:8] == b"ftyp")


def _blocos_wav(dados):
    """Percorre o contêiner RIFF e devolve ``(dados do contêiner, fmt, tamanho de data)``.

    O tamanho declarado pelo RIFF é o limite efetivo: bytes declarados e inexistentes, ou bloco que
    ultrapasse o contêiner, indicam arquivo incompleto. Bytes após o contêiner são ignorados.
    """
    corrompido = AnexoRecusado("audio_corrompido", "Estrutura RIFF/WAVE incompleta ou inconsistente.")
    fim = 8 + int.from_bytes(dados[4:8], "little")
    if not 12 <= fim <= len(dados):
        raise corrompido
    pos, fmt, tamanho_audio = 12, None, None
    while pos < fim:
        nome, tamanho = dados[pos:pos + 4], int.from_bytes(dados[pos + 4:pos + 8], "little")
        corpo = pos + 8
        if corpo + tamanho > fim:
            raise corrompido
        if nome == b"fmt ":
            if fmt is not None or tamanho < 16:
                raise corrompido
            fmt = dados[corpo:corpo + tamanho]
        elif nome == b"data":
            if fmt is None or tamanho_audio is not None:
                raise corrompido
            tamanho_audio = tamanho
        pos = corpo + tamanho + (tamanho & 1)
    if tamanho_audio is None:
        raise corrompido
    return dados[:fim], fmt, tamanho_audio


def _codificacao_nao_pcm(fmt, tamanho_audio):
    """Nome da codificação conhecida fora do PCM, se ``fmt`` e ``data`` forem coerentes; senão ``None``."""
    codigo, canais, taxa, _, bloco = struct.unpack("<HHIIH", fmt[:14])
    if codigo == 0xFFFE and len(fmt) >= 40 and fmt[26:40] == SUFIXO_GUID_WAV:
        codigo = int.from_bytes(fmt[24:26], "little")
    if not canais or not taxa or not bloco or not tamanho_audio or tamanho_audio % bloco:
        return None
    return CODIFICACOES_WAV.get(codigo)


def _validar_wav(dados, limites):
    if _contem_mp3_ou_m4a(dados):
        raise _nao_suportado("Assinatura de MP3 ou M4A: a transcrição automática aceita somente WAV PCM.")
    if dados[:4] != b"RIFF" or dados[8:12] != b"WAVE":
        raise AnexoRecusado("formato_audio_invalido", "O conteúdo não é um WAV (RIFF/WAVE).")
    dados, fmt, tamanho_audio = _blocos_wav(dados)
    try:
        with wave.open(BytesIO(dados)) as w:
            canais, largura, taxa, quadros = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            lidos = len(w.readframes(quadros))
    except (wave.Error, EOFError):
        codificacao = _codificacao_nao_pcm(fmt, tamanho_audio)
        if codificacao:
            raise _nao_suportado(f"WAV em codificação {codificacao}: a transcrição aceita somente PCM.") from None
        raise AnexoRecusado("audio_corrompido", "WAV corrompido ou em codificação não suportada.") from None
    if not (1 <= canais <= 2 and largura in {1, 2, 3, 4} and 8000 <= taxa <= 48000):
        raise _nao_suportado("Canais, amostra ou taxa do WAV fora do suportado (1 ou 2 canais, 8 a 48 kHz).")
    if quadros == 0 or not lidos:
        raise AnexoRecusado("audio_vazio", "WAV sem amostras de áudio.")
    if lidos != tamanho_audio:
        raise AnexoRecusado("audio_corrompido", "WAV com amostras incompletas.")
    duracao = quadros / taxa
    if duracao > limites.duracao_s:
        raise AnexoRecusado("limite_duracao", "Duração do áudio excede o limite.")
    return duracao


# --------------------------------------------------------------------------- resposta do provedor

def _tratar(texto):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", texto)).strip()


def _numero(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _tem_fala(texto):
    return any(c.isalnum() for c in texto)


def _qualidade(seg):
    m = {k: float(seg[k]) for k in ("avg_logprob", "no_speech_prob", "compression_ratio") if _numero(seg.get(k))}
    if m.get("no_speech_prob", 0) > 0.6 and m.get("avg_logprob", 0) < -1.0:
        return "sem_fala", m
    if m.get("avg_logprob", 0) < -1.0 or m.get("compression_ratio", 0) > 2.4 or m.get("no_speech_prob", 0) > 0.5:
        return "incerta", m
    return "reconhecivel", m


def _interpretar(doc, resposta, limites):
    if not isinstance(resposta, dict) or not isinstance(resposta.get("text"), str):
        raise FalhaProvedor("resposta_malformada", "Resposta do provedor sem texto interpretável.", False)
    texto = resposta["text"]
    if len(texto) > limites.caracteres_transcricao:
        raise FalhaProvedor("resposta_malformada", "Transcrição excede o limite de caracteres.", False)
    segmentos = resposta.get("segments")
    if segmentos is not None and not isinstance(segmentos, list):
        raise FalhaProvedor("resposta_malformada", "Segmentos em formato inesperado.", False)
    doc.idioma_detectado = resposta.get("language") if isinstance(resposta.get("language"), str) else None
    doc.texto_bruto, doc.texto_tratado = texto, _tratar(texto)
    teto = doc.duracao_local_s + limites.tolerancia_fim_s
    anterior, descartados = 0.0, 0
    for seg in (segmentos or [])[: limites.segmentos]:
        inicio, fim = (seg.get("start"), seg.get("end")) if isinstance(seg, dict) else (None, None)
        bruto = seg.get("text") if isinstance(seg, dict) else None
        if (not _numero(inicio) or not _numero(fim) or not isinstance(bruto, str)
                or not 0 <= inicio < min(fim, doc.duracao_local_s) or fim > teto
                or inicio < anterior - limites.tolerancia_fim_s):
            descartados += 1
            continue
        anterior = fim
        qualidade, metricas = _qualidade(seg)
        tratado = _tratar(bruto)
        doc.segmentos.append(SegmentoAudio(
            id=f"s{len(doc.segmentos) + 1}", ordem=len(doc.segmentos) + 1, inicio_s=float(inicio),
            fim_s=float(min(fim, doc.duracao_local_s)),
            texto_bruto=bruto, texto_tratado=tratado, qualidade=qualidade, metricas=metricas,
            confirmacao="ilegivel" if qualidade == "sem_fala" or not _tem_fala(tratado) else "a_confirmar"))
    if segmentos and len(segmentos) > limites.segmentos:
        doc.diagnosticos.append(problema("limite_segmentos", "Segmentos acima do limite foram ignorados."))
    if descartados:
        doc.diagnosticos.append(problema("segmento_invalido",
                                         f"{descartados} segmento(s) com intervalo ou texto inválido descartado(s); "
                                         "nenhum intervalo foi reconstruído."))
    tem_texto = _tem_fala(doc.texto_tratado)
    if (doc.segmentos or not tem_texto) and not any(s.confirmacao == "a_confirmar" for s in doc.segmentos):
        doc.diagnosticos.append(problema("sem_fala_utilizavel",
                                         "Nenhum trecho com fala utilizável. Encaminhe para escuta humana."))
    elif not doc.segmentos:
        doc.diagnosticos.append(problema("sem_segmentos",
                                         "Transcrição sem segmentos temporais válidos; trechos não localizáveis."))
    if not tem_texto:
        doc.alertas.append("O provedor não reconheceu fala no áudio.")
    if any(s.qualidade != "reconhecivel" for s in doc.segmentos):
        doc.alertas.append("Há trechos com transcrição incerta ou sem fala, a confirmar.")
    doc.alertas.append("Transcrição automática (ASR): todo conteúdo permanece a confirmar por revisão humana.")


# --------------------------------------------------------------------------- execução

def _chamar(doc, cliente, dados, limites, dormir):
    for tentativa in range(1, limites.tentativas + 1):
        doc.tentativas_provedor = tentativa
        try:
            return cliente.transcrever(dados, NOME_ENVIO, MIME_ENVIO, dict(PARAMETROS_PROVEDOR))
        except FalhaProvedor as exc:
            log.warning("ia03.audio provedor_falhou execucao=%s tipo=%s tentativa=%d",
                        doc.execucao_id, exc.tipo, tentativa)
            if not exc.retentavel or tentativa == limites.tentativas:
                raise
            dormir(limites.espera_base_s * 2 ** (tentativa - 1))
        except Exception:  # noqa: BLE001 - erro inesperado do cliente não vaza conteúdo
            log.warning("ia03.audio provedor_falhou execucao=%s tipo=erro_cliente tentativa=%d",
                        doc.execucao_id, tentativa)
            raise FalhaProvedor("erro_cliente", "Falha inesperada no cliente do provedor.", False) from None
    raise AssertionError("inalcançável")


def _limpar(doc):
    def limpar():
        doc.segmentos.clear()
        doc.texto_bruto = doc.texto_tratado = ""
    return limpar


def transcrever_anexo(caminho, anexo, *, politica=None, cliente=None, fabrica_cliente=None, ambiente=None,
                      limites=None, dormir=time.sleep):
    """Uso interno após autorização de acesso ao anexo pelo chamador (API06).

    ``politica`` e ``ambiente`` vêm do servidor. ``cliente`` permite injetar um substituto em testes;
    sem ele, ``fabrica_cliente(api_key, timeout)`` (padrão: SDK OpenAI) é usada após todas as barreiras.
    """
    limites = limites or LimitesAudio()
    ambiente = os.environ if ambiente is None else ambiente
    politica = politica or PoliticaProcessamentoExterno.do_ambiente(ambiente)
    agora = datetime.now(UTC)
    doc = DocumentoAudio(documento_id=identidade_documento("anexo_particular", anexo.id), execucao_id=uuid4(),
                         referencia_id=anexo.id, parametros=limites, iniciado_em=agora, concluido_em=agora,
                         extratores={"openai": _versao_sdk(), "wave": f"stdlib {python_version()}"},
                         parametros_provedor={k: v for k, v in PARAMETROS_PROVEDOR.items()},
                         vinculo_anexo=vinculo(anexo))
    try:
        if anexo.formato != FormatoEntrada.AUDIO:
            raise AnexoRecusado("formato_invalido", "O metadado do anexo precisa declarar áudio.")
        dados = ler_original(doc, caminho, anexo, limites.bytes_audio)
        doc.duracao_local_s = _validar_wav(dados, limites)
        doc.formato_real = "wav"
        doc.fixture_autorizada = politica.autorizar(doc.sha256)
        chave = (ambiente.get(VAR_CHAVE) or "").strip()
        if cliente is None:
            if not chave:
                raise AnexoRecusado("credencial_ausente", "Credencial do provedor não configurada.",
                                    ErroCodigo.EXTRACAO_INCOMPLETA)
            try:
                cliente = (fabrica_cliente or ClienteOpenAITranscricao)(chave, limites.timeout_s)
            except ImportError:
                raise AnexoRecusado("dependencia_ausente", "SDK do provedor não instalado.",
                                    ErroCodigo.EXTRACAO_INCOMPLETA) from None
        doc.processamento_externo = True
        log.info("ia03.audio envio_externo execucao=%s fixture=%s bytes=%d", doc.execucao_id,
                 doc.fixture_autorizada, doc.tamanho_bytes)
        _interpretar(doc, _chamar(doc, cliente, dados, limites, dormir), limites)
        if not doc.segmentos and not _tem_fala(doc.texto_tratado):
            doc.estado = "falha"  # nada foi extraído; segmentos ilegíveis, com intervalo real, ficam "parcial"
        else:
            doc.estado = "parcial" if doc.diagnosticos else "concluida"
    except (AnexoRecusado, OSError) as exc:
        _limpar(doc)()
        registrar_recusa(doc, exc)
        doc.estado = "falha"
    except FalhaProvedor as exc:
        _limpar(doc)()
        doc.alertas.clear()
        doc.diagnosticos.clear()
        doc.diagnosticos.append(problema(f"provedor_{exc.tipo}", str(exc)))
        doc.estado = "falha"
    log.info("ia03.audio concluida execucao=%s estado=%s segmentos=%d", doc.execucao_id, doc.estado,
             len(doc.segmentos))
    return finalizar(doc, caminho, limites.bytes_audio, _limpar(doc))


# --------------------------------------------------------------------------- evidência textual

_UNIDADES = {n: i for i, n in enumerate("zero um dois tres quatro cinco seis sete oito nove dez onze doze treze "
                                        "quatorze quinze dezesseis dezessete dezoito dezenove".split())}
_UNIDADES.update(uma=1, duas=2, catorze=14)
_DEZENAS = {n: i * 10 for i, n in enumerate("vinte trinta quarenta cinquenta sessenta setenta oitenta noventa".split(), 2)}
_CENTENAS = {n: i * 100 for i, n in enumerate("cento duzentos trezentos quatrocentos quinhentos seiscentos setecentos "
                                              "oitocentos novecentos".split(), 1)}


FIM_DE_FRASE = "."
EXPRESSOES_JORNADA = {("meio", "periodo"), ("meia", "jornada")}  # únicas em que "e meio/meia" não é fração


def _menor_que_mil(p, i):
    """Lê um número por extenso abaixo de mil a partir de ``p[i]``; devolve ``(valor, próximo)`` ou ``None``."""
    def apos_e(j):
        return p[j + 1] if j + 1 < len(p) and p[j] == "e" else None

    if i >= len(p):
        return None
    if p[i] == "cem":
        return 100, i + 1
    total, teto = 0, 1000
    atual, avanco = p[i], 1
    while atual is not None:
        if atual in _CENTENAS and teto == 1000:
            total, teto = total + _CENTENAS[atual], 100
        elif atual in _DEZENAS and teto >= 100:
            total, teto = total + _DEZENAS[atual], 10
        elif atual in _UNIDADES and _UNIDADES[atual] < min(teto, 20) and (teto == 1000 or _UNIDADES[atual]):
            return total + _UNIDADES[atual], i + avanco
        else:
            break
        i, avanco = i + avanco, 2
        atual = apos_e(i)
    return (total, i) if teto < 1000 else None


def _palavras(texto):
    """Palavras sem acento nem caixa; números por extenso e com separador de milhar viram algarismos.

    Nenhum número atravessa pontuação, e o fim de frase permanece como ``FIM_DE_FRASE``. Decimais
    ("2027,50", "2027 vírgula 5") formam uma só palavra e não valem como o inteiro.
    """
    plano = "".join(c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c))
    p = [t.replace(".", "") if re.fullmatch(r"[1-9][0-9]{0,2}(?:\.[0-9]{3})+", t) else t
         for t in re.findall(r"[0-9]+(?:[.,][0-9]+)+|[^\W_]+|[.!?;:,\u2026]", plano)]
    saida, i = [], 0
    while i < len(p):
        if re.fullmatch(r"[0-9]{1,3}", p[i]) and p[i + 1:i + 2] == ["mil"]:
            lido = int(p[i]), i + 1
        else:
            lido = (1, i) if p[i] == "mil" else _menor_que_mil(p, i)
        if lido is None:
            saida.append(p[i])
            i += 1
            continue
        valor, fim = lido
        if valor and fim < len(p) and p[fim] == "mil":
            valor, fim = valor * 1000, fim + 1
            resto = _menor_que_mil(p, fim + (fim < len(p) and p[fim] == "e"))
            if resto and resto[0]:
                valor, fim = valor + resto[0], resto[1]
        # "um"/"uma" isolado costuma ser artigo, não quantidade.
        saida.append(p[i] if p[i:fim] in (["um"], ["uma"]) else str(valor))
        i = fim
    final = []
    for k, t in enumerate(saida):
        if t in {".", "!", "?", ";", "…"}:
            t = FIM_DE_FRASE
        elif t in {",", ":"}:
            continue
        numero, artigo = t[0].isdigit(), t in {"um", "uma"}
        if len(final) > 1 and final[-1] in {"virgula", "ponto"} and (
                final[-2][0].isdigit() and (numero or artigo) or final[-2] in {"um", "uma"} and numero):
            # Ao lado do separador decimal, "um"/"uma" é algarismo; na dúvida, o inteiro não é extraído.
            final[-2:] = [f"{'1' if final[-2] in {'um', 'uma'} else final[-2]},{'1' if artigo else t}"]
        elif (t in {"meio", "meia"} and len(final) > 1 and final[-1] == "e" and final[-2].isdigit()
              and (t, "".join(saida[k + 1:k + 2])) not in EXPRESSOES_JORNADA):
            final[-2:] = [f"{final[-2]},5"]
        else:
            final.append(t)
    return final


def _fundamentado(valor, texto):
    """O valor consta do texto, como sequência de palavras inteiras, após normalização legítima."""
    if isinstance(valor, bool) or not isinstance(valor, (str, int)):
        return False
    procurado = [str(valor)] if isinstance(valor, int) else _palavras(valor)
    while procurado and procurado[-1] == FIM_DE_FRASE:
        procurado.pop()
    palavras = _palavras(texto)
    return bool(procurado) and any(palavras[i:i + len(procurado)] == procurado
                                   for i in range(len(palavras) - len(procurado) + 1))


# --------------------------------------------------------------------------- contrato v1

def adaptar_anexo_audio(doc, anexo, campos=()):
    sem_hash, divergente = conferir_vinculo(doc, anexo, FormatoEntrada.AUDIO, VERSAO_EXTRACAO_AUDIO,
                                            vazio=not doc.segmentos and not doc.texto_bruto)

    def adaptar(c):
        seg = next((s for s in doc.segmentos if s.id == c.elemento), None)
        if seg is None:
            raise ValueError("Segmento de origem inexistente; intervalo não é inventado.")
        if c.estado not in {EstadoCampo.A_CONFIRMAR, EstadoCampo.ILEGIVEL}:
            raise ValueError("Conteúdo de ASR exige estado a_confirmar ou ilegivel.")
        if seg.confirmacao == "ilegivel" and c.estado != EstadoCampo.ILEGIVEL:
            raise ValueError("Segmento ilegível não fundamenta campo a confirmar.")
        if c.valor is not None and not _fundamentado(c.valor, seg.texto_tratado):
            raise ValueError("Valor sem evidência textual no segmento de origem.")
        return campo_v1(c, OrigemExtracaoV1(
            anexo_id=anexo.id, formato=FormatoEntrada.AUDIO, inicio_segundos=seg.inicio_s, fim_segundos=seg.fim_s,
            localizador=f"segmento {seg.id}, {seg.inicio_s:.2f}–{seg.fim_s:.2f} s, {MODELO}"))

    convertidos = [adaptar(c) for c in campos] if doc.estado != "falha" else []
    metodo = f"openai:{MODELO}" if doc.processamento_externo else "validação_audio"
    return montar_extracao(doc, anexo, metodo, convertidos, doc.alertas, sem_hash, divergente)


def conceitos_audio_qa01(doc):
    """Conceitos da QA-ENT-02, buscados *depois* da transcrição. Nada disso é enviado ao modelo."""
    campos = {}
    for s in doc.segmentos:
        if s.confirmacao != "a_confirmar":
            continue
        if _fundamentado("matrícula", s.texto_tratado):
            campos.setdefault("servico_mencionado", CampoMidia("servico_mencionado", "matrícula",
                                                              EstadoCampo.A_CONFIRMAR, s.id))
        if _fundamentado(2027, s.texto_tratado):
            campos.setdefault("ciclo", CampoMidia("ciclo", 2027, EstadoCampo.A_CONFIRMAR, s.id))
    return list(campos.values())
