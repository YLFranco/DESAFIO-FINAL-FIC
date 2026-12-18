"""IA03: leitor DOCX (zipfile + xml.etree) e adaptação ao contrato v1."""

import hashlib
import io
import json
import socket
import tempfile
import unittest
import warnings
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from app.contracts.v1.enums import ErroCodigo, EstadoCampo, FormatoEntrada
from app.contracts.v1.models import AnexoV1, ExtracaoV1
from app.services.documentos.docx import adaptar_anexo_docx, campos_docx_qa01, extrair_docx
from app.services.documentos.midia import CampoMidia
from app.services.documentos.modelos_midia import LimitesDocx

QA = Path(__file__).resolve().parent / "qa01"
NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"')
TIPO = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def p(texto, extra=""):
    return f"<w:p>{extra}<w:r><w:t xml:space=\"preserve\">{texto}</w:t></w:r></w:p>"


def tc(texto, props=""):
    return f"<w:tc><w:tcPr>{props}</w:tcPr>{p(texto)}</w:tc>"


def tr(*celulas, props=""):
    return f"<w:tr>{props}{''.join(celulas)}</w:tr>"


EXCLUIDA = '<w:trPr><w:del w:id="1" w:author="x"/></w:trPr>'
CELULA_EXCLUIDA = '<w:cellDel w:id="2" w:author="x"/>'


def documento(corpo, prologo='<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'):
    return f'{prologo}<w:document {NS}><w:body>{corpo}<w:sectPr/></w:body></w:document>'


def pacote(corpo="", *, xml=None, tipo=TIPO, rels_doc="", extras=(), duplicar=None):
    tipos = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
             f'content-types"><Override PartName="/word/document.xml" ContentType="{tipo}"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/'
            '2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    docrels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/'
               f'package/2006/relationships">{rels_doc}</Relationships>')
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", tipos)
            z.writestr("_rels/.rels", rels)
            conteudo = xml if xml is not None else documento(corpo)
            z.writestr("word/document.xml", conteudo if isinstance(conteudo, bytes) else conteudo.encode())
            z.writestr("word/_rels/document.xml.rels", docrels)
            for nome, dados in extras:
                z.writestr(nome, dados)
            if duplicar:
                z.writestr(duplicar, b"<x/>")
    return buffer.getvalue()


def anexo_de(dados, nome="anexo.docx", **troca):
    base = dict(id="anexo-docx", protocolo="LAB-EDU-0005", formato=FormatoEntrada.DOCX, nome_original=nome,
                tipo_mime=MIME, tamanho_bytes=max(1, len(dados)), sha256=hashlib.sha256(dados).hexdigest(),
                recebido_em=datetime(2026, 12, 14, tzinfo=UTC))
    return AnexoV1(**{**base, **troca})


class BaseDocx(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)

    def ler(self, dados, limites=None, **troca):
        caminho = self.raiz / "entrada.docx"
        caminho.write_bytes(dados)
        anexo = anexo_de(dados, **troca)
        return extrair_docx(caminho, anexo, limites=limites), anexo

    def recusa(self, dados, tipo, limites=None):
        doc, anexo = self.ler(dados, limites)
        self.assertEqual(doc.estado, "falha")
        self.assertEqual([d.tipo for d in doc.diagnosticos], [tipo])
        self.assertEqual(doc.elementos, [])
        ex = adaptar_anexo_docx(doc, anexo)
        self.assertEqual(ex.erro.codigo, ErroCodigo.ARQUIVO_INVALIDO)
        ExtracaoV1.model_validate(json.loads(ex.model_dump_json()))
        return doc


