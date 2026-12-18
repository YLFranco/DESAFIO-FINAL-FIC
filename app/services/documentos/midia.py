"""Identidade, integridade e adaptação comuns aos anexos DOCX e de áudio (IA03).

Reproduz as barreiras da IA02 (``pdf.py``/``adaptadores.py``) sem alterá-las: os bytes são lidos
uma única vez em memória, o hash é calculado sobre esses mesmos bytes e o original é conferido
de novo ao final. A adaptação ao contrato v1 aceita uma falha de integridade só no formato exato
produzido pelo extrator; resultado aproveitável com integridade divergente é recusado.
"""

import hashlib
import stat
from dataclasses import dataclass
from datetime import UTC, datetime

from app.contracts.v1.enums import ErroCodigo, EstadoCampo
from app.contracts.v1.models import CampoExtraidoV1, DetalheErroV1, ErroV1, ExtracaoV1

from .modelos import VinculoAnexo
from .ocr import problema
from .pdf import identidade_documento


class AnexoRecusado(ValueError):
    def __init__(self, tipo, mensagem, codigo=ErroCodigo.ARQUIVO_INVALIDO):
        super().__init__(mensagem)
        self.tipo = tipo
        self.codigo = codigo


@dataclass(frozen=True)
class CampoMidia:
    """Campo local apontando para um elemento DOCX (``elemento``) ou segmento de áudio."""
    nome: str
    valor: str | int | None
    estado: EstadoCampo
    elemento: str


def vinculo(anexo):
    return VinculoAnexo(protocolo=anexo.protocolo, formato=anexo.formato,
                        sha256=anexo.sha256, tamanho_bytes=anexo.tamanho_bytes)


def _ler_limitado(caminho, limite):
    info = caminho.stat()
    if not stat.S_ISREG(info.st_mode):
        raise AnexoRecusado("arquivo_invalido", "A origem precisa ser um arquivo regular.")
    if info.st_size > limite:
        raise AnexoRecusado("limite_bytes", "Tamanho do arquivo excede o limite.")
    with caminho.open("rb") as arquivo:
        dados = arquivo.read(limite + 1)
    if len(dados) > limite:
        raise AnexoRecusado("limite_bytes", "Tamanho do arquivo excede o limite.")
    return dados


def ler_original(doc, caminho, anexo, limite):
    """Lê os bytes, registra hash/tamanho observados e confere com os metadados declarados."""
    dados = _ler_limitado(caminho, limite)
    doc.sha256, doc.tamanho_bytes = hashlib.sha256(dados).hexdigest(), len(dados)
    doc.documento_id = identidade_documento(doc.origem, doc.referencia_id, doc.sha256)
    if not dados:
        raise AnexoRecusado("arquivo_vazio", "Arquivo vazio.")
    if doc.sha256 != anexo.sha256 or doc.tamanho_bytes != anexo.tamanho_bytes:
        raise AnexoRecusado("integridade_divergente", "Hash ou tamanho não corresponde à referência.")
    return dados


def registrar_recusa(doc, exc):
    if isinstance(exc, AnexoRecusado):
        doc.diagnosticos.append(problema(exc.tipo, str(exc), codigo=exc.codigo))
    elif isinstance(exc, OSError):
        doc.diagnosticos.append(problema("arquivo_indisponivel", "Arquivo inacessível ou inexistente.",
                                         codigo=ErroCodigo.ARQUIVO_INVALIDO))
    else:
        raise exc


def finalizar(doc, caminho, limite, limpar):
    """Confere se o original permaneceu o mesmo durante o processamento."""
    if doc.sha256 is not None:
        try:
            doc.hash_preservado = hashlib.sha256(_ler_limitado(caminho, limite)).hexdigest() == doc.sha256
        except (OSError, AnexoRecusado):
            doc.hash_preservado = False
        if not doc.hash_preservado:
            doc.diagnosticos.append(problema("original_alterado", "Integridade final do original divergente.",
                                             codigo=ErroCodigo.ARQUIVO_INVALIDO))
            limpar()
            doc.estado = "falha"
    doc.concluido_em = datetime.now(UTC)
    return doc


def _falha_integridade(doc, anexo, vazio):
    return (doc.estado == "falha" and vazio and doc.hash_preservado is True
            and doc.tamanho_bytes is not None
            and (anexo.sha256 != doc.sha256 or anexo.tamanho_bytes != doc.tamanho_bytes)
            and [(d.codigo, d.tipo, d.pagina) for d in doc.diagnosticos]
            in ([(ErroCodigo.ARQUIVO_INVALIDO, "integridade_divergente", None)],
                # Arquivo vazio: o contrato exige tamanho declarado >= 1, logo é divergência legítima.
                [(ErroCodigo.ARQUIVO_INVALIDO, "arquivo_vazio", None)] if doc.tamanho_bytes == 0 else None))


def conferir_vinculo(doc, anexo, formato, versao, vazio):
    """Devolve ``(sem_hash, divergente)`` ou recusa a adaptação."""
    if (doc.origem != "anexo_particular" or anexo.origem != "anexo_particular"
            or doc.referencia_id != anexo.id or anexo.formato != formato or doc.versao_extracao != versao):
        raise ValueError("Extração e anexo precisam pertencer ao mesmo contexto, formato e versão.")
    if (doc.vinculo_anexo != vinculo(anexo)
            or doc.documento_id != identidade_documento(doc.origem, anexo.id, doc.sha256)):
        raise ValueError("Identidade do anexo não corresponde à extração.")
    sem_hash = doc.sha256 is None
    divergente = not sem_hash and _falha_integridade(doc, anexo, vazio)
    if sem_hash:
        if doc.estado != "falha":
            raise ValueError("Resultado extraído exige verificação de hash.")
    elif (anexo.sha256 != doc.sha256 or anexo.tamanho_bytes != doc.tamanho_bytes
          or doc.hash_preservado is not True) and not divergente:
        raise ValueError("Integridade do anexo não corresponde à extração.")
    return sem_hash, divergente


def montar_extracao(doc, anexo, metodo, campos, alertas, sem_hash, divergente):
    erro = None
    if doc.estado != "concluida":
        codigo = ErroCodigo.EXTRACAO_INCOMPLETA
        if doc.estado == "falha" and any(d.codigo == ErroCodigo.ARQUIVO_INVALIDO for d in doc.diagnosticos):
            codigo = ErroCodigo.ARQUIVO_INVALIDO
        erro = ErroV1(codigo=codigo, mensagem="Processamento do anexo incompleto ou inválido.",
                      correlacao_id=doc.execucao_id,
                      detalhes=[DetalheErroV1(local=["anexo", d.elemento_id] if d.elemento_id else ["anexo"],
                                              tipo=d.tipo, mensagem=d.mensagem) for d in doc.diagnosticos])
    alertas = list(alertas)
    if sem_hash:
        alertas.append("O hash dos bytes não pôde ser verificado. O erro está vinculado aos metadados da solicitação.")
    if divergente:
        alertas.append("Os bytes observados divergem do hash ou tamanho declarados. Nenhum campo foi extraído.")
    return ExtracaoV1(id=str(doc.execucao_id), anexo_id=anexo.id, formato=anexo.formato,
                      versao=doc.versao_extracao, metodo=metodo, extraida_em=doc.concluido_em,
                      estado=doc.estado, campos=list(campos) if doc.estado != "falha" else [],
                      alertas=alertas, erro=erro)


def campo_v1(c, origem):
    return CampoExtraidoV1(nome=c.nome, valor=c.valor, estado=c.estado, origem=origem)
