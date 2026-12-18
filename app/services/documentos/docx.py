"""Leitura de DOCX com biblioteca padrão (zipfile + xml.etree), sem extrair o pacote em disco.

Barreiras: assinatura ZIP real, membros únicos e com nomes seguros, limites de membros, bytes
descompactados e razão de compressão, XML sem DTD/entidades (qualquer codificação, via expat),
limites de profundidade e de elementos, nenhuma execução de macro/objeto/campo e nenhum acesso a
relacionamentos externos. Localizadores são estruturais (parágrafo/tabela/linha/coluna no corpo):
DOCX não tem paginação fixa e nenhuma página é inventada.
"""

import io
import re
import unicodedata
import zipfile
import zlib
from datetime import UTC, datetime
from platform import python_version
from uuid import uuid4
from xml.etree.ElementTree import TreeBuilder
from xml.parsers import expat

from app.contracts.v1.enums import ErroCodigo, EstadoCampo, FormatoEntrada
from app.contracts.v1.models import OrigemExtracaoV1

from .midia import (
    AnexoRecusado, CampoMidia, campo_v1, conferir_vinculo, finalizar, ler_original, montar_extracao,
    registrar_recusa, vinculo,
)
from .modelos_midia import CelulaDocx, DocumentoDocx, ElementoDocx, LimitesDocx, VERSAO_EXTRACAO_DOCX
from .ocr import problema
from .pdf import identidade_documento

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
MATH = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
TIPO_PRINCIPAL = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
TIPO_MACRO = "application/vnd.ms-word.document.macroenabled.main+xml"
REL_DOCUMENTO = "/officeDocument"
CODIFICACOES = {"utf-8", "utf-16"}
PARTES_SECUNDARIAS = re.compile(r"word/(?:header[0-9]*|footer[0-9]*|footnotes|endnotes|comments)\.xml")
EXTRATORES = {"zipfile": f"stdlib {python_version()}", "xml.etree+expat": f"stdlib {python_version()}"}
NAO_SUPORTADOS = {
    W + "object": "objeto_incorporado", W + "pict": "imagem_ou_forma", W + "drawing": "imagem_ou_forma",
    W + "altChunk": "conteudo_importado", MC + "AlternateContent": "conteudo_alternativo",
    MATH + "oMath": "equacao", MATH + "oMathPara": "equacao", W + "subDoc": "subdocumento",
}
IGNORADOS = {W + "pPr", W + "rPr", W + "tblPr", W + "tblGrid", W + "trPr", W + "tcPr", W + "sectPr",
             W + "bookmarkStart", W + "bookmarkEnd", W + "proofErr", W + "commentRangeStart",
             W + "commentRangeEnd", W + "permStart", W + "permEnd", W + "lastRenderedPageBreak", W + "sdtPr",
             W + "sdtEndPr"}


# --------------------------------------------------------------------------- XML seguro

def _nome(n):
    uri, sep, local = n.rpartition(" ")
    return f"{{{uri}}}{local}" if sep else n


def xml_seguro(dados, limites, parte):
    """Analisa XML com expat recusando DTD/entidades em qualquer codificação aceita pelo parser."""
    construtor = TreeBuilder()
    parser = expat.ParserCreate(namespace_separator=" ")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    contagem = {"profundidade": 0, "elementos": 0}

    def proibido(*_):
        raise AnexoRecusado("xml_dtd_proibido", f"{parte}: DTD ou declaração de entidade não permitida.")

    def declaracao(_versao, codificacao, _standalone):
        if codificacao and codificacao.lower() not in CODIFICACOES:
            raise AnexoRecusado("xml_codificacao_nao_suportada", f"{parte}: codificação XML não suportada.")

    def inicio(nome, atributos):
        contagem["profundidade"] += 1
        contagem["elementos"] += 1
        if contagem["profundidade"] > limites.profundidade_xml:
            raise AnexoRecusado("limite_profundidade_xml", f"{parte}: profundidade XML excede o limite.")
        if contagem["elementos"] > limites.elementos_xml:
            raise AnexoRecusado("limite_elementos_xml", f"{parte}: quantidade de elementos XML excede o limite.")
        construtor.start(_nome(nome), {_nome(k): v for k, v in atributos.items()})

    def fim(nome):
        contagem["profundidade"] -= 1
        construtor.end(_nome(nome))

    parser.StartDoctypeDeclHandler = proibido
    parser.EntityDeclHandler = proibido
    parser.UnparsedEntityDeclHandler = proibido
    parser.NotationDeclHandler = proibido
    parser.ExternalEntityRefHandler = proibido
    parser.SkippedEntityHandler = proibido
    parser.XmlDeclHandler = declaracao
    parser.StartElementHandler = inicio
    parser.EndElementHandler = fim
    parser.CharacterDataHandler = construtor.data
    parser.buffer_text = True
    try:
        parser.Parse(dados, True)
    except expat.ExpatError:
        raise AnexoRecusado("xml_invalido", f"{parte}: XML malformado ou em codificação não suportada.") from None
    return construtor.close()


