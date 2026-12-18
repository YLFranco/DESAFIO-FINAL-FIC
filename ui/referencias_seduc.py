"""Páginas públicas indicadas pela SEDUC para orientação sem evidência no acervo."""

from dataclasses import dataclass
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit

import httpx

from app.contracts.v1.enums import Categoria


@dataclass(frozen=True)
class ReferenciaSeduc:
    titulo: str
    url: str
    resumo: str = ""


# Destinos publicados em https://www3.seduc.mt.gov.br/perguntas-frequentes.
SERVICOS_MT = "https://portal.mt.gov.br/app/catalog/educacao-e-pesquisa/"
COMUNICADO_MATRICULA_2027 = (
    "https://www3.seduc.mt.gov.br/w/seduc-estende-at%C3%A9-23-de-outubro-o-per%C3%ADodo-de-solicita%C3%A7%C3%A3o-de-vagas-na-rede-estadual"
)
COMUNICADO_VAGAS_2027 = (
    "https://www3.seduc.mt.gov.br/w/rede-estadual-tem-vagas-para-2027-seduc-orienta-fam%C3%ADlias-que-perderam-prazo-da-matr%C3%ADcula-web"
)
REFERENCIAS = {
    Categoria.SED01: ReferenciaSeduc("Como solicitar matrícula na rede estadual",
                                    COMUNICADO_VAGAS_2027,
                                    "Para 2027, quem perdeu o prazo on-line pode procurar uma escola estadual "
                                    "para consultar vagas e preencher a ficha de matrícula."),
    Categoria.SED02: ReferenciaSeduc(
        "Orientação da SEDUC-MT para mudar de escola na rede estadual",
        COMUNICADO_VAGAS_2027,
        "Para o ciclo de 2027, o comunicado inclui estudantes que querem mudar de escola. "
        "Se você perdeu o prazo on-line, procure uma escola estadual para consultar vagas e receber orientação.",
    ),
    Categoria.SED03: ReferenciaSeduc("Como solicitar rematrícula escolar", SERVICOS_MT + "solicitar-rematricula-escolar"),
    Categoria.SED04: ReferenciaSeduc(
        "Como pedir o histórico escolar · Carta de Serviços da SEDUC-MT",
        "https://www3.seduc.mt.gov.br/documents/8125245/18170130/Carta%2Bde%2BServi%C3%A7os%2Bao%2BUsu%C3%A1rio%2Bda%2BSEDUC/"
        "d88b6df2-dd10-7b3a-ec22-cb48ea315b37#page=48",
        "Procure a unidade estadual onde você estudou e solicite o histórico à secretaria escolar. "
        "A seção 8.1 da Carta de Serviços explica o procedimento.",
    ),
    Categoria.SED05: ReferenciaSeduc("Como solicitar o certificado de conclusão do ensino médio",
                                    SERVICOS_MT + "solicitar-certificado-de-conclusao-do-ensino-medio"),
    Categoria.SED06: ReferenciaSeduc("Como solicitar o atestado de matrícula",
                                    SERVICOS_MT + "solicitar-atestado-de-matricula-de-escola-estadual"),
    Categoria.SED07: ReferenciaSeduc("Localizar escolas por município e bairro",
                                    "https://matricula.seduc.mt.gov.br/matweb/hwmatriculaweb.aspx?3="),
    Categoria.SED08: ReferenciaSeduc("Como se matricular na Educação de Jovens e Adultos",
                                    SERVICOS_MT + "solicitar-matricula-para-educacao-de-jovens-e-adultos"),
    Categoria.SED09: ReferenciaSeduc("Como funciona o atendimento educacional especializado",
                                    "https://www3.seduc.mt.gov.br/proescolas?c=16790458&e=16795565"),
}
FREQUENCIA = ReferenciaSeduc("Como solicitar o atestado de frequência escolar",
                            SERVICOS_MT + "solicitar-atestado-de-frequencia-escolar-de-escola-estadual")
MATRICULA_ESPECIAL = ReferenciaSeduc("Como solicitar matrícula para Educação Especial",
                                    SERVICOS_MT + "solicitar-matricula-para-educacao-especial")
