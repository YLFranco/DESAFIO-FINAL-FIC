"""Leitura de PDFs no contexto explícito de um anexo ou da inspeção institucional."""

import hashlib
import re
import stat
from collections import Counter
from datetime import UTC, datetime
from importlib.metadata import version
from time import monotonic
from uuid import uuid4

import pdfplumber
from pdfminer.pdfdocument import PDFPasswordIncorrect
from pdfminer.pdfpage import PDFPage
from pdfplumber.utils.exceptions import PdfminerException

from app.contracts.v1.enums import ErroCodigo, FormatoEntrada

from .modelos import Bloco, Documento, Glifo, Limites, Pagina, VinculoAnexo
from .ocr import deduplicar, executar_regiao, problema, selecionar, verificar_tesseract
from .texto import (
    assinatura_glifo, bbox, coluna_de, corpo_nativo, envolver, extrair_tabelas, fora_da_grade, ordenar_elementos,
    palavras, perfis_sobreposicao,
)

FORMATOS_PDF = {FormatoEntrada.PDF_TEXTUAL, FormatoEntrada.PDF_DIGITALIZADO}
VERSOES = {nome: version(nome) for nome in ("pdfplumber", "pdfminer.six", "pypdfium2", "Pillow", "pytesseract")}


class PDFRecusado(ValueError):
    def __init__(self, tipo, mensagem):
        super().__init__(mensagem)
        self.tipo = tipo


def _assinatura_stream(arquivo, limite):
    arquivo.seek(0)
    h, tamanho = hashlib.sha256(), 0
    while dados := arquivo.read(min(1024 * 1024, limite + 1 - tamanho)):
        tamanho += len(dados)
        if tamanho > limite:
            raise PDFRecusado("limite_bytes", "Tamanho do PDF excede o limite.")
        h.update(dados)
    arquivo.seek(0)
    return h.hexdigest(), tamanho


def _validar_envelope(arquivo, tamanho):
    if tamanho == 0:
        raise PDFRecusado("arquivo_vazio", "Arquivo vazio.")
    if not re.match(rb"%PDF-[12]\.[0-9](?:\r|\n|\s)", arquivo.read(16)):
        raise PDFRecusado("assinatura_pdf_invalida", "Assinatura PDF inválida.")
    arquivo.seek(max(0, tamanho - 2048))
    fim = re.search(rb"startxref\s+([0-9]{1,20})\s+%%EOF\s*$", arquivo.read(2048))
    if not fim:
        raise PDFRecusado("pdf_corrompido", "Fim do PDF incompleto ou inválido.")
    posicao = int(fim[1])
    if not 0 < posicao < tamanho:
        raise PDFRecusado("pdf_corrompido", "Referência de objetos fora do PDF.")
    arquivo.seek(posicao)
    if not re.match(rb"\s*(?:xref\b|[0-9]+\s+[0-9]+\s+obj\b)", arquivo.read(80)):
        raise PDFRecusado("pdf_corrompido", "Índice de objetos ilegível.")
    arquivo.seek(0)


def identidade_documento(origem, referencia, sha256=None):
    chave = hashlib.sha256(f"{origem}\0{referencia}".encode()).hexdigest()
    return hashlib.sha256(f"{chave}:{sha256}".encode()).hexdigest() if sha256 else chave


def _nova_extracao(origem, referencia, limites, versao=None, inspecao=False, autorizado=None, *, info_ocr=None):
    versao_ocr, _ = info_ocr if info_ocr is not None else verificar_tesseract()
    agora = datetime.now(UTC)
    chave = identidade_documento(origem, referencia)
    return Documento(documento_id=chave, execucao_id=uuid4(), origem=origem, referencia_id=referencia,
                     versao_documento=versao, extratores={**VERSOES, "tesseract": versao_ocr},
                     parametros=limites, iniciado_em=agora, concluido_em=agora,
                     inspecao=inspecao, autorizado_ia01=autorizado)