# --------------------------------------------------------------------------- pacote ZIP

def _abrir_pacote(dados, limites):
    if not dados.startswith(b"PK\x03\x04"):
        raise AnexoRecusado("assinatura_docx_invalida", "O conteúdo não é um pacote DOCX (ZIP).")
    try:
        pacote = zipfile.ZipFile(io.BytesIO(dados))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, EOFError):
        raise AnexoRecusado("docx_corrompido", "Pacote DOCX corrompido ou incompleto.") from None
    infos = pacote.infolist()
    if len(infos) > limites.membros:
        raise AnexoRecusado("limite_membros", "Quantidade de membros do pacote excede o limite.")
    vistos, total = set(), 0
    for info in infos:
        nome = info.filename
        partes = nome.rstrip("/").split("/")
        if (not nome or nome.startswith("/") or "\\" in nome or "\0" in nome or ":" in partes[0]
                or any(p in {"", ".", ".."} for p in partes)):
            raise AnexoRecusado("membro_nome_invalido", "Nome de membro do pacote inválido.")
        chave = unicodedata.normalize("NFC", nome).casefold()
        if chave in vistos:
            raise AnexoRecusado("membro_duplicado", "O pacote contém membros duplicados.")
        vistos.add(chave)
        if info.flag_bits & 0x1:
            raise AnexoRecusado("docx_protegido", "DOCX criptografado ou protegido.")
        if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
            raise AnexoRecusado("compressao_nao_suportada", "Método de compressão não suportado.")
        total += info.file_size
        if total > limites.bytes_descompactados:
            raise AnexoRecusado("limite_descompactado", "Tamanho descompactado excede o limite.")
        if info.file_size > 1024 * 1024 and info.file_size > limites.razao_compressao * max(info.compress_size, 1):
            raise AnexoRecusado("razao_compressao", "Razão de compressão acima do limite.")
    return pacote


def _ler_membro(pacote, nome, limites):
    try:
        with pacote.open(nome) as membro:
            dados = membro.read(limites.bytes_membro_xml + 1)
    except KeyError:
        return None
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        raise AnexoRecusado("docx_corrompido", "Membro do pacote corrompido.") from None
    if len(dados) > limites.bytes_membro_xml:
        raise AnexoRecusado("limite_membro", "Membro XML excede o limite.")
    return dados


def _parte_principal(pacote, limites):
    rels = _ler_membro(pacote, "_rels/.rels", limites)
    tipos = _ler_membro(pacote, "[Content_Types].xml", limites)
    if rels is None or tipos is None:
        raise AnexoRecusado("docx_estrutura_invalida", "Pacote sem relacionamentos ou tipos de conteúdo.")
    alvo = None
    for rel in xml_seguro(rels, limites, "_rels/.rels").iter(PKG_REL + "Relationship"):
        if rel.get("Type", "").endswith(REL_DOCUMENTO) and rel.get("TargetMode") != "External":
            alvo = rel.get("Target", "").lstrip("/")
    if not alvo:
        raise AnexoRecusado("docx_estrutura_invalida", "Documento principal não declarado.")
    tipo = None
    for item in xml_seguro(tipos, limites, "[Content_Types].xml").iter(CT + "Override"):
        if item.get("PartName", "").lstrip("/") == alvo:
            tipo = (item.get("ContentType") or "").lower()
    if tipo == TIPO_MACRO:
        raise AnexoRecusado("docx_com_macro", "Documento habilitado para macro não é aceito.")
    if tipo != TIPO_PRINCIPAL:
        raise AnexoRecusado("formato_invalido", "O pacote não declara um documento Word (DOCX).")
    return alvo


# --------------------------------------------------------------------------- conteúdo

class _Contexto:
    def __init__(self, limites):
        self.limites = limites
        self.nao_suportados = {}
        self.excluidos = 0
        self.inseridos = 0
        self.campos = 0
        self.aninhadas = 0
        self.celulas = 0

    def nao_suportado(self, tipo, local):
        self.nao_suportados.setdefault(tipo, local)