DOCUMENTOS_2027 = ReferenciaSeduc(
    "Documentos para confirmar a matrícula de 2027 · SEDUC-MT",
    COMUNICADO_MATRICULA_2027,
    "O comunicado orienta sobre identificação, comprovante de residência e documentação escolar. "
    "Abra a seção ‘Documentos necessários’ para conferir a lista e os itens que variam conforme o caso.",
)
FORA_PRAZO_2027 = ReferenciaSeduc(
    "Como buscar vaga em 2027 após o prazo da Matrícula Web · SEDUC-MT",
    COMUNICADO_VAGAS_2027,
)
CALENDARIO_2027 = ReferenciaSeduc(
    "Prazo de solicitação e confirmação de matrícula de 2027 · SEDUC-MT",
    COMUNICADO_MATRICULA_2027,
    "A solicitação on-line de vaga terminou em 23 de outubro de 2026. A confirmação das vagas solicitadas "
    "pelo Matrícula Web vai de 18 de dezembro de 2026 a 8 de janeiro de 2027.",
)
DOCUMENTOS = re.compile(r"\b(?:document\w*|papelada|papeis|comprovantes?)\b")
FORA_PRAZO = re.compile(r"\b(?:perd\w*\s+(?:o\s+)?prazo|fora (?:do|de) prazo|depois (?:d[eo] )?prazo)\b")
CALENDARIO = re.compile(r"\b(?:prazo|periodo|calendario|ate quando|confirm\w*)\b")


def referencia_para(categoria: Categoria, ano: int | None, pergunta_normalizada: str) -> ReferenciaSeduc | None:
    if categoria == Categoria.SED06 and "frequencia" in pergunta_normalizada:
        return FREQUENCIA
    if categoria == Categoria.SED06 and "matricul" not in pergunta_normalizada:
        return None
    if categoria == Categoria.SED05 and "medio" not in pergunta_normalizada:
        return None
    if categoria == Categoria.SED09 and "matricul" in pergunta_normalizada:
        return MATRICULA_ESPECIAL
    if categoria in (Categoria.SED01, Categoria.SED02) and ano != 2027:
        return None
    if ano == 2027 and categoria in (Categoria.SED01, Categoria.SED10):
        if FORA_PRAZO.search(pergunta_normalizada):
            return FORA_PRAZO_2027
        if categoria == Categoria.SED10 and DOCUMENTOS.search(pergunta_normalizada):
            return DOCUMENTOS_2027
        if CALENDARIO.search(pergunta_normalizada):
            return CALENDARIO_2027
    return REFERENCIAS.get(categoria)


class _TextoVisivel(HTMLParser):
    """Detecta páginas sem conteúdo entregue, incluindo telas vazias de SPA."""

    def __init__(self):
        super().__init__()
        self.ignorar = []
        self.textos = []

    def handle_starttag(self, tag, attrs):
        if tag in {"head", "script", "style", "template", "noscript", "svg"}:
            self.ignorar.append(tag)

    def handle_endtag(self, tag):
        if self.ignorar and tag == self.ignorar[-1]:
            self.ignorar.pop()

    def handle_data(self, data):
        if not self.ignorar:
            self.textos.append(data.strip())


def pagina_disponivel(url: str) -> bool:
    """Confere somente destinos oficiais recebidos da política de links, sem seguir redirecionamentos."""
    destino = urlsplit(url)
    if destino.scheme != "https" or destino.netloc not in {
        "www3.seduc.mt.gov.br", "portal.mt.gov.br", "matricula.seduc.mt.gov.br",
    }:
        return False
    try:
        with httpx.stream("GET", url, follow_redirects=False, trust_env=False, timeout=2.0) as resposta:
            if resposta.status_code != 200:
                return False
            tipo = resposta.headers.get("content-type", "").split(";")[0].strip().lower()
            if tipo == "application/pdf":
                return next(resposta.iter_bytes(chunk_size=5), b"") == b"%PDF-"
            if tipo != "text/html":
                return False
            parser = _TextoVisivel()
            for i, parte in enumerate(resposta.iter_text(chunk_size=16384)):
                parser.feed(parte)
                if i == 7:
                    break
    except httpx.HTTPError:
        return False
    texto = " ".join(parser.textos).casefold()
    avisos = ("serviço indisponível", "página não encontrada", "access denied", "just a moment")
    return len(re.findall(r"\w+", texto)) >= 12 and not any(aviso in texto for aviso in avisos)