def _registrar_regiao_ocr(res, regiao, blocos, diagnosticos, nativas, sha):
    for erro in diagnosticos:
        erro.elemento_id, erro.bbox = regiao.id, regiao.bbox
    res.diagnosticos.extend(diagnosticos)
    for bloco in blocos:
        deduplicar(bloco, nativas, sha)
        bloco.coluna = coluna_de(bloco.bbox, res.colunas)
        if bloco.comparacao_ocr and bloco.comparacao_ocr.motivo == "divergencia_ocr_nativo":
            res.alertas.append(f"{bloco.id}: leitura OCR difere do texto nativo próximo")
    legiveis = [b for b in blocos if b.confirmacao == "a_confirmar" and not b.descarte]
    ilegiveis = [b for b in blocos if b.qualidade_ocr == "ilegivel" and not b.descarte]
    if diagnosticos:
        regiao.leitura = "parcial" if legiveis else "falha"
    elif legiveis and not ilegiveis:
        regiao.leitura = "a_confirmar"
    elif not legiveis and any(b.descarte == "duplicado_nativo" for b in blocos):
        regiao.leitura = "redundante"
    else:
        regiao.leitura = "parcial" if legiveis else "ilegivel"
    if any(b.qualidade_ocr == "incerta" for b in legiveis):
        res.alertas.append(f"{regiao.id}: linhas OCR com leitura incerta, a confirmar")
    incompleta = regiao.leitura in {"parcial", "ilegivel", "falha"}

    # A lacuna ocupa a posição das linhas sem leitura, para não unir os trechos vizinhos.
    lacunas, sequencia = [], []

    def fechar_lacuna():
        if not sequencia:
            return
        lacuna = Bloco(id=f"p{res.numero}-{regiao.id}-lacuna{len(lacunas)+1}", pagina=res.numero,
                       regiao_id=regiao.id, metodo="tesseract", bbox=envolver(b.bbox for b in sequencia),
                       texto_bruto="", texto_tratado=f"[OCR {regiao.id}: trecho ilegível]",
                       confirmacao="ilegivel", qualidade_ocr="lacuna",
                       transformacoes=[f"linha_ocr:{b.id}" for b in sequencia])
        lacunas.append(lacuna)
        res.blocos.append(lacuna)
        res.diagnosticos.append(problema("leitura_ocr_incompleta",
            f"Trecho sem leitura na região {regiao.id}; conteúdo não reconstruído.", res.numero,
            elemento_id=lacuna.id, caixa=lacuna.bbox))
        sequencia.clear()

    for bloco in blocos:
        if incompleta and bloco.qualidade_ocr == "ilegivel" and not bloco.descarte:
            sequencia.append(bloco)
        elif bloco.qualidade_ocr != "ruido":
            fechar_lacuna()
        res.blocos.append(bloco)
    fechar_lacuna()

    if incompleta:
        res.alertas.append(f"{regiao.id}: revisão da região OCR")
    if incompleta and not lacunas:
        # Sem linha a posicionar: falha técnica, nenhuma palavra ou apenas ruído.
        if not diagnosticos:
            res.diagnosticos.append(problema("leitura_ocr_incompleta",
                "Região com leitura insuficiente; conteúdo ausente não identificado.", res.numero,
                elemento_id=regiao.id, caixa=regiao.bbox))
        res.blocos.append(Bloco(id=f"p{res.numero}-{regiao.id}-lacuna", pagina=res.numero,
                               regiao_id=regiao.id, metodo="tesseract", bbox=regiao.bbox,
                               texto_bruto="", texto_tratado=f"[OCR {regiao.id}: leitura incompleta]",
                               confirmacao="ilegivel", qualidade_ocr="lacuna"))