class TestQAENT05(BaseDocx):
    def test_fixture_confere_com_gabarito(self):
        caminho = QA / "originais" / "QA-ENT-05_documento.docx"
        gabarito = next(i for i in json.loads((QA / "gabaritos" / "extracoes.json").read_text(encoding="utf-8"))["itens"]
                        if i["entrada"] == "QA-ENT-05")
        anexo = anexo_de(caminho.read_bytes(), nome=caminho.name)
        doc = extrair_docx(caminho, anexo)
        self.assertEqual(doc.estado, "concluida")
        self.assertTrue(doc.hash_preservado)
        p3 = next(e for e in doc.elementos if e.id == "p3")
        self.assertEqual(p3.texto_tratado, gabarito["texto_esperado"])
        self.assertEqual(p3.localizador, "corpo, parágrafo 3")
        self.assertEqual([e.id for e in doc.elementos], ["p1", "p2", "p3", "t1"])
        ex = adaptar_anexo_docx(doc, anexo, campos_docx_qa01(doc))
        valores = {c.nome: c.valor for c in ex.campos}
        tabela = gabarito["tabela_esperada"]
        self.assertEqual(valores, {"categoria_de_teste": tabela["Serviço de teste"], "ciclo": tabela["Ciclo"],
                                   "estudante": tabela["Estudante de teste"]})
        self.assertEqual([c.origem.localizador for c in ex.campos],
                         [f"corpo, tabela 1, linha {i}, coluna 2 [t1:l{i}:c2]" for i in (2, 3, 4)])
        self.assertTrue(all(c.origem.pagina is None and c.origem.formato == FormatoEntrada.DOCX for c in ex.campos))
        self.assertEqual(ex.estado, "concluida")
        self.assertIsNone(ex.erro)
        ExtracaoV1.model_validate(json.loads(ex.model_dump_json()))


