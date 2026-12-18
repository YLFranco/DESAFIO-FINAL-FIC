"""Valida e guarda originais privados imutaveis, sem executar seu conteudo."""

import csv
import hashlib
from io import BytesIO, StringIO
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
from uuid import UUID, uuid4
import wave
import xml.etree.ElementTree as ET
import zipfile
import zlib

from sqlalchemy import select
from pydantic import ValidationError

from app.contracts.v1 import AnexoV1
from app.contracts.v1.enums import FormatoEntrada
from app.persistence.models import Anexo, Evento, Idempotencia, utc_now
from app.persistence.repository import canonico, IDENTIFICADOR
from .auth import AcessoRecusado
from .permissions import autorizar_solicitacao

LIMITE_BYTES = 10 * 1024 * 1024
TIPOS = {
    "txt": (FormatoEntrada.TEXTO, "text/plain"),
    "json": (FormatoEntrada.JSON, "application/json"),
    "csv": (FormatoEntrada.CSV, "text/csv"),
    "xlsx": (FormatoEntrada.XLSX, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "docx": (FormatoEntrada.DOCX, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "wav": (FormatoEntrada.AUDIO, "audio/wav"),
    "mp3": (FormatoEntrada.AUDIO, "audio/mpeg"),
    "m4a": (FormatoEntrada.AUDIO, "audio/mp4"),
    "pdf": (None, "application/pdf"),
}


class ArquivoInvalido(ValueError):
    """Recusa localizada ao arquivo, sem detalhes de infraestrutura."""


def _json_objeto(pares):
    resultado = {}
    for chave, valor in pares:
        if chave in resultado:
            raise ArquivoInvalido("O JSON possui chaves duplicadas.")
        resultado[chave] = valor
    return resultado


def _json_finito(valor, nivel=0):
    if nivel > 40:
        raise ArquivoInvalido("A estrutura JSON excede o limite de profundidade.")
    if isinstance(valor, float) and not math.isfinite(valor):
        raise ArquivoInvalido("O JSON possui numero nao finito.")
    if isinstance(valor, (dict, list)):
        for item in (valor.values() if isinstance(valor, dict) else valor):
            _json_finito(item, nivel + 1)


def _xml_pacote(conteudo, extensao):
    principal = "word/document.xml" if extensao == "docx" else "xl/workbook.xml"
    esperado = "document" if extensao == "docx" else "workbook"
    with zipfile.ZipFile(BytesIO(conteudo)) as pacote:
        infos = pacote.infolist()
        nomes = [i.filename for i in infos]
        if len(infos) > 2048 or len(nomes) != len(set(nomes)) or sum(i.file_size for i in infos) > 50 * 1024 * 1024:
            raise ArquivoInvalido("O pacote Office excede os limites ou possui entradas duplicadas.")
        for info in infos:
            path = PurePosixPath(info.filename)
            if (path.is_absolute() or ".." in path.parts or "\\" in info.filename or info.flag_bits & 1
                    or info.file_size > 10 * 1024 * 1024 or (info.external_attr >> 16) & 0o170000 == 0o120000
                    or "vbaproject" in info.filename.lower()):
                raise ArquivoInvalido("O pacote Office possui entrada nao permitida.")
        if principal not in nomes or "[Content_Types].xml" not in nomes or pacote.testzip() is not None:
            raise ArquivoInvalido("O pacote Office esta incompleto ou corrompido.")
        for nome in (principal, "[Content_Types].xml"):
            dados = pacote.read(nome).decode("utf-8-sig")
            if "\x00" in dados or "<!DOCTYPE" in dados.upper() or "<!ENTITY" in dados.upper():
                raise ArquivoInvalido("XML com declaracoes externas nao e aceito.")
            raiz = ET.fromstring(dados)
            if nome == principal and raiz.tag.rsplit("}", 1)[-1] != esperado:
                raise ArquivoInvalido("O conteudo Office nao corresponde ao formato declarado.")


def validar_arquivo(nome, formato, conteudo, sha_declarado):
    if (not isinstance(nome, str) or not 1 <= len(nome) <= 255 or nome in {".", ".."}
            or any(c in nome for c in ("/", "\\")) or any(ord(c) < 32 for c in nome)):
        raise ArquivoInvalido("Nome de arquivo invalido.")
    if not conteudo or len(conteudo) > LIMITE_BYTES:
        raise ArquivoInvalido("O arquivo deve ter de 1 byte a 10 MiB.")
    if not isinstance(sha_declarado, str) or not re.fullmatch(r"[0-9a-f]{64}", sha_declarado):
        raise ArquivoInvalido("Informe o SHA-256 dos bytes originais.")
    if hashlib.sha256(conteudo).hexdigest() != sha_declarado:
        raise ArquivoInvalido("O hash declarado nao corresponde ao arquivo.")
    extensao = nome.rsplit(".", 1)[-1].lower() if "." in nome else ""
    tipo = TIPOS.get(extensao)
    pdf = formato in {FormatoEntrada.PDF_TEXTUAL, FormatoEntrada.PDF_DIGITALIZADO}
    if tipo is None or (extensao == "pdf" and not pdf) or (extensao != "pdf" and formato != tipo[0]):
        raise ArquivoInvalido("Extensao e formato declarado nao correspondem.")
    try:
        if extensao == "pdf":
            if not re.match(rb"%PDF-[12]\.[0-9]\s", conteudo):
                raise ArquivoInvalido("Assinatura PDF invalida.")
            fim = re.search(rb"startxref\s+([0-9]{1,20})\s+%%EOF\s*$", conteudo[-2048:])
            offset = int(fim[1]) if fim else -1
            if not 0 < offset < len(conteudo) or not re.match(rb"\s*(?:xref\b|[0-9]+\s+[0-9]+\s+obj\b)", conteudo[offset:offset+80]):
                raise ArquivoInvalido("Estrutura PDF incompleta ou corrompida.")
        elif extensao in {"docx", "xlsx"}:
            _xml_pacote(conteudo, extensao)
        elif extensao in {"txt", "csv", "json"}:
            texto = conteudo.decode("utf-8-sig")
            if "\x00" in texto or not texto.strip():
                raise ArquivoInvalido("Texto vazio ou com bytes invalidos.")
            if extensao == "json":
                objeto = json.loads(texto, object_pairs_hook=_json_objeto,
                                    parse_constant=lambda _: (_ for _ in ()).throw(ArquivoInvalido("Numero JSON invalido.")))
                _json_finito(objeto)
            elif extensao == "csv":
                delimitador = ";" if ";" in texto.splitlines()[0] else ","
                linhas = csv.reader(StringIO(texto), delimiter=delimitador, strict=True)
                primeira = next(linhas)
                if not primeira or len(primeira) > 200 or len(primeira) != len(set(primeira)):
                    raise ArquivoInvalido("Cabecalho CSV invalido ou duplicado.")
                total = 0
                for linha in linhas:
                    total += 1
                    if total > 10_000 or len(linha) != len(primeira):
                        raise ArquivoInvalido("Quantidade ou estrutura de registros CSV invalida.")
        elif extensao == "wav":
            with wave.open(BytesIO(conteudo)) as audio:
                if audio.getnframes() <= 0 or audio.getnchannels() not in {1, 2}:
                    raise ArquivoInvalido("Audio WAV sem amostras validas.")
                esperado = audio.getnframes() * audio.getnchannels() * audio.getsampwidth()
                if len(audio.readframes(audio.getnframes())) != esperado:
                    raise ArquivoInvalido("Audio WAV truncado.")
        elif extensao == "mp3":
            if len(conteudo) < 16 or not (conteudo.startswith(b"ID3") or conteudo[0] == 255 and conteudo[1] & 224 == 224):
                raise ArquivoInvalido("Assinatura MP3 invalida.")
        elif extensao == "m4a":
            if len(conteudo) < 16 or conteudo[4:8] != b"ftyp":
                raise ArquivoInvalido("Assinatura M4A invalida.")
    except ArquivoInvalido:
        raise
    except (ValueError, OSError, UnicodeError, RecursionError, StopIteration, csv.Error, zipfile.BadZipFile,
            ET.ParseError, wave.Error, EOFError, zlib.error, RuntimeError, NotImplementedError):
        raise ArquivoInvalido("O conteudo nao corresponde a um arquivo valido neste formato.") from None
    return tipo[1]


class ArquivosPrivados:
    def __init__(self, raiz):
        original = Path(raiz).absolute()
        if original.is_symlink():
            raise ArquivoInvalido("Raiz privada nao pode ser um link.")
        self.raiz = original.resolve()
        codigo = Path(__file__).resolve().parents[1]
        if self.raiz == codigo.parent or self.raiz.is_relative_to(codigo) or self.raiz.is_relative_to(codigo.parent / "ui"):
            raise ArquivoInvalido("Os anexos precisam ficar fora do codigo e das areas publicas.")

    def caminho_anexo(self, identificador):
        try:
            if str(UUID(identificador)) != identificador:
                raise ValueError
        except (ValueError, AttributeError):
            raise ArquivoInvalido("Identificador de anexo invalido.") from None
        pasta = self.raiz / "anexos"
        if pasta.is_symlink():
            raise ArquivoInvalido("Diretorio de anexos invalido.")
        return pasta / (identificador + ".bin")

    def gravar(self, identificador, conteudo):
        caminho = self.caminho_anexo(identificador)
        caminho.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(caminho, flags, 0o600)
        with os.fdopen(descriptor, "wb") as saida:
            saida.write(conteudo)
            saida.flush()
            os.fsync(saida.fileno())

    def ler(self, anexo):
        caminho = self.caminho_anexo(anexo.id)
        if caminho.is_symlink():
            raise ArquivoInvalido("Original privado indisponivel.")
        try:
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(caminho, flags), "rb") as entrada:
                dados = entrada.read(LIMITE_BYTES + 1)
        except OSError:
            raise ArquivoInvalido("Original privado indisponivel.") from None
        if len(dados) != anexo.tamanho_bytes or hashlib.sha256(dados).hexdigest() != anexo.sha256:
            raise ArquivoInvalido("Original privado nao passou na verificacao de integridade.")
        return dados


def guardar_anexo(database, arquivos, pessoa, protocolo, nome, formato, conteudo, sha, chave, *,
                 ao_registrar=None, ao_reenviar=None):
    try:
        chave = IDENTIFICADOR.validate_python(chave)
    except ValidationError:
        raise ArquivoInvalido("Chave de idempotencia invalida.") from None
    mime = validar_arquivo(nome, formato, conteudo, sha)
    payload_hash = hashlib.sha256(canonico(dict(nome=nome, formato=formato, sha=sha, tamanho=len(conteudo))).encode()).hexdigest()
    with database.transaction() as session:
        pedido = autorizar_solicitacao(session, pessoa, protocolo, escrita=True)
        operacao = "upload:" + protocolo
        anterior = session.scalar(select(Idempotencia).where(
            Idempotencia.titular_id == pessoa.id, Idempotencia.operacao == operacao, Idempotencia.chave == chave))
        if anterior is not None:
            if anterior.payload_sha256 != payload_hash:
                raise AcessoRecusado("Chave de reenvio utilizada com outro arquivo.", 409)
            item = AnexoV1.model_validate(anterior.resultado)
            if ao_reenviar is not None:
                ao_reenviar(session, pedido, item.id)
            return item, True
        item = AnexoV1(id=str(uuid4()), protocolo=protocolo, formato=formato, nome_original=nome,
                       tipo_mime=mime, tamanho_bytes=len(conteudo), sha256=sha, recebido_em=utc_now())
        # Publica bytes completos antes dos metadados. Falhas deixam somente orfaos,
        # nunca registro que aponte para um arquivo incompleto. Nao altera/apaga originais.
        arquivos.gravar(item.id, conteudo)
        payload = item.model_dump(mode="json")
        session.add(Anexo(id=item.id, protocolo=protocolo, formato=formato, sha256=sha,
                          tamanho_bytes=len(conteudo), payload=payload, recebido_em=item.recebido_em))
        session.add(Idempotencia(titular_id=pessoa.id, operacao=operacao, chave=chave,
                                payload_sha256=payload_hash, resultado=payload, concluida_em=utc_now()))
        session.add(Evento(protocolo=protocolo, ator_id=pessoa.id, tipo="anexo_registrado",
                           detalhes={"anexo_id": item.id}, instante=utc_now()))
        if ao_registrar is not None:
            session.flush()
            ao_registrar(session, pedido, item.id)
    return item, False