def _processar_pagina(pagina, doc, repeticoes, prazo, *, info_ocr=None):
    limites = doc.parametros
    n = pagina.page_number
    res = Pagina(numero=n, largura=float(pagina.width), altura=float(pagina.height), rotacao=pagina.rotation, bbox=tuple(map(float, pagina.bbox)))
    if not 0 < pagina.width <= 20_000 or not 0 < pagina.height <= 20_000:
        raise PDFRecusado("limite_geometria", "Geometria da página fora do limite.")
    if len(pagina.chars) > limites.caracteres_pagina or len(pagina.edges) + len(pagina.images) > limites.objetos_pagina:
        raise PDFRecusado("limite_pagina", "A página excede os limites de caracteres ou objetos.")
    if any(int(i["srcsize"][0]) * int(i["srcsize"][1]) > limites.pixels_imagem_embutida for i in pagina.images):
        raise PDFRecusado("limite_imagem", "Imagem embutida excede o limite de pixels.")
    res.glifos = [Glifo(texto=c["text"], bbox=bbox(c), fonte=c["fontname"]) for c in pagina.chars]
    res.texto_bruto = pagina.extract_text(x_tolerance=1.5, expand_ligatures=False) or ""
    res.metodos = ["pdfplumber"]
    res.palavras_nativas = palavras(pagina.extract_words(x_tolerance=1.5, expand_ligatures=False))
    descartados, glifos_descartados = perfis_sobreposicao(pagina, doc.sha256)
    deduplicada = pagina.dedupe_chars(tolerance=1)
    if len(deduplicada.chars) != len(pagina.chars):
        res.alertas.append("glifos_sobrepostos_duplicados_no_fluxo_tratado")
    limpa = deduplicada.filter(lambda c: c["object_type"] != "char" or assinatura_glifo(c) not in glifos_descartados)
    ws = limpa.extract_words(x_tolerance=1.5, expand_ligatures=False)
    try:
        res.tabelas = extrair_tabelas(pagina, ws, doc.sha256)
    except Exception as exc:
        res.diagnosticos.append(problema("falha_tabela", f"Grade não processada ({type(exc).__name__}).", n))
    for tabela in res.tabelas:
        if tabela.alertas:
            res.alertas.append(f"{tabela.id}: revisão da associação entre células e texto")
    blocos, res.colunas = corpo_nativo(pagina, ws, res.tabelas, doc.sha256, limpa)
    residuos = fora_da_grade(ws, res.tabelas, doc.sha256)
    res.blocos = blocos + descartados + residuos
    for bloco in residuos:
        res.diagnosticos.append(problema("tabela_inconsistente",
            f"Conteúdo fora das células de {bloco.tabela_id}; associação a confirmar.",
            n, elemento_id=bloco.id, caixa=bloco.bbox))
    if any("caractere_privado_sem_mapeamento" in b.transformacoes for b in res.blocos):
        res.alertas.append("caracteres_privados_preservados_sem_mapeamento")
    nativas = palavras(ws)
    res.imagens = selecionar(pagina, res.palavras_nativas, repeticoes)
    possui_nativo = any(c.isalnum() for c in res.texto_bruto)
    res.classificacao = "textual" if possui_nativo else "digitalizada" if res.imagens else "vazia"
    candidatas = [r for r in res.imagens if not r.selecao.startswith("dispensada")]
    if candidatas:
        disponivel = (info_ocr if info_ocr is not None else verificar_tesseract())[1]
        if disponivel:
            res.metodos.append("tesseract")
        for i, regiao in enumerate(candidatas):
            if not disponivel:
                ocr, erros = [], [problema("ocr_indisponivel", "Tesseract com idioma por indisponível.", n)]
            elif i >= limites.regioes_ocr_pagina:
                regiao.selecao = "nao_executada_limite_de_regioes"
                ocr, erros = [], [problema("limite_regioes", "Página excedeu o limite de regiões de OCR.", n)]
            else:
                ocr, erros = executar_regiao(pagina, regiao, limites, prazo)
            _registrar_regiao_ocr(res, regiao, ocr, erros, nativas, doc.sha256)
            if possui_nativo and (erros or any(b.confirmacao == "a_confirmar" for b in ocr)):
                res.classificacao = "mista"
    res.texto_tratado = ordenar_elementos(res.blocos, res.tabelas, res.colunas, res.imagens)
    if descartados and res.texto_bruto.strip() and not res.texto_tratado.strip():
        res.alertas.append("pagina_esvaziada_apos_limpeza")
    if res.diagnosticos:
        util = any(b.texto_tratado and b.confirmacao != "ilegivel" and not b.descarte for b in res.blocos)
        util = util or any(c for t in res.tabelas for linha in t.linhas_tratadas for c in linha)
        res.estado = "parcial" if util else "falha"
    return res


