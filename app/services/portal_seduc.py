"""Leitura pontual da listagem de editais da SEDUC-MT."""

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import re
from time import monotonic
import unicodedata
from zoneinfo import ZoneInfo

import httpx

from app.contracts.v1.portal_seduc import (
    LIMITE_PUBLICACOES, URL_EDITAIS_SEDUC, PublicacaoSeduc, RespostaPortalSeducV1, link_publicacao_seduc,
)

PRAZO_PORTAL_S = 4
INTERVALO_CONSULTAS_S = 60
LIMITE_HTML_BYTES = 1024 * 1024
FUSO_SEDUC = ZoneInfo("America/Cuiaba")
DATA_ANTES_DO_LINK = re.compile(r"(\d{2}/\d{2}/\d{4})\s*[-–—:]\s*$")
TITULO_DE_EDITAL = re.compile(r"\bedita(?:l|is)\b", re.IGNORECASE)
BLOCOS_HTML = frozenset({"p", "li", "td", "div", "h1", "h2", "h3", "h4"})
IGNORADOS_HTML = frozenset({"head", "script", "style", "template", "noscript"})
TERMOS_GENERICOS = frozenset({
    "a", "as", "ao", "aos", "o", "os", "de", "da", "do", "das", "dos", "e", "em", "no", "na", "nos", "nas",
    "para", "por", "um", "uma", "qual", "quais", "que", "onde", "como", "quando", "tem", "algum", "alguma",
    "existem", "existe", "saiu", "sairam", "publicado", "publicada", "publicados", "publicadas", "publicou",
    "lancou", "lancado", "lancada", "lancados", "lancadas", "disponivel", "disponiveis", "estao", "esta",
    "divulgado", "divulgada", "divulgados", "divulgadas", "abriu", "abertos", "aberto", "novo", "nova", "novos",
    "novas", "ultimo", "ultimos",
    "ultima", "ultimas", "recentes", "recente", "edital", "editais", "seduc", "mt", "mato", "grosso", "n",
    "numero", "hoje", "ontem", "ciclo", "ano", "letivo", "mostre", "listar", "liste", "publicacao", "publicacoes",
    "gostaria", "saber", "sobre", "favor", "pode", "posso", "informacao", "informacoes", "mais", "me",
    "possivel", "consultar", "pesquise", "procure", "buscar", "busque", "encontre", "ver", "foi", "foram",
})


@dataclass(frozen=True)
class _EditalListado:
    publicacao: PublicacaoSeduc
    secao: str = ""


