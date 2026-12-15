"""Artefatos internos da IA02."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, ConfigDict, Field, PrivateAttr

from app.contracts.v1.base import HashSHA256, ModeloEstrito
from app.contracts.v1.enums import ErroCodigo, FormatoEntrada

VERSAO_EXTRACAO = 3
BBox = tuple[float, float, float, float]
Estado = Literal["concluida", "parcial", "falha"]
Metodo = Literal["pdfplumber", "tesseract"]


class ModeloInterno(ModeloEstrito):
    model_config = ConfigDict(strict=True)


class Limites(ModeloInterno):
    bytes_pdf: Annotated[int, Field(gt=0)] = 25 * 1024 * 1024
    paginas: Annotated[int, Field(gt=0)] = 120
    caracteres_pagina: Annotated[int, Field(gt=0)] = 50_000
    caracteres_documento: Annotated[int, Field(gt=0)] = 400_000
    objetos_pagina: Annotated[int, Field(gt=0)] = 1_500
    dpi_ocr: Annotated[int, Field(ge=72, le=400)] = 280
    pixels_render: Annotated[int, Field(gt=0)] = 12_000_000
    pixels_imagem_embutida: Annotated[int, Field(gt=0)] = 30_000_000
    lado_ocr: Annotated[int, Field(ge=128, le=2400)] = 2000
    pixels_ocr: Annotated[int, Field(gt=0)] = 4_000_000
    bytes_temporarios_ocr: Annotated[int, Field(gt=0)] = 8 * 1024 * 1024
    regioes_ocr_pagina: Annotated[int, Field(gt=0)] = 12
    tentativas_ocr_regiao: Annotated[int, Field(ge=1, le=2)] = 2
    timeout_ocr_s: Annotated[float, Field(gt=0)] = 20.0
    orcamento_ocr_s: Annotated[float, Field(gt=0)] = 240.0


class Diagnostico(ModeloInterno):
    codigo: ErroCodigo
    tipo: str
    mensagem: str
    pagina: Annotated[int, Field(ge=1)] | None = None
    elemento_id: str | None = None
    bbox: BBox | None = None


class VinculoAnexo(ModeloInterno):
    protocolo: str
    formato: FormatoEntrada
    sha256: HashSHA256
    tamanho_bytes: int


class Glifo(ModeloInterno):
    texto: str
    bbox: BBox
    fonte: str


class Palavra(ModeloInterno):
    texto: str
    bbox: BBox
    confianca: float | None = None


class ComparacaoOCR(ModeloInterno):
    texto_nativo: str
    bbox_nativo: BBox
    similaridade: float
    motivo: Literal["duplicado_nativo", "divergencia_ocr_nativo"]
    apenas_nativo: list[str] = Field(default_factory=list)
    apenas_ocr: list[str] = Field(default_factory=list)


class Bloco(ModeloInterno):
    id: str
    pagina: Annotated[int, Field(ge=1)]
    metodo: Metodo
    bbox: BBox
    ordem: int = 0
    coluna: int | None = None
    texto_bruto: str
    texto_tratado: str
    palavras: list[Palavra] = Field(default_factory=list)
    confirmacao: Literal["observado", "a_confirmar", "ilegivel"]
    # Apenas OCR. Reconhecível e incerta seguem a_confirmar; nenhuma das duas comprova exatidão.
    qualidade_ocr: Literal["reconhecivel", "incerta", "ilegivel", "ruido", "lacuna"] | None = None
    descarte: str | None = None
    regiao_id: str | None = None
    tabela_id: str | None = None
    comparacao_ocr: ComparacaoOCR | None = None
    transformacoes: list[str] = Field(default_factory=list)


class TentativaOCR(ModeloInterno):
    psm: int
    dpi: int
    pixels: tuple[int, int]
    preparo: str
    blocos: list[Bloco] = Field(default_factory=list)
    erro: Diagnostico | None = None


class Regiao(ModeloInterno):
    id: str
    bbox: BBox
    pixels_origem: tuple[int, int] | None = None
    repeticoes: int = 1
    selecao: str
    leitura: Literal["a_confirmar", "parcial", "ilegivel", "redundante", "falha"] | None = None
    tentativas: list[TentativaOCR] = Field(default_factory=list)


class Tabela(ModeloInterno):
    id: str
    pagina: Annotated[int, Field(ge=1)]
    bbox: BBox
    metodo: Metodo = "pdfplumber"
    ordem: int = 0
    coluna: int | None = None
    linhas_brutas: list[list[str | None]]
    linhas_tratadas: list[list[str | None]]
    celulas: list[list[BBox | None]]
    conferencia: Literal["coerente_espacialmente", "revisao_necessaria"]
    alertas: list[str] = Field(default_factory=list)


class Pagina(ModeloInterno):
    numero: Annotated[int, Field(ge=1)]
    largura: float | None = None
    altura: float | None = None
    rotacao: int | None = None
    bbox: BBox | None = None
    classificacao: Literal["textual", "digitalizada", "mista", "vazia"] | None = None
    metodos: list[Metodo] = Field(default_factory=list)
    colunas: list[BBox] = Field(default_factory=list)
    estado: Estado = "concluida"
    texto_bruto: str = ""
    texto_tratado: str = ""
    glifos: list[Glifo] = Field(default_factory=list)
    palavras_nativas: list[Palavra] = Field(default_factory=list)
    blocos: list[Bloco] = Field(default_factory=list)
    tabelas: list[Tabela] = Field(default_factory=list)
    imagens: list[Regiao] = Field(default_factory=list)
    diagnosticos: list[Diagnostico] = Field(default_factory=list)
    alertas: list[str] = Field(default_factory=list)


class Documento(ModeloInterno):
    documento_id: str
    execucao_id: UUID
    origem: Literal["acervo_institucional", "anexo_particular"]
    referencia_id: str
    versao_documento: str | None = None
    versao_extracao: int = VERSAO_EXTRACAO
    sha256: HashSHA256 | None = None
    hash_preservado: bool | None = None
    tamanho_bytes: int | None = None
    paginas_total: int | None = None
    extratores: dict[str, str]
    parametros: Limites
    iniciado_em: AwareDatetime
    concluido_em: AwareDatetime
    estado: Estado = "falha"
    inspecao: bool = False
    vinculo_anexo: VinculoAnexo | None = None
    autorizado_ia01: bool | None = None
    _comprovante_ia01: bytes | None = PrivateAttr(default=None)
    paginas: list[Pagina] = Field(default_factory=list)
    diagnosticos: list[Diagnostico] = Field(default_factory=list)