class TestEstrutura(BaseDocx):
    def test_ordem_entre_paragrafos_e_tabelas(self):
        tabela = "<w:tbl><w:tr>{}</w:tr></w:tbl>"
        corpo = (p("A") + tabela.format(tc("T1")) + p("") + p("B") + tabela.format(tc("T2"))
                 + "<w:sdt><w:sdtContent>" + p("C") + "</w:sdtContent></w:sdt>")
        doc, _ = self.ler(pacote(corpo))
        self.assertEqual([(e.id, e.ordem) for e in doc.elementos],
                         [("p1", 1), ("t1", 2), ("p3", 3), ("t2", 4), ("p4", 5)])
        self.assertEqual(doc.texto_tratado, "A\n\nT1\n\nB\n\nT2\n\nC")

    def test_localizadores_deterministicos_sem_pagina(self):
        dados = pacote(p("um") + p("dois"))
        a, _ = self.ler(dados)
        b, _ = self.ler(dados)
        self.assertEqual([(e.id, e.localizador) for e in a.elementos], [(e.id, e.localizador) for e in b.elementos])
        self.assertNotIn("página", " ".join(e.localizador for e in a.elementos))

    def test_celulas_mescladas(self):
        corpo = ("<w:tbl><w:tblGrid><w:gridCol/><w:gridCol/><w:gridCol/></w:tblGrid>"
                 f"<w:tr>{tc('Cabeçalho', '<w:gridSpan w:val=\"2\"/>')}{tc('X')}</w:tr>"
                 f"<w:tr>{tc('Vertical', '<w:vMerge w:val=\"restart\"/>')}{tc('b')}{tc('c')}</w:tr>"
                 f"<w:tr>{tc('', '<w:vMerge/>')}{tc('e')}{tc('f')}</w:tr></w:tbl>")
        doc, anexo = self.ler(pacote(corpo))
        grade = doc.elementos[0].celulas
        self.assertEqual([(c.coluna, c.texto_tratado, c.mescla) for c in grade[0]],
                         [(1, "Cabeçalho", "origem"), (2, None, "continuacao_horizontal"), (3, "X", None)])
        self.assertEqual(grade[0][1].origem, (1, 1))
        self.assertEqual(grade[1][0].mescla, "origem")
        self.assertEqual((grade[2][0].mescla, grade[2][0].origem, grade[2][0].texto_tratado),
                         ("continuacao_vertical", (2, 1), None))
        self.assertEqual([c.texto_tratado for c in grade[2][1:]], ["e", "f"])
        with self.assertRaisesRegex(ValueError, "mescla"):
            adaptar_anexo_docx(doc, anexo, [CampoMidia("x", "y", EstadoCampo.A_CONFIRMAR, "t1:l3:c1")])
        ex = adaptar_anexo_docx(doc, anexo, [CampoMidia("x", "Vertical", EstadoCampo.APRESENTADO_LEGIVEL, "t1:l2:c1")])
        self.assertEqual(ex.campos[0].origem.localizador, "corpo, tabela 1, linha 2, coluna 1 [t1:l2:c1]")

    def test_valor_inexistente_no_elemento_e_recusado(self):
        doc, anexo = self.ler(pacote(p("Texto real")))
        with self.assertRaisesRegex(ValueError, "não consta"):
            adaptar_anexo_docx(doc, anexo, [CampoMidia("x", "inventado", EstadoCampo.APRESENTADO_LEGIVEL, "p1")])
        with self.assertRaisesRegex(ValueError, "inexistente"):
            adaptar_anexo_docx(doc, anexo, [CampoMidia("x", None, EstadoCampo.A_CONFIRMAR, "p9")])

    def test_documento_vazio(self):
        doc, anexo = self.ler(pacote(""))
        self.assertEqual((doc.estado, doc.elementos), ("concluida", []))
        self.assertIn("Nenhum texto encontrado no corpo do documento.", adaptar_anexo_docx(doc, anexo).alertas)

    def test_revisao_exclui_texto_removido_e_mantem_insercao(self):
        corpo = ('<w:p><w:r><w:t>Mantido </w:t></w:r><w:del w:id="1" w:author="x"><w:r><w:delText>APAGADO</w:delText>'
                 '</w:r></w:del><w:ins w:id="2" w:author="x"><w:r><w:t>inserido</w:t></w:r></w:ins>'
                 '<w:moveFrom w:id="3"><w:r><w:t>MOVIDO_ORIGEM</w:t></w:r></w:moveFrom></w:p>')
        doc, _ = self.ler(pacote(corpo))
        self.assertEqual(doc.texto_tratado, "Mantido inserido")
        self.assertNotIn("APAGADO", doc.texto_bruto)
        self.assertNotIn("MOVIDO_ORIGEM", doc.texto_bruto)
        self.assertTrue(any("removido" in a for a in doc.alertas))
        self.assertTrue(any("inserido" in a for a in doc.alertas))

    def test_linha_excluida_por_revisao_nao_fornece_valor(self):
        """Caso da auditoria: Ciclo 2026 em linha com ``w:trPr/w:del`` e Ciclo 2027 na linha vigente."""
        doc, anexo = self.ler(pacote(f"<w:tbl>{tr(tc('Ciclo'), tc('2026'), props=EXCLUIDA)}"
                                     f"{tr(tc('Ciclo'), tc('2027'))}</w:tbl>"))
        ex = adaptar_anexo_docx(doc, anexo, campos_docx_qa01(doc))
        self.assertEqual([(c.nome, c.valor, c.estado, c.origem.localizador) for c in ex.campos],
                         [("ciclo", 2027, EstadoCampo.APRESENTADO_LEGIVEL,
                           "corpo, tabela 1, linha 2, coluna 2 [t1:l2:c2]")])
        # Só o conteúdo: datas de execução e identificadores podem conter "2026".
        for conteudo in (doc.texto_bruto, doc.texto_tratado, *(e.model_dump_json() for e in doc.elementos),
                         *(c.model_dump_json() for c in ex.campos)):
            self.assertNotIn("2026", conteudo)
        self.assertTrue(any("removido" in a for a in ex.alertas))
        for elemento in ("t1:l1:c1", "t1:l1:c2"):
            with self.assertRaisesRegex(ValueError, "excluída"):
                adaptar_anexo_docx(doc, anexo, [CampoMidia("ciclo", None, EstadoCampo.A_CONFIRMAR, elemento)])
        # Se a única linha com o valor foi excluída, o campo fica ausente.
        doc, _ = self.ler(pacote(f"<w:tbl>{tr(tc('Ciclo'), tc('2026'), props=EXCLUIDA)}</w:tbl>{p('fim')}"
                                 f"<w:tbl>{tr(tc('outra'))}</w:tbl>"))
        self.assertEqual((campos_docx_qa01(doc), doc.texto_tratado), ([], "fim\n\noutra"))
        self.assertEqual([(e.id, e.ordem) for e in doc.elementos], [("p1", 1), ("t2", 2)])

    def test_celula_excluida_mantem_colunas_sem_conteudo(self):
        doc, _ = self.ler(pacote(f"<w:tbl>{tr(tc('a'), tc('APAGADA', CELULA_EXCLUIDA), tc('c'))}</w:tbl>"))
        self.assertEqual([(c.coluna, c.texto_tratado) for c in doc.elementos[0].celulas[0]],
                         [(1, "a"), (2, None), (3, "c")])
        self.assertNotIn("APAGADA", doc.model_dump_json())

    def test_linha_excluida_entre_celulas_mescladas(self):
        inicio, continua = '<w:vMerge w:val="restart"/>', "<w:vMerge/>"
        # Linha do meio excluída: a continuação segue apontando para a origem vigente.
        doc, _ = self.ler(pacote(f"<w:tbl>{tr(tc('Origem', inicio), tc('a'))}"
                                 f"{tr(tc('', continua), tc('APAGADA'), props=EXCLUIDA)}"
                                 f"{tr(tc('', continua), tc('c'))}</w:tbl>"))
        grade = doc.elementos[0].celulas
        self.assertEqual((grade[1], grade[2][0].origem, grade[2][1].texto_tratado), ([], (1, 1), "c"))
        # Origem excluída: a continuação não herda o conteúdo dela nem o de uma mescla anterior.
        doc, _ = self.ler(pacote(f"<w:tbl>{tr(tc('Anterior', inicio), tc('a'))}"
                                 f"{tr(tc('APAGADA', inicio), tc('b'), props=EXCLUIDA)}"
                                 f"{tr(tc('', continua), tc('c'))}</w:tbl>"))
        grade = doc.elementos[0].celulas
        self.assertEqual((grade[2][0].origem, grade[2][0].texto_tratado, grade[2][1].linha), (None, None, 3))
        self.assertNotIn("APAGADA", doc.model_dump_json())

    def test_continuacao_com_origem_excluida_nao_vira_conteudo_legivel(self):
        """Segunda auditoria: o texto residual da continuação era promovido a valor legível."""
        inicio, continua = '<w:vMerge w:val="restart"/>', "<w:vMerge/>"
        residual = tr(tc("Ciclo"), tc("2026", continua))
        for nome, origem in (("linha", tr(tc("Ciclo"), tc("2025", inicio), props=EXCLUIDA)),
                             ("celula", tr(tc("Ciclo"), tc("2025", inicio + CELULA_EXCLUIDA)))):
            with self.subTest(origem_excluida_por=nome):
                doc, anexo = self.ler(pacote(f"<w:tbl>{origem}{residual}{tr(tc('Serviço de teste'), tc('SED10'))}</w:tbl>"))
                ex = adaptar_anexo_docx(doc, anexo, campos_docx_qa01(doc))
                self.assertEqual([(c.nome, c.origem.localizador) for c in ex.campos],
                                 [("categoria_de_teste", "corpo, tabela 1, linha 3, coluna 2 [t1:l3:c2]")])
                self.assertEqual((ex.estado, ex.erro.codigo), ("parcial", ErroCodigo.EXTRACAO_INCOMPLETA))
                self.assertEqual([(d.tipo, d.local[1]) for d in ex.erro.detalhes],
                                 [("conteudo_nao_suportado:mescla_sem_origem", "corpo, tabela 1, linha 2, coluna 2")])
                self.assertNotRegex(doc.texto_tratado, "2025|2026")
                with self.assertRaisesRegex(ValueError, "mescla"):
                    adaptar_anexo_docx(doc, anexo, [CampoMidia("ciclo", 2026, EstadoCampo.APRESENTADO_LEGIVEL, "t1:l2:c2")])
        # Em tabela aninhada, o texto residual também não chega à célula externa.
        interna = f"<w:tbl>{tr(tc('2025', inicio), props=EXCLUIDA)}{tr(tc('2026', continua), tc('ok'))}</w:tbl>"
        doc, _ = self.ler(pacote(f"<w:tbl>{tr('<w:tc>' + interna + '</w:tc>')}</w:tbl>"))
        self.assertEqual((doc.texto_tratado, doc.estado), ("ok", "parcial"))
        # Controle positivo: mescla legítima e linha inserida por revisão seguem aproveitáveis.
        inserida = EXCLUIDA.replace("w:del", "w:ins")
        doc, anexo = self.ler(pacote(f"<w:tbl>{tr(tc('Ciclo'), tc('2027', inicio), props=inserida)}"
                                     f"{tr(tc('outro'), tc('', continua))}</w:tbl>"))
        self.assertEqual((doc.estado, doc.elementos[0].celulas[1][1].origem), ("concluida", (1, 2)))
        ex = adaptar_anexo_docx(doc, anexo, [CampoMidia("ciclo", 2027, EstadoCampo.APRESENTADO_LEGIVEL, "t1:l1:c2")])
        self.assertEqual(ex.campos[0].valor, 2027)

    def test_revisao_em_tabela_aninhada(self):
        interna = (f"<w:tbl>{tr(tc('APAGADA'), props=EXCLUIDA)}{tr(tc('vigente'), tc('SUMIU', CELULA_EXCLUIDA))}</w:tbl>")
        doc, _ = self.ler(pacote(f"<w:tbl>{tr('<w:tc>' + interna + p('fim') + '</w:tc>')}</w:tbl>"))
        self.assertEqual(doc.elementos[0].celulas[0][0].texto_tratado, "vigente\nfim")
        # Tabela aninhada dentro de linha excluída também não é lida.
        doc, _ = self.ler(pacote(f"<w:tbl>{tr('<w:tc>' + interna + '</w:tc>', props=EXCLUIDA)}{tr(tc('x'))}</w:tbl>"))
        self.assertEqual(doc.texto_tratado, "x")

    def test_linha_inserida_por_revisao_permanece(self):
        doc, _ = self.ler(pacote(f"<w:tbl>{tr(tc('nova'), props=EXCLUIDA.replace('w:del', 'w:ins'))}</w:tbl>"))
        self.assertEqual(doc.texto_tratado, "nova")

    def test_campos_nao_executados(self):
        corpo = ('<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> INCLUDETEXT "http://x.invalid"'
                 ' </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>resultado salvo</w:t>'
                 '</w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')
        doc, _ = self.ler(pacote(corpo))
        self.assertEqual(doc.texto_tratado, "resultado salvo")
        self.assertNotIn("INCLUDETEXT", doc.texto_bruto)
        self.assertTrue(any("sem recálculo" in a for a in doc.alertas))


