"""Artefatos internos da IA03: DOCX e áudio.

Ficam separados dos modelos da IA02 para não alterar a versão de extração dos PDFs.
"""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from app.contracts.v1.base import HashSHA256
from app.contracts.v1.enums import FormatoEntrada

from .modelos import Diagnostico, ModeloInterno, VinculoAnexo

VERSAO_EXTRACAO_DOCX = 1
VERSAO_EXTRACAO_AUDIO = 1
Estado = Literal["concluida", "parcial", "falha"]


class LimitesDocx(ModeloInterno):
    bytes_docx: Annotated[int, Field(gt=0)] = 10 * 1024 * 1024
    membros: Annotated[int, Field(gt=0)] = 300
    bytes_descompactados: Annotated[int, Field(gt=0)] = 60 * 1024 * 1024
    bytes_membro_xml: Annotated[int, Field(gt=0)] = 20 * 1024 * 1024
    razao_compressao: Annotated[float, Field(gt=1)] = 120.0
    profundidade_xml: Annotated[int, Field(gt=0)] = 80
    elementos_xml: Annotated[int, Field(gt=0)] = 400_000
    caracteres_documento: Annotated[int, Field(gt=0)] = 400_000
    elementos_corpo: Annotated[int, Field(gt=0)] = 20_000
    celulas_tabela: Annotated[int, Field(gt=0)] = 20_000


class CelulaDocx(ModeloInterno):
    linha: Annotated[int, Field(ge=1)]
    coluna: Annotated[int, Field(ge=1)]
    texto_bruto: str | None
    texto_tratado: str | None
    # origem: célula com conteúdo; continuacao_*: posição coberta por mescla, sem texto próprio.
    mescla: Literal["origem", "continuacao_horizontal", "continuacao_vertical"] | None = None
    origem: tuple[int, int] | None = None
    colunas_ocupadas: Annotated[int, Field(ge=1)] = 1


class ElementoDocx(ModeloInterno):
    id: str
    tipo: Literal["paragrafo", "tabela"]
    ordem: Annotated[int, Field(ge=1)]
    indice_tipo: Annotated[int, Field(ge=1)]
    localizador: str
    estilo: str | None = None
    texto_bruto: str = ""
    texto_tratado: str = ""
    celulas: list[list[CelulaDocx]] = Field(default_factory=list)
    alertas: list[str] = Field(default_factory=list)


class DocumentoDocx(ModeloInterno):
    documento_id: str
    execucao_id: UUID
    origem: Literal["anexo_particular"] = "anexo_particular"
    referencia_id: str
    versao_extracao: int = VERSAO_EXTRACAO_DOCX
    sha256: HashSHA256 | None = None
    hash_preservado: bool | None = None
    tamanho_bytes: int | None = None
    extratores: dict[str, str]
    parametros: LimitesDocx
    iniciado_em: AwareDatetime
    concluido_em: AwareDatetime
    estado: Estado = "falha"
    vinculo_anexo: VinculoAnexo
    elementos: list[ElementoDocx] = Field(default_factory=list)
    texto_bruto: str = ""
    texto_tratado: str = ""
    diagnosticos: list[Diagnostico] = Field(default_factory=list)
    alertas: list[str] = Field(default_factory=list)


class LimitesAudio(ModeloInterno):
    # 25 MB é o teto documentado para upload na API de transcrição.
    bytes_audio: Annotated[int, Field(gt=0, le=25 * 1024 * 1024)] = 25 * 1024 * 1024
    duracao_s: Annotated[float, Field(gt=0, le=3600)] = 600.0
    timeout_s: Annotated[float, Field(gt=0, le=300)] = 60.0
    tentativas: Annotated[int, Field(ge=1, le=3)] = 2
    espera_base_s: Annotated[float, Field(ge=0, le=10)] = 1.0
    tolerancia_fim_s: Annotated[float, Field(ge=0, le=5)] = 0.5
    caracteres_transcricao: Annotated[int, Field(gt=0)] = 100_000
    segmentos: Annotated[int, Field(gt=0)] = 5_000


class SegmentoAudio(ModeloInterno):
    id: str
    ordem: Annotated[int, Field(ge=1)]
    inicio_s: Annotated[float, Field(ge=0)]
    fim_s: Annotated[float, Field(gt=0)]
    texto_bruto: str
    texto_tratado: str
    # ASR nunca é "observado": todo trecho segue a_confirmar; "incerta" sinaliza métricas ruins.
    confirmacao: Literal["a_confirmar", "ilegivel"] = "a_confirmar"
    qualidade: Literal["reconhecivel", "incerta", "sem_fala"]
    metricas: dict[str, float] = Field(default_factory=dict)


class DocumentoAudio(ModeloInterno):
    documento_id: str
    execucao_id: UUID
    origem: Literal["anexo_particular"] = "anexo_particular"
    referencia_id: str
    versao_extracao: int = VERSAO_EXTRACAO_AUDIO
    sha256: HashSHA256 | None = None
    hash_preservado: bool | None = None
    tamanho_bytes: int | None = None
    formato_real: Literal["wav"] | None = None
    duracao_local_s: float | None = None
    extratores: dict[str, str]
    parametros: LimitesAudio
    parametros_provedor: dict[str, str | float | list[str]] = Field(default_factory=dict)
    processamento_externo: bool = False
    fixture_autorizada: str | None = None
    tentativas_provedor: int = 0
    iniciado_em: AwareDatetime
    concluido_em: AwareDatetime
    estado: Estado = "falha"
    vinculo_anexo: VinculoAnexo
    idioma_detectado: str | None = None
    texto_bruto: str = ""
    texto_tratado: str = ""
    segmentos: list[SegmentoAudio] = Field(default_factory=list)
    diagnosticos: list[Diagnostico] = Field(default_factory=list)
    alertas: list[str] = Field(default_factory=list)


__all__ = ["CelulaDocx", "DocumentoAudio", "DocumentoDocx", "ElementoDocx", "FormatoEntrada", "LimitesAudio",
           "LimitesDocx", "SegmentoAudio", "VERSAO_EXTRACAO_AUDIO", "VERSAO_EXTRACAO_DOCX"]