def _texto_paragrafo(paragrafo, ctx, local):
    partes, campos = [], []

    def visitar(el, excluido):
        tag = el.tag
        if tag in IGNORADOS:
            return
        if tag in NAO_SUPORTADOS:
            ctx.nao_suportado(NAO_SUPORTADOS[tag], local)
            return
        if tag in {W + "del", W + "moveFrom"}:
            ctx.excluidos += 1
            excluido = True
        elif tag in {W + "ins", W + "moveTo"}:
            ctx.inseridos += 1
        if tag == W + "fldChar":
            tipo = el.get(W + "fldCharType")
            if tipo == "begin":
                ctx.campos += 1
                campos.append("instrucao")
            elif tipo == "separate" and campos:
                campos[-1] = "resultado"
            elif tipo == "end" and campos:
                campos.pop()
            return
        if tag == W + "fldSimple":
            ctx.campos += 1
        em_instrucao = bool(campos) and campos[-1] == "instrucao"
        if tag in {W + "instrText", W + "delInstrText", W + "delText"}:
            return  # código de campo e texto removido por revisão nunca entram
        if not excluido and not em_instrucao:
            if tag == W + "t":
                partes.append(el.text or "")
            elif tag == W + "tab":
                partes.append("\t")
            elif tag in {W + "br", W + "cr"}:
                partes.append("\n")
            elif tag == W + "noBreakHyphen":
                partes.append("-")
            elif tag == W + "sym":
                ctx.nao_suportado("simbolo", local)
            elif tag in {W + "footnoteReference", W + "endnoteReference"}:
                ctx.nao_suportado("nota", local)
        for filho in el:
            visitar(filho, excluido)

    visitar(paragrafo, False)
    return "".join(partes)


def tratar(texto):
    linhas = (re.sub(r"[ \t ]+", " ", linha).strip()
              for linha in unicodedata.normalize("NFC", texto).split("\n"))
    return "\n".join(l for l in linhas if l)


def _filhos_bloco(no):
    """Filhos de bloco, atravessando controles de conteúdo (w:sdt) e w:customXml sem perder a ordem."""
    for el in no:
        if el.tag == W + "sdt":
            conteudo = el.find(W + "sdtContent")
            if conteudo is not None:
                yield from _filhos_bloco(conteudo)
        elif el.tag == W + "customXml":
            yield from _filhos_bloco(el)
        else:
            yield el


def _valor(el, caminho):
    alvo = el.find(caminho) if el is not None else None
    return alvo.get(W + "val") if alvo is not None else None


def _excluido(el, propriedades, marca):
    """Linha (``trPr/del``) ou célula (``tcPr/cellDel``) removida por revisão controlada."""
    return el.find(f"{W}{propriedades}/{W}{marca}") is not None


def _grade_tem_texto(grade):
    return any(celula.texto_tratado for linha in grade for celula in linha)


def _texto_celula(tc, ctx, local):
    partes = []
    for el in _filhos_bloco(tc):
        if el.tag == W + "p":
            partes.append(_texto_paragrafo(el, ctx, local))
        elif el.tag == W + "tbl":
            ctx.aninhadas += 1
            grade, _ = _tabela(el, f"{local}, tabela aninhada", ctx)
            if _grade_tem_texto(grade):
                linhas = [" | ".join(c.texto_bruto for c in linha if c.texto_bruto is not None)
                          for linha in grade if linha]
                partes.append("\n".join(linhas))
        elif el.tag in NAO_SUPORTADOS:
            ctx.nao_suportado(NAO_SUPORTADOS[el.tag], local)
    return "\n".join(partes)


