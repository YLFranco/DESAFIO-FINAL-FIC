"""Regressões da IA02 em clone limpo, com OCR local quando disponível."""

import hashlib
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from app.contracts.v1.enums import EstadoCampo, FormatoEntrada
from app.contracts.v1.models import AnexoV1, ExtracaoV1
from app.services.documentos.adaptadores import adaptar_anexo, campos_das_fixtures_qa01
from app.services.documentos.artefatos import persistir_anexo
from app.services.documentos.modelos import Bloco, Limites, Palavra
from app.services.documentos.ocr import deduplicar, verificar_tesseract
from app.services.documentos.pdf import extrair_anexo, extrair_lote_anexos
from app.services.documentos.texto import PERFIL_REIMPRESSAO, normalizar

RAIZ = Path(__file__).resolve().parents[1]
QA = RAIZ / "tests" / "qa01"


def pdf_sintetico(conteudos, imagem=None, *, protegido=False):
    objetos = [b"", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    paginas = []
    if imagem:
        jpg, largura, altura = imagem
        objetos.append(f"<< /Type /XObject /Subtype /Image /Width {largura} /Height {altura} "
                       f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpg)} >>"
                       .encode() + b"\nstream\n" + jpg + b"\nendstream")
    for conteudo in conteudos:
        paginas.append(len(objetos) + 1)
        recurso_imagem = "/XObject << /I0 4 0 R >>" if imagem else ""
        objetos.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                       f"/Resources << /Font << /F1 3 0 R >> {recurso_imagem} >> "
                       f"/Contents {len(objetos)+2} 0 R >>".encode())
        objetos.append(f"<< /Length {len(conteudo)} >>\nstream\n".encode() + conteudo + b"\nendstream")
    objetos[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = " ".join(f"{i} 0 R" for i in paginas)
    objetos[1] = f"<< /Type /Pages /Count {len(paginas)} /Kids [{kids}] >>".encode()
    extra = ""
    if protegido:
        # Vetor determinístico do handler Standard R=2. Esta fixture só testa a recusa,
        # sem fornecer senha ou abrir o conteúdo protegido.
        objetos.append(b"<< /Filter /Standard /V 1 /R 2 /P -4 "
                       b"/O <0000000000000000000000000000000000000000000000000000000000000000> "
                       b"/U <1111111111111111111111111111111111111111111111111111111111111111> >>")
        extra = f"/Encrypt {len(objetos)} 0 R /ID [<1122334455667788> <1122334455667788>]"
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objetos, 1):
        offsets.append(len(pdf))
        pdf += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    inicio = len(pdf)
    pdf += f"xref\n0 {len(objetos)+1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        pdf += f"{off:010} 00000 n \n".encode()
    pdf += f"trailer\n<< /Size {len(objetos)+1} /Root 1 0 R {extra} >>\nstartxref\n{inicio}\n%%EOF\n".encode()
    return pdf


def texto_pdf(x, y, texto):
    return f"BT /F1 13 Tf {x} {y} Td ({texto}) Tj ET\n".encode("cp1252")


def anexo(path, formato=FormatoEntrada.PDF_TEXTUAL, *, dados=None):
    dados = path.read_bytes() if dados is None else dados
    return AnexoV1(id="anexo-sintetico", protocolo="LAB-EDU-0001", formato=formato, nome_original=path.name,
                   tipo_mime="application/pdf", tamanho_bytes=max(1, len(dados)), sha256=hashlib.sha256(dados).hexdigest(),
                   recebido_em=datetime(2026, 12, 13, tzinfo=UTC))


def fixture(numero):
    return next((QA / "originais").glob(f"QA-ENT-{numero}*.pdf"))


def gabarito(numero):
    dados = json.loads((QA / "gabaritos" / "extracoes.json").read_text(encoding="utf-8"))
    return next(item for item in dados["itens"] if item["entrada"] == f"QA-ENT-{numero}")