def _conferir_prazo(prazo):
    if prazo is not None and monotonic() >= prazo:
        raise TimeoutError("Prazo da extração de PDF excedido.")


def _ler_paginas(arquivo, doc, *, prazo=None, info_ocr=None):
    with pdfplumber.open(arquivo) as pdf:
        if pdf.doc.encryption is not None:
            raise PDFRecusado("pdf_protegido", "PDF criptografado ou protegido.")
        total = 0
        for total, _ in enumerate(PDFPage.create_pages(pdf.doc), 1):
            _conferir_prazo(prazo)
            if total > doc.parametros.paginas:
                raise PDFRecusado("limite_paginas", "PDF excede o limite de páginas.")
        if not total:
            raise PDFRecusado("pdf_corrompido", "PDF sem páginas recuperáveis.")
        doc.paginas_total = total
        repeticoes = Counter()
        prazo_ocr = monotonic() + doc.parametros.orcamento_ocr_s
        if prazo is not None:
            prazo_ocr = min(prazo, prazo_ocr)
        opcoes_ocr = {"info_ocr": info_ocr} if info_ocr is not None else {}
        caracteres = 0
        for p in pdf.pages:
            try:
                _conferir_prazo(prazo)
                if caracteres >= doc.parametros.caracteres_documento:
                    raise PDFRecusado("limite_documento", "Orçamento total de caracteres atingido.")
                caracteres += len(p.chars)
                if caracteres > doc.parametros.caracteres_documento:
                    raise PDFRecusado("limite_documento", "Orçamento total de caracteres atingido.")
                doc.paginas.append(_processar_pagina(p, doc, repeticoes, prazo_ocr, **opcoes_ocr))
                _conferir_prazo(prazo)
            except TimeoutError:
                raise
            except Exception as exc:
                tipo = exc.tipo if isinstance(exc, PDFRecusado) else "falha_pagina"
                mensagem = str(exc) if isinstance(exc, PDFRecusado) else f"Página não processada ({type(exc).__name__})."
                doc.paginas.append(Pagina(numero=p.page_number, estado="falha",
                                          diagnosticos=[problema(tipo, mensagem, p.page_number)]))
            finally:
                p.close()
    doc.diagnosticos.extend(d for p in doc.paginas for d in p.diagnosticos)
    if doc.paginas and all(p.estado == "concluida" for p in doc.paginas) and len(doc.paginas) == doc.paginas_total:
        doc.estado = "concluida"
    elif any(p.estado != "falha" for p in doc.paginas):
        doc.estado = "parcial"