def _tabela(tbl, prefixo, ctx):
    """Grade da tabela. Linha excluída por revisão vira ``[]``: mantém a numeração física das vigentes."""
    ativos, grade, alertas = {}, [], []
    linhas = [tr for tr in _filhos_bloco(tbl) if tr.tag == W + "tr"]
    for i, tr in enumerate(linhas, 1):
        trpr = tr.find(W + "trPr")
        coluna = 1 + int(_valor(trpr, W + "gridBefore") or 0)
        linha, cobertas = [], set()
        linha_excluida = _excluido(tr, "trPr", "del")
        ctx.excluidos += linha_excluida
        for tc in _filhos_bloco(tr):
            if tc.tag != W + "tc":
                continue
            tcpr = tc.find(W + "tcPr")
            span = max(1, int(_valor(tcpr, W + "gridSpan") or 1))
            vmerge_el = tcpr.find(W + "vMerge") if tcpr is not None else None
            vmerge = None if vmerge_el is None else (vmerge_el.get(W + "val") or "continue")
            local = f"{prefixo}, linha {i}, coluna {coluna}"
            ctx.celulas += span
            if ctx.celulas > ctx.limites.celulas_tabela:
                raise AnexoRecusado("limite_celulas", "Quantidade de células excede o limite.")
            if linha_excluida or _excluido(tc, "tcPr", "cellDel"):
                # Conteúdo excluído não é lido nem serve de origem de mescla; só encerra as que interrompia.
                if not (vmerge == "continue" and coluna in ativos):
                    for k in range(span):
                        ativos.pop(coluna + k, None)
                if not linha_excluida:
                    ctx.excluidos += 1
                    linha.extend(CelulaDocx(linha=i, coluna=coluna + k, texto_bruto=None, texto_tratado=None)
                                 for k in range(span))
                cobertas.update(range(coluna, coluna + span))
                coluna += span
                continue
            texto = _texto_celula(tc, ctx, local)
            if vmerge == "continue" and coluna in ativos:
                origem = ativos[coluna]
                if tratar(texto):
                    alertas.append(f"{local}: texto em célula de continuação de mescla vertical ignorado")
                grade_origem = grade[origem[0] - 1] if origem[0] <= len(grade) else linha
                for c in grade_origem:
                    if (c.linha, c.coluna) == origem:
                        c.mescla = "origem"
                for k in range(span):
                    linha.append(CelulaDocx(linha=i, coluna=coluna + k, texto_bruto=None, texto_tratado=None,
                                            mescla="continuacao_vertical", origem=origem))
            elif vmerge == "continue":
                # Sem origem vigente, o texto que sobrou na continuação não é conteúdo legível.
                ctx.nao_suportado("mescla_sem_origem", local)
                for k in range(span):
                    ativos.pop(coluna + k, None)
                    linha.append(CelulaDocx(linha=i, coluna=coluna + k, texto_bruto=None, texto_tratado=None,
                                            mescla="continuacao_vertical"))
            else:
                for k in range(span):
                    ativos.pop(coluna + k, None)
                if vmerge == "restart":
                    ativos[coluna] = (i, coluna)
                linha.append(CelulaDocx(linha=i, coluna=coluna, texto_bruto=texto, texto_tratado=tratar(texto),
                                        mescla="origem" if span > 1 else None, colunas_ocupadas=span))
                for k in range(1, span):
                    linha.append(CelulaDocx(linha=i, coluna=coluna + k, texto_bruto=None, texto_tratado=None,
                                            mescla="continuacao_horizontal", origem=(i, coluna)))
            cobertas.update(range(coluna, coluna + span))
            coluna += span
        for c in [c for c in ativos if c not in cobertas]:
            ativos.pop(c)
        grade.append(linha)
    return grade, alertas


def _ler_corpo(doc, raiz, ctx):
    corpo = raiz.find(W + "body")
    if corpo is None:
        raise AnexoRecusado("docx_estrutura_invalida", "Documento sem corpo.")
    ordem = paragrafos = tabelas = 0
    for el in _filhos_bloco(corpo):
        if el.tag == W + "p":
            paragrafos += 1
            local = f"corpo, parágrafo {paragrafos}"
            bruto = _texto_paragrafo(el, ctx, local)
            if not tratar(bruto):
                continue
            ordem += 1
            doc.elementos.append(ElementoDocx(id=f"p{paragrafos}", tipo="paragrafo", ordem=ordem,
                                              indice_tipo=paragrafos, localizador=local,
                                              estilo=_valor(el, f"{W}pPr/{W}pStyle"),
                                              texto_bruto=bruto, texto_tratado=tratar(bruto)))
        elif el.tag == W + "tbl":
            tabelas += 1
            grade, alertas = _tabela(el, f"corpo, tabela {tabelas}", ctx)
            if not _grade_tem_texto(grade):
                continue  # O índice físico da próxima tabela é preservado.
            ordem += 1
            bruto = "\n".join(" | ".join(c.texto_bruto or "" for c in linha) for linha in grade if linha)
            doc.elementos.append(ElementoDocx(id=f"t{tabelas}", tipo="tabela", ordem=ordem, indice_tipo=tabelas,
                                              localizador=f"corpo, tabela {tabelas}",
                                              estilo=_valor(el, f"{W}tblPr/{W}tblStyle"),
                                              texto_bruto=bruto, texto_tratado=tratar(bruto),
                                              celulas=grade, alertas=alertas))
        elif el.tag in NAO_SUPORTADOS:
            ctx.nao_suportado(NAO_SUPORTADOS[el.tag], f"corpo, posição {ordem + 1}")
        elif el.tag not in IGNORADOS and "".join(el.itertext()).strip():
            ctx.nao_suportado("elemento_desconhecido", f"corpo, posição {ordem + 1}")
        if len(doc.elementos) > ctx.limites.elementos_corpo:
            raise AnexoRecusado("limite_elementos_corpo", "Quantidade de elementos do corpo excede o limite.")