class TestBarreiras(BaseDocx):
    def test_vazio_corrompido_e_assinatura(self):
        self.recusa(b"", "arquivo_vazio")
        self.recusa(b"%PDF-1.7 nao e docx", "assinatura_docx_invalida")
        self.recusa(pacote(p("x"))[:200], "docx_corrompido")
        self.recusa(pacote(xml="<w:document"), "xml_invalido")

    def test_zip_com_membros_duplicados(self):
        self.recusa(pacote(p("x"), duplicar="word/document.xml"), "membro_duplicado")
        self.recusa(pacote(p("x"), extras=[("Word/Document.XML", b"<x/>")]), "membro_duplicado")

    def test_nomes_de_membro_perigosos(self):
        self.recusa(pacote(p("x"), extras=[("../fora.xml", b"<x/>")]), "membro_nome_invalido")

    def test_limites_de_recursos(self):
        self.recusa(pacote(p("x"), extras=[(f"m{i}.xml", b"<x/>") for i in range(10)]), "limite_membros",
                    LimitesDocx(membros=5))
        bomba = [("word/media/zeros.bin", b"\0" * (3 * 1024 * 1024))]
        self.recusa(pacote(p("x"), extras=bomba), "razao_compressao")
        self.recusa(pacote(p("x"), extras=bomba), "limite_descompactado", LimitesDocx(bytes_descompactados=1024 * 1024))
        profundo = documento("<w:p>" + "<w:r>" * 100 + "</w:r>" * 100 + "</w:p>")
        self.recusa(pacote(xml=profundo), "limite_profundidade_xml")
        self.recusa(pacote(p("x") * 50), "limite_elementos_xml", LimitesDocx(elementos_xml=60))
        self.recusa(pacote(p("x" * 500)), "limite_caracteres", LimitesDocx(caracteres_documento=100))

    def test_doctype_e_entidades_em_varias_codificacoes(self):
        dtd = '<!DOCTYPE w:document [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
        corpo = p("&b;")
        utf8 = documento(corpo, '<?xml version="1.0" encoding="UTF-8"?>' + dtd)
        self.recusa(pacote(xml=utf8.encode("utf-8")), "xml_dtd_proibido")
        utf16 = documento(corpo, '<?xml version="1.0" encoding="UTF-16"?>' + dtd)
        self.recusa(pacote(xml=utf16.encode("utf-16")), "xml_dtd_proibido")
        sem_decl = documento(corpo, dtd)
        self.recusa(pacote(xml=sem_decl.encode("utf-16-be")), "xml_dtd_proibido")  # expat detecta UTF-16 sem BOM
        self.recusa(pacote(xml=b"\xfe\xff" + sem_decl.encode("utf-16-be")), "xml_dtd_proibido")
        externo = documento(p("x"), '<?xml version="1.0"?><!DOCTYPE d SYSTEM "http://x.invalid/d.dtd">')
        self.recusa(pacote(xml=externo), "xml_dtd_proibido")
        latin = documento(p("x"), '<?xml version="1.0" encoding="ISO-8859-1"?>')
        self.recusa(pacote(xml=latin.encode("latin-1")), "xml_codificacao_nao_suportada")

    def test_objetos_incorporados_e_macros_nao_executados(self):
        corpo = p("antes") + '<w:p><w:r><w:object><w:t>oculto</w:t></w:object></w:r></w:p>' + p("depois")
        extras = [("word/embeddings/oleObject1.bin", b"MZ\x90\x00"), ("word/vbaProject.bin", b"\xd0\xcf\x11\xe0")]
        doc, anexo = self.ler(pacote(corpo, extras=extras))
        self.assertEqual(doc.estado, "parcial")
        self.assertEqual(doc.texto_tratado, "antes\n\ndepois")
        self.assertIn("conteudo_nao_suportado:objeto_incorporado", [d.tipo for d in doc.diagnosticos])
        self.assertTrue(any("macro foi ignorada" in a for a in doc.alertas))
        self.assertTrue(any("não foram abertos" in a for a in doc.alertas))
        ex = adaptar_anexo_docx(doc, anexo)
        self.assertEqual(ex.erro.codigo, ErroCodigo.EXTRACAO_INCOMPLETA)
        macro = "application/vnd.ms-word.document.macroEnabled.main+xml"
        self.recusa(pacote(p("x"), tipo=macro), "docx_com_macro")

    def test_relacoes_externas_sem_acesso_a_rede(self):
        rels = ('<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                'attachedTemplate" Target="http://servidor.invalid/modelo.dotm" TargetMode="External"/>')
        with patch.object(socket.socket, "connect", side_effect=AssertionError("rede")) as conectar, \
                patch("socket.create_connection", side_effect=AssertionError("rede")) as criar:
            doc, anexo = self.ler(pacote(p("x"), rels_doc=rels))
        conectar.assert_not_called()
        criar.assert_not_called()
        self.assertEqual(doc.estado, "concluida")
        ex = adaptar_anexo_docx(doc, anexo)
        self.assertTrue(any("sem acesso à rede" in a for a in ex.alertas))
        self.assertNotIn("servidor.invalid", ex.model_dump_json())

    def test_parte_secundaria_com_texto_e_diagnosticada(self):
        cab = documento("").replace("w:document", "w:hdr").replace("<w:body>", "").replace("<w:sectPr/></w:body>", "")
        cab = cab.replace("</w:hdr>", p("Cabeçalho") + "</w:hdr>")
        doc, _ = self.ler(pacote(p("x"), extras=[("word/header1.xml", cab)]))
        self.assertEqual(doc.estado, "parcial")
        self.assertIn("conteudo_nao_suportado:parte_secundaria", [d.tipo for d in doc.diagnosticos])

    def test_formato_declarado_diferente(self):
        dados = pacote(p("x"))
        caminho = self.raiz / "a.docx"
        caminho.write_bytes(dados)
        doc = extrair_docx(caminho, anexo_de(dados, formato=FormatoEntrada.PDF_TEXTUAL))
        self.assertEqual([d.tipo for d in doc.diagnosticos], ["formato_invalido"])


class TestIntegridadeDocx(BaseDocx):
    def setUp(self):
        super().setUp()
        self.dados = pacote(p("conteúdo"))
        self.caminho = self.raiz / "a.docx"
        self.caminho.write_bytes(self.dados)
        self.anexo = anexo_de(self.dados)

    def falha_integra(self, anexo):
        doc = extrair_docx(self.caminho, anexo)
        self.assertEqual([d.tipo for d in doc.diagnosticos], ["integridade_divergente"])
        ex = adaptar_anexo_docx(doc, anexo)
        self.assertEqual((ex.estado, ex.campos, ex.erro.codigo), ("falha", [], ErroCodigo.ARQUIVO_INVALIDO))
        self.assertIn("Nenhum campo foi extraído", " ".join(ex.alertas))
        ExtracaoV1.model_validate(json.loads(ex.model_dump_json()))
        return doc

    def test_sha_divergente(self):
        self.falha_integra(self.anexo.model_copy(update={"sha256": "0" * 64}))

    def test_tamanho_divergente(self):
        self.falha_integra(self.anexo.model_copy(update={"tamanho_bytes": len(self.dados) + 1}))

    def test_arquivo_ausente(self):
        doc = extrair_docx(self.raiz / "nao-existe.docx", self.anexo)
        self.assertEqual([d.tipo for d in doc.diagnosticos], ["arquivo_indisponivel"])
        ex = adaptar_anexo_docx(doc, self.anexo)
        self.assertEqual(ex.estado, "falha")
        self.assertIn("hash dos bytes não pôde ser verificado", " ".join(ex.alertas))

    def test_arquivo_corrompido(self):
        corrompido = self.dados[:-30]
        self.caminho.write_bytes(corrompido)
        anexo = anexo_de(corrompido)
        doc = extrair_docx(self.caminho, anexo)
        self.assertEqual(doc.estado, "falha")
        self.assertEqual(adaptar_anexo_docx(doc, anexo).erro.codigo, ErroCodigo.ARQUIVO_INVALIDO)

    def test_troca_posterior_de_metadados_e_id(self):
        doc = extrair_docx(self.caminho, self.anexo)
        self.assertEqual(doc.estado, "concluida")
        with self.assertRaisesRegex(ValueError, "Identidade"):
            adaptar_anexo_docx(doc, self.anexo.model_copy(update={"sha256": "1" * 64}))
        with self.assertRaisesRegex(ValueError, "Identidade"):
            adaptar_anexo_docx(doc, self.anexo.model_copy(update={"protocolo": "LAB-EDU-9999"}))
        with self.assertRaisesRegex(ValueError, "contexto"):
            adaptar_anexo_docx(doc, self.anexo.model_copy(update={"id": "outro-anexo"}))

    def test_resultado_aproveitavel_com_integridade_divergente(self):
        doc = extrair_docx(self.caminho, self.anexo)
        doc.hash_preservado = False
        with self.assertRaisesRegex(ValueError, "Integridade"):
            adaptar_anexo_docx(doc, self.anexo)
        doc = self.falha_integra(self.anexo.model_copy(update={"sha256": "0" * 64}))
        doc.estado = "concluida"
        with self.assertRaises(ValueError):
            adaptar_anexo_docx(doc, self.anexo.model_copy(update={"sha256": "0" * 64}))

    def test_original_alterado_durante_leitura(self):
        from app.services.documentos import docx as modulo
        original = modulo._ler_docx

        def trocar(doc, dados):
            original(doc, dados)
            self.caminho.write_bytes(pacote(p("trocado")))
        with patch.object(modulo, "_ler_docx", trocar):
            doc = extrair_docx(self.caminho, self.anexo)
        self.assertEqual((doc.estado, doc.elementos, doc.hash_preservado), ("falha", [], False))
        with self.assertRaises(ValueError):
            adaptar_anexo_docx(doc, self.anexo)


if __name__ == "__main__":
    unittest.main()