class _ListaEditaisHTML(HTMLParser):
    """Associa cada edital ao cabeçalho da sua seção na listagem."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.publicacoes: list[_EditalListado] = []
        self._ignorado: list[str] = []
        self._contexto = ""
        self._link: str | None = None
        self._titulo = ""
        self._data: date | None = None
        self._nivel_div = 0
        self._nivel_artigo: int | None = None
        self._cabecalho: str | None = None
        self._secao = ""

    def handle_starttag(self, tag, attrs):
        if tag in IGNORADOS_HTML:
            self._ignorado.append(tag)
        if self._ignorado:
            return
        if tag == "div":
            self._nivel_div += 1
            if self._nivel_artigo is None and "journal-content-article" in (dict(attrs).get("class") or "").split():
                self._nivel_artigo = self._nivel_div
            elif self._nivel_artigo is not None and self._nivel_div == self._nivel_artigo + 1:
                # O portal usa um div de texto antes dos parágrafos de cada seção.
                self._cabecalho = ""
                self._secao = ""
        if tag in BLOCOS_HTML and self._link is None:
            self._contexto = ""
        if tag == "a":
            self._cabecalho = None
            data = DATA_ANTES_DO_LINK.search(self._contexto)
            self._data = None
            self._titulo = ""
            self._contexto = ""
            try:
                self._link = link_publicacao_seduc(dict(attrs).get("href") or "")
            except ValueError:
                self._link = None
            if data:
                try:
                    self._data = datetime.strptime(data.group(1), "%d/%m/%Y").date()
                except ValueError:
                    self._data = None

    def handle_data(self, data):
        if self._ignorado:
            return
        if self._cabecalho is not None:
            self._cabecalho = (self._cabecalho + data)[:321]
        if self._link is None:
            self._contexto = (self._contexto + data)[-64:]
        else:
            self._titulo = (self._titulo + data)[:321]

    def handle_endtag(self, tag):
        if self._ignorado:
            if tag == self._ignorado[-1]:
                self._ignorado.pop()
            return
        if tag == "a" and self._link is not None:
            titulo = "".join(" " if unicodedata.category(c).startswith("C") else c for c in self._titulo)
            titulo = " ".join(titulo.split())
            if len(titulo) <= 320 and TITULO_DE_EDITAL.search(titulo):
                publicacao = PublicacaoSeduc(titulo=titulo, link=self._link, data_listagem=self._data)
                self.publicacoes.append(_EditalListado(publicacao, self._secao))
            self._link = None
        if tag == "div":
            if self._nivel_artigo is not None and self._nivel_div == self._nivel_artigo + 1:
                if self._cabecalho is not None and len(self._cabecalho) <= 320:
                    self._secao = " ".join(self._cabecalho.split())
                self._cabecalho = None
            elif self._nivel_div == self._nivel_artigo:
                self._nivel_artigo = None
                self._secao = ""
            self._nivel_div = max(0, self._nivel_div - 1)
        if tag in BLOCOS_HTML or tag == "a":
            self._contexto = ""


def _palavras(texto: str) -> set[str]:
    normalizado = "".join(
        c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c)
    )
    return {str(int(palavra)) if palavra.isdecimal() else palavra
            for palavra in re.findall(r"[a-z0-9]+", normalizado)}


def _selecionar(publicacoes: list[_EditalListado], pergunta: str, hoje: date) -> list[PublicacaoSeduc]:
    palavras = _palavras(pergunta)
    termos = palavras - TERMOS_GENERICOS
    filtradas = {}
    for edital in sorted(publicacoes, key=lambda p: p.publicacao.data_listagem or date.min, reverse=True):
        item = edital.publicacao
        if "hoje" in palavras and item.data_listagem != hoje:
            continue
        if "ontem" in palavras and item.data_listagem != hoje - timedelta(days=1):
            continue
        ano_listagem = item.data_listagem.year if item.data_listagem else ""
        texto = f"{item.titulo} {edital.secao} {ano_listagem}"
        if termos <= _palavras(texto):
            filtradas.setdefault(item.link, item)
        if len(filtradas) == LIMITE_PUBLICACOES:
            break
    return list(filtradas.values())


async def _ler_listagem() -> list[_EditalListado]:
    # O destino é fixo. A pergunta só é usada na comparação local de títulos.
    async with asyncio.timeout(PRAZO_PORTAL_S), httpx.AsyncClient(
        timeout=PRAZO_PORTAL_S, follow_redirects=False, trust_env=False,
    ) as cliente, cliente.stream(
        "GET", URL_EDITAIS_SEDUC, headers={"Accept": "text/html", "Accept-Encoding": "identity"},
    ) as resposta:
        resposta.raise_for_status()
        if (
            resposta.status_code != 200
            or resposta.headers.get("content-type", "").split(";")[0].strip().lower() != "text/html"
            or resposta.headers.get("content-encoding", "identity").lower() != "identity"
        ):
            raise ValueError("Resposta incompatível com a listagem de editais.")
        corpo = bytearray()
        async for trecho in resposta.aiter_raw(chunk_size=65536):
            corpo.extend(trecho)
            if len(corpo) > LIMITE_HTML_BYTES:
                raise ValueError("Listagem de editais acima do limite.")
    parser = _ListaEditaisHTML()
    parser.feed(corpo.decode("utf-8"))
    parser.close()
    return parser.publicacoes


class PortalSeduc:
    """Compartilha uma consulta curta entre sessões sem armazenar perguntas."""

    def __init__(self):
        self._lock = asyncio.Lock()
        self._expira_em = 0.0
        self._consultado_em: datetime | None = None
        self._publicacoes: list[_EditalListado] = []

    async def consultar(self, pergunta: str) -> RespostaPortalSeducV1:
        async with self._lock:
            if monotonic() >= self._expira_em:
                try:
                    self._publicacoes = await _ler_listagem()
                except (httpx.HTTPError, TimeoutError, ValueError):
                    self._publicacoes = []
                    self._consultado_em = None
                else:
                    self._consultado_em = datetime.now(timezone.utc)
                self._expira_em = monotonic() + INTERVALO_CONSULTAS_S
            return RespostaPortalSeducV1(
                consultado_em=self._consultado_em,
                publicacoes=_selecionar(self._publicacoes, pergunta, datetime.now(FUSO_SEDUC).date()),
            )
