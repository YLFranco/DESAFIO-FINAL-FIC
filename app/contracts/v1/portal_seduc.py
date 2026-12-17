"""Dados de publicações consultadas fora do acervo cadastrado."""

import re
import unicodedata
from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit, urlunsplit

from pydantic import Field, StringConstraints, field_validator, model_validator

from .base import ContratoV1, DataHora, DataISO, ModeloEstrito

HOST_PORTAL_SEDUC = "www3.seduc.mt.gov.br"
URL_EDITAIS_SEDUC = "https://www3.seduc.mt.gov.br/editais"
LIMITE_PUBLICACOES = 3
CAMINHO_DOCUMENTO = re.compile(r"/documents/(?:d/seduc/[^/]+|[0-9]+/[0-9]+/[^/]+(?:/[0-9a-zA-Z-]+)?)")


def link_publicacao_seduc(valor: str) -> str:
    """Aceita apenas links de documentos HTTPS do portal, para abertura pelo cidadão."""
    if not valor or len(valor) > 1500 or any(
        c.isspace() or unicodedata.category(c).startswith("C") or c == "\\" for c in valor
    ):
        raise ValueError("Link de publicação inválido.")
    url = urlsplit(valor if not valor.startswith("/documents/") else f"https://{HOST_PORTAL_SEDUC}{valor}")
    if url.scheme != "https" or url.netloc.lower() != HOST_PORTAL_SEDUC or not url.path.startswith("/documents/"):
        raise ValueError("Link de publicação fora do portal oficial.")
    caminho = unquote(url.path, errors="strict")
    if (
        not CAMINHO_DOCUMENTO.fullmatch(caminho)
        or caminho.count("/") != url.path.count("/")
        or any(c in "\\%?#;" or unicodedata.category(c).startswith("C") for c in caminho)
        or any(parte in ("", ".", "..") for parte in caminho[1:].split("/"))
        or (url.query and not re.fullmatch(r"t=[0-9]{1,16}", url.query))
        or (url.fragment and not re.fullmatch(r"page=[1-9][0-9]{0,4}", url.fragment))
    ):
        raise ValueError("Endereço de publicação inválido.")
    return urlunsplit(("https", HOST_PORTAL_SEDUC, url.path, url.query, url.fragment))


class PerguntaPortalSeduc(ModeloEstrito):
    pergunta: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=3, max_length=1000)]


class PublicacaoSeduc(ModeloEstrito):
    titulo: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=320)]
    link: Annotated[str, StringConstraints(strict=True)]
    data_listagem: DataISO | None = None

    @field_validator("link")
    @classmethod
    def conferir_link(cls, valor: str) -> str:
        return link_publicacao_seduc(valor)


class RespostaPortalSeducV1(ContratoV1):
    fonte: Literal["https://www3.seduc.mt.gov.br/editais"] = URL_EDITAIS_SEDUC
    consultado_em: DataHora | None
    publicacoes: list[PublicacaoSeduc] = Field(max_length=LIMITE_PUBLICACOES)

    @model_validator(mode="after")
    def conferir_origem(self):
        if self.consultado_em is None and self.publicacoes:
            raise ValueError("Publicações exigem registro da consulta ao portal.")
        return self