def _ler_docx(doc, dados):
    limites = doc.parametros
    pacote = _abrir_pacote(dados, limites)
    principal = _parte_principal(pacote, limites)
    conteudo = _ler_membro(pacote, principal, limites)
    if conteudo is None:
        raise AnexoRecusado("docx_estrutura_invalida", "Documento principal ausente do pacote.")
    ctx = _Contexto(limites)
    _ler_corpo(doc, xml_seguro(conteudo, limites, principal), ctx)

    pasta, _, arquivo = principal.rpartition("/")
    rels = _ler_membro(pacote, f"{pasta}/_rels/{arquivo}.rels" if pasta else f"_rels/{arquivo}.rels", limites)
    externos = 0
    if rels is not None:
        for rel in xml_seguro(rels, limites, "relacionamentos").iter(PKG_REL + "Relationship"):
            externos += rel.get("TargetMode") == "External"
    nomes = pacote.namelist()
    if any(n.lower().endswith("vbaproject.bin") for n in nomes):
        doc.alertas.append("O pacote contém projeto de macro. A macro foi ignorada e não foi executada.")
    if any(n.lower().startswith(f"{pasta}/embeddings/".lstrip("/")) for n in nomes):
        doc.alertas.append("O pacote contém objetos incorporados. Eles não foram abertos nem executados.")
    if externos:
        doc.alertas.append(f"{externos} relacionamento(s) externo(s) ignorado(s), sem acesso à rede.")
    for nome in sorted(n for n in nomes if PARTES_SECUNDARIAS.fullmatch(n)):
        raiz = xml_seguro(_ler_membro(pacote, nome, limites), limites, nome)
        if any(t.text and t.text.strip() for t in raiz.iter(W + "t")):
            ctx.nao_suportado("parte_secundaria", nome)
    if ctx.excluidos:
        doc.alertas.append(f"{ctx.excluidos} trecho(s) removido(s) por revisão controlada excluído(s) do texto.")
    if ctx.inseridos:
        doc.alertas.append(f"{ctx.inseridos} trecho(s) inserido(s) por revisão controlada ainda pendente(s) "
                           "incluído(s) no texto.")
    if ctx.campos:
        doc.alertas.append("Campos do Word preservados pelo último resultado armazenado, sem recálculo nem execução.")
    if ctx.aninhadas:
        doc.alertas.append("Tabela aninhada lida como texto da célula que a contém.")
    for tipo, local in ctx.nao_suportados.items():
        doc.diagnosticos.append(problema(f"conteudo_nao_suportado:{tipo}",
                                         f"Conteúdo não suportado ({tipo}) não foi lido; primeira ocorrência: {local}.",
                                         elemento_id=local))
    doc.texto_bruto = "\n\n".join(e.texto_bruto for e in doc.elementos)
    doc.texto_tratado = "\n\n".join(e.texto_tratado for e in doc.elementos)
    if len(doc.texto_bruto) > limites.caracteres_documento:
        raise AnexoRecusado("limite_caracteres", "Texto do documento excede o limite.")
    if not doc.elementos:
        doc.alertas.append("Nenhum texto encontrado no corpo do documento.")
    doc.estado = "parcial" if doc.diagnosticos else "concluida"


def _limpar(doc):
    def limpar():
        doc.elementos.clear()
        doc.texto_bruto = doc.texto_tratado = ""
    return limpar