class TestPDF(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)

    def gravar(self, conteudo, nome="fixture.pdf"):
        p = self.raiz / nome
        p.write_bytes(conteudo)
        return p

    def simples(self):
        return self.gravar(pdf_sintetico([texto_pdf(55, 735, "Matrícula e conferência")]))

    def assert_falha(self, p, tipo, limites=None, dados=None):
        doc = extrair_anexo(p, anexo(p, dados=dados), limites=limites)
        self.assertEqual("falha", doc.estado)
        self.assertIn(tipo, [d.tipo for d in doc.diagnosticos])
        return doc

    def test_textual_preserva_hash_e_posicoes(self):
        p = self.simples()
        original = p.read_bytes()
        doc = extrair_anexo(p, anexo(p))
        self.assertTrue(doc.hash_preservado)
        self.assertEqual(hashlib.sha256(original).hexdigest(), doc.sha256)
        self.assertEqual(original, p.read_bytes())
        pg = doc.paginas[0]
        self.assertEqual(("textual", 1), (pg.classificacao, pg.numero))
        self.assertIn("Matrícula", pg.texto_bruto)
        self.assertIn("conferência", pg.texto_tratado)
        self.assertTrue(pg.glifos and pg.palavras_nativas)
        b = pg.blocos[0]
        self.assertEqual((1, "pdfplumber"), (b.pagina, b.metodo))
        self.assertAlmostEqual(55, b.bbox[0], places=1)
        self.assertLess(b.bbox[1], 70)

    def test_colunas_sinteticas(self):
        conteudo = texto_pdf(85, 750, "Cabeçalho integral")
        for i in range(7):
            y = 705 - 17 * i
            conteudo += texto_pdf(56, y, f"Etapa esquerda item {i}")
            conteudo += texto_pdf(325, y, f"Etapa direita item {i}")
        p = self.gravar(pdf_sintetico([conteudo]))
        pg = extrair_anexo(p, anexo(p)).paginas[0]
        self.assertEqual(2, len(pg.colunas))
        self.assertTrue(pg.texto_tratado.startswith("Cabeçalho integral"))
        self.assertLess(pg.texto_tratado.index("esquerda item 6"), pg.texto_tratado.index("direita item 0"))

    def test_tabela_e_campos_qa03(self):
        p = fixture("03")
        a = anexo(p)
        doc = extrair_anexo(p, a)
        tabela = doc.paginas[0].tabelas[0]
        exp = gabarito("03")
        self.assertIn(exp["texto_esperado"], doc.paginas[0].texto_tratado)
        self.assertEqual(1, doc.paginas[0].texto_tratado.count("SED10"))
        self.assertEqual("coerente_espacialmente", tabela.conferencia)
        self.assertEqual({k: str(v) for k, v in exp["tabela_esperada"].items()}, dict(tabela.linhas_tratadas[1:]))
        saida = adaptar_anexo(doc, a, campos_das_fixtures_qa01(doc))
        self.assertEqual(saida, ExtracaoV1.model_validate_json(saida.model_dump_json()))
        self.assertEqual(2027, next(c.valor for c in saida.campos if c.nome == "ciclo"))
        self.assertTrue(all(c.origem.pagina == 1 and "bbox" in c.origem.localizador for c in saida.campos))

    def test_ligadura_contextual_e_hifen(self):
        self.assertEqual("oficial fluxo", normalizar("o\ue001cial \ue002uxo", PERFIL_REIMPRESSAO)[0])
        texto, alertas = normalizar("o\ue001cial")
        self.assertEqual("o\ue001cial", texto)
        self.assertIn("caractere_privado_sem_mapeamento", alertas)
        self.assertEqual("análise", normalizar("aná\u00ad\nlise")[0])
        self.assertIn("-", normalizar("pós-\ngraduação")[0])

    def test_pdf_corrompido_e_continuidade_do_lote(self):
        p, q = fixture("10"), self.simples()
        falha, sucesso = extrair_lote_anexos([(p, anexo(p)), (q, anexo(q))])
        self.assertEqual(("falha", "concluida"), (falha.estado, sucesso.estado))
        self.assertEqual("pdf_corrompido", falha.diagnosticos[0].tipo)
        contrato = adaptar_anexo(falha, anexo(p))
        self.assertEqual("ARQUIVO_INVALIDO", contrato.erro.codigo)
        self.assertEqual([], contrato.campos)

    def test_arquivo_vazio(self):
        self.assert_falha(self.gravar(b""), "arquivo_vazio")

    def test_formato_e_assinatura(self):
        self.assert_falha(self.gravar(b"texto"), "assinatura_pdf_invalida")
        self.assert_falha(self.gravar(pdf_sintetico([b""]), "fixture.txt"), "formato_invalido")

    def test_pdf_protegido(self):
        p = self.gravar(pdf_sintetico([b""], protegido=True))
        self.assert_falha(p, "pdf_protegido")

    def test_pagina_vazia(self):
        p = self.gravar(pdf_sintetico([b""]))
        doc = extrair_anexo(p, anexo(p))
        self.assertEqual("concluida", doc.estado)
        self.assertEqual("vazia", doc.paginas[0].classificacao)

    def test_pagina_falha_e_continuidade(self):
        from app.services.documentos.pdf import _processar_pagina

        p = self.gravar(pdf_sintetico([texto_pdf(55, 735, f"Trecho pagina {i}") for i in (1, 2, 3)]))

        def extrair(pagina, *args):
            if pagina.page_number == 2:
                raise ValueError("falha simulada")
            return _processar_pagina(pagina, *args)

        with patch("app.services.documentos.pdf._processar_pagina", side_effect=extrair):
            doc = extrair_anexo(p, anexo(p))
        self.assertEqual("parcial", doc.estado)
        self.assertEqual(["concluida", "falha", "concluida"], [p.estado for p in doc.paginas])
        self.assertEqual(["paginas", 2], adaptar_anexo(doc, anexo(p)).erro.detalhes[0].local)

    def test_limites_e_integridade(self):
        p = self.simples()
        self.assert_falha(p, "limite_bytes", Limites(bytes_pdf=20))
        self.assert_falha(p, "limite_pagina", Limites(caracteres_pagina=3))
        self.assert_falha(p, "integridade_divergente", dados=b"hash diferente")
        self.assert_falha(self.raiz / "ausente.pdf", "arquivo_indisponivel", dados=b"x")
        q = self.gravar(pdf_sintetico([b"", b""]))
        self.assert_falha(q, "limite_paginas", Limites(paginas=1))

    def test_deduplicacao_preserva_bruto(self):
        caixa = (40., 50., 180., 65.)
        b = Bloco(id="ocr", pagina=1, bbox=caixa, metodo="tesseract", texto_bruto="CARTA DE SERVIÇOS",
                  texto_tratado="CARTA DE SERVIÇOS", confirmacao="a_confirmar")
        resultado = [Palavra(texto=t, bbox=(40. + i * 33, 51., 72. + i * 33, 63.))
                     for i, t in enumerate("Carta de Serviços".split())]
        deduplicar(b, resultado)
        self.assertEqual("duplicado_nativo", b.descarte)
        self.assertEqual("CARTA DE SERVIÇOS", b.texto_bruto)
        self.assertEqual("", b.texto_tratado)

    def test_saida_privada_e_contexto(self):
        p = self.simples()
        doc = extrair_anexo(p, anexo(p))
        raiz = self.raiz / "privado"
        pasta = persistir_anexo(doc, raiz)
        self.assertEqual({"resultado.json", "metadados.json", "texto_bruto.txt", "texto_tratado.txt"},
                         {a.name for a in pasta.iterdir()})
        with self.assertRaises(FileExistsError):
            persistir_anexo(doc, raiz)
        with self.assertRaises(ValueError):
            persistir_anexo(doc, RAIZ / "data" / "ia02")
        origem_errada = doc.model_copy(update={"origem": "acervo_institucional"})
        with self.assertRaises(ValueError):
            adaptar_anexo(origem_errada, anexo(p))