def _extrair_stream(arquivo, doc, sha_esperado, tamanho_esperado=None, *, prazo=None, info_ocr=None):
    try:
        _conferir_prazo(prazo)
        doc.sha256, doc.tamanho_bytes = _assinatura_stream(arquivo, doc.parametros.bytes_pdf)
        doc.documento_id = identidade_documento(doc.origem, doc.referencia_id, doc.sha256)
        if doc.tamanho_bytes == 0:
            raise PDFRecusado("arquivo_vazio", "Arquivo vazio.")
        if ((sha_esperado is not None and doc.sha256 != sha_esperado)
                or (tamanho_esperado is not None and doc.tamanho_bytes != tamanho_esperado)):
            raise PDFRecusado("integridade_divergente", "Hash ou tamanho não corresponde à referência.")
        _validar_envelope(arquivo, doc.tamanho_bytes)
        _conferir_prazo(prazo)
        _ler_paginas(arquivo, doc, prazo=prazo, info_ocr=info_ocr)
    except TimeoutError:
        raise
    except Exception as exc:
        if isinstance(exc, PDFPasswordIncorrect) or (isinstance(exc, PdfminerException)
                                                      and isinstance(exc.__context__, PDFPasswordIncorrect)):
            exc = PDFRecusado("pdf_protegido", "PDF protegido por senha.")
        tipo = exc.tipo if isinstance(exc, PDFRecusado) else "pdf_corrompido"
        mensagem = str(exc) if isinstance(exc, PDFRecusado) else f"PDF não interpretado ({type(exc).__name__})."
        doc.diagnosticos.append(problema(tipo, mensagem, codigo=ErroCodigo.ARQUIVO_INVALIDO))
        doc.estado = "parcial" if doc.paginas else "falha"
    finally:
        if doc.sha256 is not None:
            try:
                doc.hash_preservado = _assinatura_stream(arquivo, doc.parametros.bytes_pdf)[0] == doc.sha256
            except (OSError, PDFRecusado, ValueError):
                doc.hash_preservado = False
            if not doc.hash_preservado:
                doc.diagnosticos.append(problema("original_alterado", "Integridade final do original divergente.",
                                                 codigo=ErroCodigo.ARQUIVO_INVALIDO))
                doc.paginas.clear()
                doc.estado = "falha"
        doc.concluido_em = datetime.now(UTC)
    return doc


def extrair_anexo(caminho, anexo, *, limites=None, prazo=None):
    """Uso interno após autorização de acesso ao anexo pelo chamador."""
    _conferir_prazo(prazo)
    info_ocr = verificar_tesseract(prazo=prazo) if prazo is not None else None
    doc = _nova_extracao("anexo_particular", anexo.id, limites or Limites(), info_ocr=info_ocr)
    doc.vinculo_anexo = VinculoAnexo(protocolo=anexo.protocolo, formato=anexo.formato,
                                    sha256=anexo.sha256, tamanho_bytes=anexo.tamanho_bytes)
    try:
        if anexo.formato not in FORMATOS_PDF or not anexo.nome_original.lower().endswith(".pdf"):
            raise PDFRecusado("formato_invalido", "O metadado do anexo precisa declarar PDF.")
        info = caminho.stat()
        if not stat.S_ISREG(info.st_mode):
            raise PDFRecusado("arquivo_invalido", "A origem precisa ser um arquivo regular.")
        if info.st_size > doc.parametros.bytes_pdf:
            raise PDFRecusado("limite_bytes", "Tamanho do PDF excede o limite.")
        with caminho.open("rb") as arquivo:
            return _extrair_stream(arquivo, doc, anexo.sha256, anexo.tamanho_bytes, prazo=prazo, info_ocr=info_ocr)
    except TimeoutError:
        raise
    except (OSError, PDFRecusado) as exc:
        tipo = exc.tipo if isinstance(exc, PDFRecusado) else "arquivo_indisponivel"
        mensagem = str(exc) if isinstance(exc, PDFRecusado) else "Arquivo inacessível ou inexistente."
        doc.diagnosticos.append(problema(tipo, mensagem, codigo=ErroCodigo.ARQUIVO_INVALIDO))
        doc.concluido_em = datetime.now(UTC)
        return doc


def extrair_lote_anexos(itens, *, limites=None):
    for caminho, anexo in itens:
        yield extrair_anexo(caminho, anexo, limites=limites)