def extrair_docx(caminho, anexo, *, limites=None):
    """Uso interno após autorização de acesso ao anexo pelo chamador (API06)."""
    limites = limites or LimitesDocx()
    agora = datetime.now(UTC)
    doc = DocumentoDocx(documento_id=identidade_documento("anexo_particular", anexo.id), execucao_id=uuid4(),
                        referencia_id=anexo.id, extratores=EXTRATORES, parametros=limites,
                        iniciado_em=agora, concluido_em=agora, vinculo_anexo=vinculo(anexo))
    try:
        if anexo.formato != FormatoEntrada.DOCX or not anexo.nome_original.lower().endswith(".docx"):
            raise AnexoRecusado("formato_invalido", "O metadado do anexo precisa declarar DOCX.")
        _ler_docx(doc, ler_original(doc, caminho, anexo, limites.bytes_docx))
    except Exception as exc:  # noqa: BLE001 - qualquer falha de leitura vira diagnóstico estruturado
        _limpar(doc)()
        doc.alertas.clear()
        doc.diagnosticos.clear()
        if not isinstance(exc, (AnexoRecusado, OSError)):
            exc = AnexoRecusado("docx_corrompido", f"DOCX não interpretado ({type(exc).__name__}).")
        registrar_recusa(doc, exc)
        doc.estado = "falha"
    return finalizar(doc, caminho, limites.bytes_docx, _limpar(doc))


# --------------------------------------------------------------------------- contrato v1

def _localizar(elementos, elemento):
    achado = re.fullmatch(r"(t[1-9][0-9]*):l([1-9][0-9]*):c([1-9][0-9]*)", elemento)
    alvo = achado[1] if achado else elemento
    el = elementos.get(alvo)
    if el is None:
        raise ValueError("Elemento de origem inexistente.")
    if not achado:
        return el.texto_tratado, f"{el.localizador} [{el.id}]"
    lin, col = int(achado[2]), int(achado[3])
    celula = next((c for linha in el.celulas for c in linha if (c.linha, c.coluna) == (lin, col)), None)
    if celula is None or celula.texto_tratado is None:
        raise ValueError("Célula inexistente, excluída por revisão ou coberta por mescla.")
    return celula.texto_tratado, f"{el.localizador}, linha {lin}, coluna {col} [{elemento}]"


def adaptar_anexo_docx(doc, anexo, campos=()):
    sem_hash, divergente = conferir_vinculo(doc, anexo, FormatoEntrada.DOCX, VERSAO_EXTRACAO_DOCX,
                                            vazio=not doc.elementos)
    elementos = {elemento.id: elemento for elemento in doc.elementos}

    def adaptar(c):
        texto, localizador = _localizar(elementos, c.elemento)
        if c.estado == EstadoCampo.APRESENTADO_LEGIVEL and str(c.valor) not in texto:
            raise ValueError("Valor declarado não consta no elemento de origem.")
        return campo_v1(c, OrigemExtracaoV1(anexo_id=anexo.id, formato=FormatoEntrada.DOCX,
                                            localizador=localizador))

    convertidos = [adaptar(c) for c in campos] if doc.estado != "falha" else []
    return montar_extracao(doc, anexo, "docx: zipfile + xml.etree (stdlib)", convertidos, doc.alertas,
                           sem_hash, divergente)


def extrair_docx_para_revisao(caminho, anexo):
    """Preserva a leitura literal do corpo e das tabelas com o localizador de cada bloco."""
    doc = extrair_docx(caminho, anexo)
    campos = (
        CampoMidia(elemento.id, elemento.texto_tratado, EstadoCampo.APRESENTADO_LEGIVEL, elemento.id)
        for elemento in doc.elementos if elemento.texto_tratado
    )
    return adaptar_anexo_docx(doc, anexo, campos)


def campos_docx_qa01(doc):
    """Rótulos acadêmicos da QA01. Uso somente em fixtures."""
    rotulos = {"Serviço de teste": ("categoria_de_teste", r"SED(?:0[1-9]|10)"),
               "Ciclo": ("ciclo", r"[0-9]{4}"),
               "Estudante de teste": ("estudante", r"EST-TESTE-[0-9]+")}
    encontrados = {}
    for el in doc.elementos:
        for linha in el.celulas:
            if len(linha) != 2 or linha[0].texto_tratado not in rotulos or linha[1].mescla:
                continue
            nome, regra = rotulos[linha[0].texto_tratado]
            valor = linha[1].texto_tratado
            if valor and re.fullmatch(regra, valor):
                encontrados.setdefault(nome, CampoMidia(nome, int(valor) if nome == "ciclo" else valor,
                                                        EstadoCampo.APRESENTADO_LEGIVEL,
                                                        f"{el.id}:l{linha[1].linha}:c{linha[1].coluna}"))
    return list(encontrados.values())


__all__ = [
    "adaptar_anexo_docx", "campos_docx_qa01", "extrair_docx", "extrair_docx_para_revisao", "xml_seguro", "ErroCodigo",
]
