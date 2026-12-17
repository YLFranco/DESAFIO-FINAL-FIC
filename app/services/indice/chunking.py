"""Divisão em trechos, adaptada do desafio de IA Generativa (RF17/RF18).

Unidade: caracteres. Um trecho nunca atravessa duas seções (artigo, capítulo ou anexo),
para que o localizador citado continue verdadeiro.
"""

import re

from app.services.documentos.modelos import Documento, VERSAO_EXTRACAO

from .modelos import DocumentoFonte, ErroAutorizacao, ErroIndice, PaginaFonte, Trecho

TAMANHO = 800
SOBREPOSICAO = 150
# Cabeçalho curto (capítulo e título) acompanha o primeiro artigo em vez de virar trecho isolado.
CABECALHO_CURTO = 200

# Sensíveis a maiúsculas: "art. 5º" ou "Art. 5º da Lei" no início de uma linha quebrada é citação.
RE_ARTIGO = re.compile(r"^(Art\.\s*\d+(?:\.\d{3})*(?:[ºo°]|-[A-Z])*)\.?\s*(?:[-–—]\s*)?(?=[A-ZÀ-Ú\"“(]|$)")
RE_DIVISAO = re.compile(r"^((?:CAPÍTULO|TÍTULO|SEÇÃO|ANEXO)\s+(?:[IVXLCDM]+|\d+|ÚNIC[OA]))\s*(?:$|[-–—:.])")
RE_PARAGRAFO = re.compile(r"^(?:§|Parágrafo único|[IVXLCDM]+\s*[-–—)]|[a-z]\)|\d+(?:\.\d+)*[.)]\s|[•\[])")


def de_extracao(doc: Documento) -> DocumentoFonte:
    """Converte o resultado da IA02. Anexo, inspeção e extração falha nunca chegam ao índice."""
    if doc.origem != "acervo_institucional" or doc.vinculo_anexo is not None:
        raise ErroAutorizacao("Anexos particulares não entram no índice do acervo.")
    if doc.inspecao or doc.autorizado_ia01 is not True:
        raise ErroAutorizacao(f"{doc.referencia_id}: extração sem liberação operacional da IA01.")
    if (doc.estado == "falha" or doc.hash_preservado is not True or doc.sha256 is None
            or not doc.versao_documento or doc.versao_extracao != VERSAO_EXTRACAO):
        raise ErroIndice(f"{doc.referencia_id}: extração falha, sem integridade ou de outra versão.")
    paginas = [PaginaFonte(numero=p.numero, texto=p.texto_tratado,
                           requer_confirmacao=(p.estado != "concluida" or "tesseract" in p.metodos
                                               or bool(p.alertas)))
               for p in doc.paginas if p.estado != "falha"]
    return DocumentoFonte(fonte_id=doc.referencia_id, versao=doc.versao_documento, sha256=doc.sha256,
                          versao_extracao=doc.versao_extracao, paginas=paginas)


def _secoes(paginas):
    """Reconstrói parágrafos das linhas e separa seções: [(rótulo, [(texto, pág_ini, pág_fim)])]."""
    secoes = [(None, [])]
    divisao = None
    for pagina in paginas:
        for linha in pagina.texto.splitlines():
            linha = " ".join(linha.split())
            if not linha:
                continue
            rotulo, paragrafos = secoes[-1]
            if achado := RE_DIVISAO.match(linha):
                divisao = achado[1]
                secoes.append((divisao, [(linha, pagina.numero, pagina.numero)]))
            elif achado := RE_ARTIGO.match(linha):
                artigo = achado[1]
                herdados = []
                if (rotulo is not None and rotulo == divisao
                        and sum(len(t) for t, _, _ in paragrafos) <= CABECALHO_CURTO):
                    herdados = secoes.pop()[1]
                secoes.append((f"{divisao}, {artigo}" if divisao else artigo,
                               [*herdados, (linha, pagina.numero, pagina.numero)]))
            elif (not paragrafos or RE_PARAGRAFO.match(linha) or " | " in linha
                    or " | " in paragrafos[-1][0] or RE_DIVISAO.match(paragrafos[-1][0])):
                paragrafos.append((linha, pagina.numero, pagina.numero))
            else:
                texto, inicio, _ = paragrafos[-1]
                paragrafos[-1] = (f"{texto} {linha}", inicio, pagina.numero)
    return [(rotulo, paragrafos) for rotulo, paragrafos in secoes if paragrafos]


def _quebrar(texto, limite):
    """Corta um parágrafo longo em espaços, sem perder nem repetir texto."""
    partes = []
    while len(texto) > limite:
        corte = texto.rfind(" ", limite // 2, limite + 1)
        corte = limite if corte == -1 else corte
        partes.append(texto[:corte].strip())
        texto = texto[corte:].strip()
    return [*partes, texto] if texto else partes


def _final(texto, limite):
    """Últimos caracteres do texto, a partir do início de uma palavra."""
    if limite <= 0 or len(texto) <= limite:
        return texto if limite > 0 else ""
    final = texto[-limite:]
    if texto[-limite - 1] == " ":
        return final.strip()
    espaco = final.find(" ")
    return final[espaco + 1:] if espaco != -1 else ""


def dividir(documento: DocumentoFonte, tamanho: int = TAMANHO, sobreposicao: int = SOBREPOSICAO) -> list[Trecho]:
    if tamanho <= 0 or not 0 <= sobreposicao <= tamanho // 2:
        raise ValueError("Use tamanho > 0 e sobreposição entre 0 e metade do tamanho.")
    a_confirmar = {p.numero for p in documento.paginas if p.requer_confirmacao}
    trechos = []

    def fechar(secao, grupo):
        inicio, fim = min(p[1] for p in grupo), max(p[2] for p in grupo)
        trechos.append(Trecho(ordem=len(trechos) + 1, texto="\n".join(p[0] for p in grupo), secao=secao,
                              pagina=inicio, pagina_final=fim,
                              requer_confirmacao=any(inicio <= n <= fim for n in a_confirmar)))

    for secao, paragrafos in _secoes(documento.paginas):
        # A sobreposição conta dentro do tamanho, por isso as partes reservam espaço para ela.
        limite = max(1, tamanho - sobreposicao - 1)
        partes = [(parte, ini, fim) for texto, ini, fim in paragrafos
                  for parte in ([texto] if len(texto) <= tamanho else _quebrar(texto, limite))]
        grupo = []
        for parte in partes:
            if grupo and sum(len(p[0]) + 1 for p in grupo) + len(parte[0]) > tamanho:
                fechar(secao, grupo)
                ultimo = grupo[-1]
                repetido = _final(ultimo[0], min(sobreposicao, tamanho - len(parte[0]) - 1))
                grupo = [(repetido, ultimo[1], ultimo[2])] if repetido else []
            grupo.append(parte)
        fechar(secao, grupo)
    return trechos