class TestOCRReal(unittest.TestCase):
    def setUp(self):
        if not verificar_tesseract()[1]:
            mensagem = "OCR real requer Tesseract e idioma por."
            if os.getenv("EDUORIENTA_EXIGIR_OCR") == "1":
                self.fail(mensagem)
            self.skipTest(mensagem)

    def extrair_fixture(self, numero):
        p = fixture(numero)
        a = anexo(p, FormatoEntrada.PDF_DIGITALIZADO)
        return a, extrair_anexo(p, a)

    def test_scan_legivel_qa04(self):
        a, doc = self.extrair_fixture("04")
        self.assertEqual("digitalizada", doc.paginas[0].classificacao)
        self.assertEqual("concluida", doc.estado)
        self.assertTrue(any(w.confianca is not None for b in doc.paginas[0].blocos for w in b.palavras))
        campos = {c.nome: c for c in adaptar_anexo(doc, a, campos_das_fixtures_qa01(doc)).campos}
        for chave in ("estudante", "ciclo", "endereco_simulado"):
            self.assertEqual(gabarito("04")[chave], campos[chave].valor)
            self.assertEqual(EstadoCampo.A_CONFIRMAR, campos[chave].estado)

    def test_scan_endereco_ilegivel_qa09(self):
        a, doc = self.extrair_fixture("09")
        campos = {c.nome: c for c in adaptar_anexo(doc, a, campos_das_fixtures_qa01(doc)).campos}
        self.assertEqual(gabarito("09")["estudante"], campos["estudante"].valor)
        self.assertIsNone(campos["endereco_simulado"].valor)
        self.assertEqual(EstadoCampo.ILEGIVEL, campos["endereco_simulado"].estado)

    def test_pagina_mista_real(self):
        with Image.new("RGB", (860, 280), "white") as imagem, BytesIO() as buf:
            desenho = ImageDraw.Draw(imagem)
            desenho.text((40, 65), "CONTEUDO VISUAL", font=ImageFont.load_default(size=72), fill="black")
            imagem.save(buf, format="JPEG")
            dados = buf.getvalue(), imagem.width, imagem.height
        stream = texto_pdf(60, 740, "Trecho nativo") + b"q 380 0 0 126 65 440 cm /I0 Do Q"
        with tempfile.TemporaryDirectory() as pasta:
            p = Path(pasta) / "misto.pdf"
            p.write_bytes(pdf_sintetico([stream], dados))
            a = anexo(p)
            doc = extrair_anexo(p, a)
        pg = doc.paginas[0]
        self.assertEqual("mista", pg.classificacao)
        self.assertIn("Trecho nativo", pg.texto_bruto)
        self.assertNotIn("VISUAL", pg.texto_bruto)
        self.assertIn("VISUAL", pg.texto_tratado)
        ocr = next(b for b in pg.blocos if "VISUAL" in b.texto_bruto)
        self.assertEqual("a_confirmar", ocr.confirmacao)
        self.assertTrue(65 <= ocr.bbox[0] <= 445)
        self.assertEqual(a.formato, adaptar_anexo(doc, a).formato)

    def test_timeout_e_limite_pixels(self):
        p = fixture("04")
        a = anexo(p, FormatoEntrada.PDF_DIGITALIZADO)
        with patch("app.services.documentos.ocr._ler", side_effect=RuntimeError("Tesseract process timeout")):
            doc = extrair_anexo(p, a)
        self.assertEqual("falha", doc.estado)
        self.assertEqual("timeout_ocr", doc.diagnosticos[0].tipo)
        doc = extrair_anexo(p, a, limites=Limites(pixels_render=100))
        self.assertEqual("limite_ocr", doc.diagnosticos[0].tipo)

    def test_ocr_indisponivel_e_renderizacao(self):
        p = fixture("04")
        a = anexo(p, FormatoEntrada.PDF_DIGITALIZADO)
        with patch("app.services.documentos.pdf.verificar_tesseract", return_value=("indisponível", False)):
            self.assertEqual("ocr_indisponivel", extrair_anexo(p, a).diagnosticos[0].tipo)
        with patch("app.services.documentos.ocr.renderizar", side_effect=ValueError("render")):
            self.assertEqual("falha_renderizacao", extrair_anexo(p, a).diagnosticos[0].tipo)
