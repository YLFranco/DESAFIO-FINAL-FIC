"""Modelos internos da IA04. O contrato público continua sendo FonteV1."""

from typing import Annotated, Literal, Protocol

from pydantic import Field, HttpUrl

from app.contracts.v1.base import AnoLetivo, DataISO, HashSHA256, Identificador, Texto
from app.contracts.v1.enums import Categoria, EstadoFonte
from app.contracts.v1.models import FonteV1
from app.services.documentos.modelos import ModeloInterno

Natureza = Literal["operacional", "ficticio"]


class ErroIndice(Exception):
    """Falha do índice com mensagem própria para o operador."""


class ErroAutorizacao(ErroIndice):
    """Autorização ausente, inconsistente ou impossível de conferir."""


class IndiceIndisponivel(ErroIndice):
    """O índice ainda não foi construído neste diretório."""


class IndiceDesatualizado(ErroIndice):
    """Modelo, dimensão ou chunking diferentes exigem reconstrução."""


class FonteAutorizada(ModeloInterno):
    """Decisão vigente da curadoria. É a única origem dos metadados documentais do índice."""

    id: Identificador
    titulo: Texto
    orgao: Texto
    versao: Texto
    sha256: HashSHA256
    servicos: Annotated[frozenset[Categoria], Field(min_length=1)]
    ano_letivo: AnoLetivo | None
    url: HttpUrl | None
    data_acesso: DataISO

    @property
    def chave(self) -> str:
        """Edição exata que foi autorizada. Outra versão ou outros bytes têm outra chave."""
        return f"{self.id}|{self.versao}|{self.sha256}"


class Politica(Protocol):
    """Fonte da verdade sobre autorização, consultada na indexação e em cada busca.

    Em dúvida, a implementação levanta ErroAutorizacao em vez de devolver lista vazia.
    """

    natureza: Natureza

    def vigentes(self) -> dict[str, FonteAutorizada]: ...


class PaginaFonte(ModeloInterno):
    numero: Annotated[int, Field(ge=1)]
    texto: str
    requer_confirmacao: bool = False


class DocumentoFonte(ModeloInterno):
    """Texto extraído de uma edição específica de uma fonte do acervo."""

    fonte_id: Identificador
    versao: Texto
    sha256: HashSHA256
    versao_extracao: int
    paginas: list[PaginaFonte]

    @property
    def chave(self) -> str:
        return f"{self.fonte_id}|{self.versao}|{self.sha256}"


class Trecho(ModeloInterno):
    ordem: int
    texto: str
    secao: str | None
    pagina: int
    pagina_final: int
    requer_confirmacao: bool

    @property
    def localizador(self) -> str:
        paginas = (f"p. {self.pagina}" if self.pagina == self.pagina_final
                   else f"p. {self.pagina}–{self.pagina_final}")
        return f"{self.secao}, {paginas}" if self.secao else paginas


class TrechoRecuperado(ModeloInterno):
    """Resultado de busca. ``fonte`` já é um FonteV1 com o localizador do trecho."""

    trecho_id: str
    texto: str
    fonte: FonteV1
    sha256: HashSHA256
    secao: str | None
    pagina: int
    pagina_final: int
    requer_confirmacao: bool
    distancia: float


def fonte_v1(fonte: FonteAutorizada, localizador: str) -> FonteV1:
    return FonteV1(id=fonte.id, titulo=fonte.titulo, versao=fonte.versao, localizador=localizador,
                   url=fonte.url, data_acesso=fonte.data_acesso, ano_letivo=fonte.ano_letivo,
                   estado=EstadoFonte.APROVADO)
