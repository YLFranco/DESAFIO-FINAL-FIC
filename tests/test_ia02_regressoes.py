"""Regressões da auditoria IA02 com documentos e acervo sintéticos."""

import csv
import hashlib
import json
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

from app.contracts.v1.enums import ErroCodigo, FormatoEntrada
from app.services.documentos.adaptadores import adaptar_anexo, campos_das_fixtures_qa01
from app.services.documentos.modelos import Bloco, Limites, Pagina, Palavra, Regiao, Tabela
from app.services.documentos.ocr import _blocos, deduplicar
from app.services.documentos.pdf import _nova_extracao, _registrar_regiao_ocr, extrair_anexo
from app.services.documentos.texto import _continuacao_cronograma, indices_painel, ordenar_elementos
from scripts import extrair_acervo_pdf as institucional
from scripts.validar_acervo import CAMPOS, CAMPOS_CONFLITOS, CAMPOS_MANIFESTO, CAMPOS_REFERENCIAS
from tests.ia02_acervo import gerar_inspecao
from tests.test_extracao_pdf import anexo, fixture, pdf_sintetico, texto_pdf


def criar_bloco(id_bloco, texto, caixa, regiao=None):
    return Bloco(id=id_bloco, texto_bruto=texto, texto_tratado=texto, bbox=caixa, pagina=1,
                 regiao_id=regiao, metodo="tesseract" if regiao else "pdfplumber",
                 confirmacao="a_confirmar" if regiao else "observado")


class TestFidelidadeIA02(unittest.TestCase):
    def test_regioes_ocr_inteiras_em_uma_pagina_mista(self):
        esquerda = Regiao(id="e", bbox=(20., 80., 90., 200.), selecao="teste")
        direita = Regiao(id="d", bbox=(110., 90., 200., 155.), selecao="teste")
        blocos = [
            criar_bloco("c", "Cabeçalho", (10., 20., 220., 40.)),
            criar_bloco("e1", "Primeira esquerda", (20., 80., 80., 95.), "e"),
            criar_bloco("d1", "Primeira direita", (110., 90., 180., 105.), "d"),
            criar_bloco("e2", "Segunda esquerda", (20., 180., 80., 190.), "e"),
            criar_bloco("d2", "Segunda direita", (110., 130., 180., 148.), "d"),
            criar_bloco("r", "Rodapé", (10., 225., 220., 250.)),
        ]
        esperado = ["Cabeçalho", "Primeira esquerda", "Segunda esquerda",
                    "Primeira direita", "Segunda direita", "Rodapé"]
        for colunas in ([], [(0., 0., 100., 260.), (100., 0., 230., 260.)]):
            with self.subTest(colunas=bool(colunas)):
                texto = ordenar_elementos(blocos, [], colunas, [esquerda, direita])
                self.assertEqual(esperado, texto.splitlines())
                self.assertEqual(3, blocos[3].ordem)
                self.assertEqual((20., 180., 80., 190.), blocos[3].bbox)

    def test_tabela_aberta_e_bordas_duplas_sem_perda_ou_duplicacao(self):
        for duplas in (False, True):
            with self.subTest(duplas=duplas), tempfile.TemporaryDirectory() as pasta:
                linhas = [(50, y, 240, y) for y in (500, 540, 580)]
                linhas += [(x, 500, x, 580) for x in (50, 140)] + [(240, 500, 240, 540)]
                if duplas:
                    linhas += [(x+2, y, a+2, b) for x, y, a, b in linhas if x == a]
                stream = "".join(f"{x} {y} m {a} {b} l S\n" for x, y, a, b in linhas).encode()
                for x, y, texto in [(58, 560, "Topo"), (150, 560, "SEM_CELULA"),
                                     (58, 519, "Base"), (150, 519, "DIREITA")]:
                    stream += texto_pdf(x, y, texto)
                pdf = Path(pasta) / "grade.pdf"
                pdf.write_bytes(pdf_sintetico([stream]))
                r = extrair_anexo(pdf, anexo(pdf)).paginas[0]
                sobra = next(b for b in r.blocos if b.tabela_id and b.texto_bruto == "SEM_CELULA")
                self.assertEqual("a_confirmar", sobra.confirmacao)
                self.assertEqual("parcial", r.estado)
                self.assertIn("SEM_CELULA", r.texto_bruto)
                self.assertEqual(1, r.texto_tratado.count("SEM_CELULA"))
                self.assertEqual(1, r.texto_tratado.count("DIREITA"))
                self.assertTrue(any(d.bbox == sobra.bbox and d.elemento_id == sobra.id for d in r.diagnosticos))
                self.assertFalse(any("SEM_CELULA" in (c or "") for t in r.tabelas for l in t.linhas_tratadas for c in l))

    def test_celula_multilinha_nao_cria_outra_linha_da_tabela(self):
        tabela = Tabela(id="t", pagina=1, bbox=(10., 10., 90., 60.), conferencia="coerente_espacialmente",
                        linhas_brutas=[["Primeira\ncélula", "valor"], ["Segunda", "2"]],
                        linhas_tratadas=[["Primeira\ncélula", "valor"], ["Segunda", "2"]],
                        celulas=[[(10., 10., 50., 40.), (50., 10., 90., 40.)],
                                 [(10., 40., 50., 60.), (50., 40., 90., 60.)]])
        self.assertEqual("Primeira célula | valor\nSegunda | 2", ordenar_elementos([], [tabela], []))
        self.assertEqual("Primeira\ncélula", tabela.linhas_brutas[0][0])

    def test_painel_confere_sequencia_e_preserva_texto_adjacente(self):
        painel = ["Configurações de cookies", "Rejeitar"]
        digest = hashlib.sha256("\n".join(painel).encode()).hexdigest()
        proximo = [{"text": t, "x0": 5} for t in ["Horário da unidade", *painel, "Acesso ao serviço"]]
        self.assertEqual({1, 2}, indices_painel(proximo, [(2, digest)]))
        proximo.insert(2, {"text": "Informação institucional", "x0": 5})
        self.assertEqual(set(), indices_painel(proximo, [(2, digest)]))

    def test_continuacao_usa_bordas_sem_data_ancora(self):
        pagina = Mock(width=842, height=1191)
        pagina.horizontal_edges = [{"x0": 66, "x1": 747, "width": 681, "top": y} for y in (36, 64)]
        pagina.vertical_edges = [{"x0": x, "top": 36, "height": 56, "bottom": 92} for x in (66, 747)]
        _continuacao_cronograma(pagina)
        pagina.crop.assert_called_once_with((66., 36., 747., 92))
        self.assertEqual([36., 64., 92.],
                         pagina.crop.return_value.find_tables.call_args.args[0]["explicit_horizontal_lines"])

    def test_ocr_ruidoso_preserva_bruto_e_lacuna_posicional(self):
        # NC-07/NC-17: "xx==" é ruído e fica só no bruto; "7?" contém dígito e vira lacuna posicionada.
        r = Regiao(id="r1", bbox=(0., 0., 300., 100.), selecao="candidata_sem_texto_na_regiao")
        dados = {"text": ["Prazo", "2027", "xx==", "7?"], "conf": [90, 90, 15, 8],
                 "left": [1, 35, 1, 1], "top": [1, 1, 30, 50], "width": [20]*4, "height": [10]*4,
                 "block_num": [1]*4, "par_num": [1]*4, "line_num": [1, 1, 2, 3]}
        blocos = _blocos(dados, 1, r, (300, 100), 1)
        p = Pagina(numero=1, largura=300., altura=100.)
        _registrar_regiao_ocr(p, r, blocos, [], [], "")
        texto = ordenar_elementos(p.blocos, [], [], [r])
        self.assertEqual("Prazo 2027\n[OCR r1: trecho ilegível]", texto)
        self.assertEqual(["reconhecivel", "ruido", "ilegivel"], [b.qualidade_ocr for b in blocos])
        self.assertEqual("xx==", blocos[1].texto_bruto)
        self.assertEqual("parcial", r.leitura)
        self.assertEqual([("leitura_ocr_incompleta", blocos[2].bbox)], [(d.tipo, d.bbox) for d in p.diagnosticos])

    def test_ocr_sem_nenhuma_palavra_ainda_gera_diagnostico(self):
        p = Pagina(numero=1)
        r = Regiao(id="r1", bbox=(0., 0., 40., 20.), selecao="teste")
        _registrar_regiao_ocr(p, r, [], [], [], "")
        self.assertEqual("ilegivel", r.leitura)
        self.assertEqual("leitura_ocr_incompleta", p.diagnosticos[0].tipo)
        self.assertIn("leitura incompleta", ordenar_elementos(p.blocos, [], [], [r]))

    def test_deduplicacao_preserva_diferencas_materiais(self):
        for nativo, ocr in [
            ("A matrícula é permitida para todos os estudantes", "A matrícula não é permitida para todos os estudantes"),
            ("Prazo para matrícula é 12 dias", "Prazo para matrícula é 21 dias"),
            ("Encerramento previsto em 12/02/2027", "Encerramento previsto em 13/02/2027"),
            ("Valor de referência R$ 1.000", "Valor de referência R$ 1,000"),
            ("Matrícula autorizada mediante comprovante", "Matrícula autorizada"),
        ]:
            with self.subTest(nativo=nativo):
                b = criar_bloco("ocr", ocr, (0., 0., 160., 15.), "r1")
                palavras = [Palavra(texto=t, bbox=(i*10., 2., (i+1)*10., 12.)) for i, t in enumerate(nativo.split())]
                deduplicar(b, palavras)
                self.assertIsNone(b.descarte)
                self.assertEqual(ocr, b.texto_tratado)
                self.assertEqual("divergencia_ocr_nativo", b.comparacao_ocr.motivo)
                self.assertNotEqual(b.comparacao_ocr.apenas_nativo, b.comparacao_ocr.apenas_ocr)

    def test_duplicata_legitima_registra_fonte_e_escore(self):
        b = criar_bloco("ocr", "“AO USUÁRIO", (0., 0., 140., 20.), "r1")
        palavras = [Palavra(texto=t, bbox=(i*25., 2., (i+1)*25., 12.))
                    for i, t in enumerate(("Ao", "Usuário"))]
        deduplicar(b, palavras)
        self.assertEqual("duplicado_nativo", b.descarte)
        self.assertEqual("Ao Usuário", b.comparacao_ocr.texto_nativo)
        self.assertEqual(1., b.comparacao_ocr.similaridade)


def dados_ocr(linhas):
    """Saída no formato de image_to_data: uma linha por item, palavras com confiança."""
    dados = {k: [] for k in ("text", "conf", "left", "top", "width", "height", "block_num", "par_num", "line_num")}
    for n, linha in enumerate(linhas, 1):
        for i, (texto, conf) in enumerate(linha):
            for k, v in (("text", texto), ("conf", conf), ("left", 5 + 60*i), ("top", 20*n), ("width", 55),
                         ("height", 12), ("block_num", 1), ("par_num", 1), ("line_num", n)):
                dados[k].append(v)
    return dados


class TestQualidadeLinhaOCR(unittest.TestCase):
    """NC-17: conteúdo reconhecível permanece; lacunas ficam na posição original."""

    def regiao(self, linhas):
        r = Regiao(id="r1", bbox=(0., 0., 400., 20. * (len(linhas) + 2)), selecao="candidata_sem_texto_na_regiao")
        blocos = _blocos(dados_ocr(linhas), 1, r, (400, int(r.bbox[3])), 1)
        p = Pagina(numero=1, largura=400., altura=r.bbox[3])
        _registrar_regiao_ocr(p, r, blocos, [], [], "")
        return r, blocos, p, ordenar_elementos(p.blocos, [], [], [r])

    def test_classes_de_linha(self):
        casos = [
            ("reconhecivel", [("Garantir", 89), ("acesso,", 76)]),
            ("incerta", [("referência", 20), ("neciondal", 33)]),   # legível com confiança baixa
            ("incerta", [("em", 96), ("aprendizagem", 35)]),        # expressão curta relevante
            ("incerta", [("na", 96), ("sociedade.", 41)]),
            ("incerta", [("Instrtucsonal", 48)]),                    # erro de OCR, conteúdo reconhecível
            ("incerta", [("Ética", 93), ("-", 87), ("ser", 92), ("isal", 0), ("é", 81),
                         ("missões", 10), ("institudiondi", 18)]),  # rótulo legível, restante incerto
            ("ilegivel", [("DIE", 0)]),
            ("ilegivel", [("AA", 70), ("IIIGQLIAFA", 0), ("IRS", 0)]),
            ("ilegivel", [("VERA", 24), ("À", 67)]),
            ("incerta", [("12", 40)]),                               # número curto isolado
            ("incerta", [("MT", 92)]),                               # sigla curta com confiança alta
            ("ilegivel", [("7", 20)]),                               # dígito sem leitura: lacuna, não ruído
            ("ruido", [("—", 53)]),
            ("ruido", [("TT", 0)]),
            ("ruido", [("=", 34), ("|", 80)]),
        ]
        for esperado, linha in casos:
            with self.subTest(linha=linha):
                _, blocos, _, _ = self.regiao([linha])
                self.assertEqual(esperado, blocos[0].qualidade_ocr)
                recuperavel = esperado in {"reconhecivel", "incerta"}
                self.assertEqual("a_confirmar" if recuperavel else "ilegivel", blocos[0].confirmacao)
                self.assertEqual(" ".join(t for t, _ in linha), blocos[0].texto_bruto)
                if recuperavel:
                    # Sem correção ortográfica: o tratado só normaliza espaços e Unicode.
                    self.assertEqual(" ".join(t for t, _ in linha), blocos[0].texto_tratado)
                else:
                    self.assertEqual("", blocos[0].texto_tratado)

    def test_lacuna_posicional_impede_uniao_de_frases(self):
        r, blocos, p, texto = self.regiao([
            [("Garantir", 89), ("acesso,", 76)],
            [("DIE", 0)],
            [("—", 40)],
            [("seS", 0), ("A", 0)],
            [("na", 96), ("sociedade.", 41)],
            [("competência.", 0)],
        ])
        self.assertEqual(["Garantir acesso,", "[OCR r1: trecho ilegível]", "na sociedade.",
                          "[OCR r1: trecho ilegível]"], texto.splitlines())
        self.assertEqual("parcial", r.leitura)
        lacunas = [b for b in p.blocos if b.qualidade_ocr == "lacuna"]
        self.assertEqual(["linha_ocr:p1-r1-o1-2", "linha_ocr:p1-r1-o1-4"], lacunas[0].transformacoes)
        self.assertEqual((blocos[1].bbox[0], blocos[1].bbox[1], blocos[3].bbox[2], blocos[3].bbox[3]),
                         lacunas[0].bbox)
        self.assertEqual([(l.id, l.bbox) for l in lacunas], [(d.elemento_id, d.bbox) for d in p.diagnosticos])
        self.assertTrue(all(d.tipo == "leitura_ocr_incompleta" for d in p.diagnosticos))
        self.assertTrue(all(b.texto_bruto for b in blocos))
        ordem = [b.ordem for b in p.blocos if b.ordem]
        self.assertEqual(sorted(ordem), ordem)

    def test_numeros_e_datas_permanecem_a_confirmar_sem_ajuste(self):
        _, blocos, _, texto = self.regiao([[("Prazo", 30), ("12/02/2027", 35)], [("Vagas:", 25), ("120", 31)]])
        self.assertEqual(["incerta", "incerta"], [b.qualidade_ocr for b in blocos])
        self.assertEqual("Prazo 12/02/2027\nVagas: 120", texto)
        self.assertTrue(all(b.confirmacao == "a_confirmar" for b in blocos))

    def test_regiao_so_com_ruido_mantem_diagnostico_unico(self):
        r, _, p, texto = self.regiao([[("—", 53)], [("TT", 0)]])
        self.assertEqual("ilegivel", r.leitura)
        self.assertEqual("[OCR r1: leitura incompleta]", texto)
        self.assertEqual([("leitura_ocr_incompleta", "r1")], [(d.tipo, d.elemento_id) for d in p.diagnosticos])

    def test_linha_incerta_continua_sujeita_a_deduplicacao_estrita(self):
        r, blocos, _, _ = self.regiao([[("Matrícula", 40), ("permitida", 35)]])
        self.assertEqual("incerta", blocos[0].qualidade_ocr)
        b = blocos[0].model_copy(update={"descarte": None, "comparacao_ocr": None})
        nativo = [Palavra(texto=t, bbox=(5. + i*60, 20., 60. + i*60, 32.))
                  for i, t in enumerate(("Matrícula", "não", "permitida"))]
        deduplicar(b, nativo)
        self.assertIsNone(b.descarte)
        self.assertEqual(["não"], b.comparacao_ocr.apenas_nativo)


class TestLocalizadorIA02(unittest.TestCase):
    def test_rejeita_elemento_caixa_metodo_pagina_e_versao_incompativeis(self):
        pdf = fixture("03")
        declaracao = anexo(pdf)
        doc = extrair_anexo(pdf, declaracao)
        campo = campos_das_fixtures_qa01(doc)[0]
        self.assertTrue(adaptar_anexo(doc, declaracao, campos=[campo]).campos)
        for mudanca in ({"pagina": 9}, {"bbox": (9999., 9999., 10000., 10000.)},
                        {"bbox": (1., 1., 2., 2.)}, {"elemento": "inexistente"},
                        {"elemento": "p1-t1:linha999:coluna1"}, {"metodo": "tesseract"}):
            with self.subTest(mudanca=mudanca), self.assertRaises(ValueError):
                adaptar_anexo(doc, declaracao, campos=[replace(campo, **mudanca)])
        with self.assertRaises(ValueError):
            adaptar_anexo(doc.model_copy(update={"versao_extracao": 1}), declaracao)

    def test_falha_identificada_so_se_vincula_ao_mesmo_anexo(self):
        p = fixture("10")
        a = anexo(p)
        doc = extrair_anexo(p, a)
        self.assertEqual("falha", adaptar_anexo(doc, a).estado)
        self.assertEqual(a.sha256, doc.sha256)
        with self.assertRaises(ValueError):
            adaptar_anexo(doc, a.model_copy(update={"sha256": "1"*64}))

    def test_falha_sem_hash_explicita_vinculo_declarado(self):
        with tempfile.TemporaryDirectory() as pasta:
            p = Path(pasta) / "inexistente.pdf"
            a = anexo(p, dados=b"bytes declarados")
            doc = extrair_anexo(p, a)
        self.assertIsNone(doc.sha256)
        self.assertTrue(any("não pôde ser verificado" in x for x in adaptar_anexo(doc, a).alertas))
        with self.assertRaises(ValueError):
            adaptar_anexo(doc, a.model_copy(update={"protocolo": "LAB-EDU-0002"}))


class TestFalhaIntegridadeAnexoIA02(unittest.TestCase):
    """Revisão humana do PR #47 (P2): extrair→adaptar com metadados declarados divergentes."""

    def setUp(self):
        self.pdf = fixture("03")
        self.valido = anexo(self.pdf)
        self.divergencias = {
            "sha": {"sha256": "0" * 64},
            "tamanho": {"tamanho_bytes": self.valido.tamanho_bytes + 1},
            "sha_e_tamanho": {"sha256": "0" * 64, "tamanho_bytes": self.valido.tamanho_bytes - 1},
        }

    def extrair(self, mudanca):
        declarado = self.valido.model_copy(update=mudanca)
        return extrair_anexo(self.pdf, declarado), declarado

    def test_divergencia_vira_extracao_de_falha_estruturada(self):
        for nome, mudanca in self.divergencias.items():
            with self.subTest(divergencia=nome):
                doc, declarado = self.extrair(mudanca)
                saida = adaptar_anexo(doc, declarado, campos_das_fixtures_qa01(doc))
                self.assertEqual("falha", saida.estado)
                self.assertEqual([], saida.campos)
                self.assertEqual(ErroCodigo.ARQUIVO_INVALIDO, saida.erro.codigo)
                self.assertEqual(["integridade_divergente"], [d.tipo for d in saida.erro.detalhes])
                self.assertEqual(["anexo"], saida.erro.detalhes[0].local)
                self.assertEqual(doc.execucao_id, saida.erro.correlacao_id)
                self.assertEqual(str(doc.execucao_id), saida.id)
                self.assertEqual((declarado.id, declarado.formato), (saida.anexo_id, saida.formato))
                self.assertTrue(any("divergem do hash ou tamanho declarados" in a for a in saida.alertas))
                # O observado não é reescrito para coincidir com o declarado.
                self.assertEqual(self.valido.sha256, doc.sha256)
                self.assertEqual(self.valido.tamanho_bytes, doc.tamanho_bytes)
                self.assertEqual(declarado.sha256, doc.vinculo_anexo.sha256)

    def test_troca_posterior_de_metadados_ou_identidade_continua_recusada(self):
        doc, declarado = self.extrair(self.divergencias["sha"])
        trocas = {"anexo_original_correto": self.valido,
                  "outro_sha": declarado.model_copy(update={"sha256": "1" * 64}),
                  "outro_tamanho": declarado.model_copy(update={"tamanho_bytes": declarado.tamanho_bytes + 1}),
                  "protocolo": declarado.model_copy(update={"protocolo": "LAB-EDU-0002"}),
                  "formato": declarado.model_copy(update={"formato": FormatoEntrada.PDF_DIGITALIZADO}),
                  "identidade": declarado.model_copy(update={"id": "anexo-outro"})}
        for nome, outro in trocas.items():
            with self.subTest(troca=nome), self.assertRaises(ValueError):
                adaptar_anexo(doc, outro)
        doc_tam, declarado_tam = self.extrair(self.divergencias["tamanho"])
        for outro in (self.valido, declarado_tam.model_copy(update={"tamanho_bytes": self.valido.tamanho_bytes + 2})):
            with self.subTest(troca="tamanho_posterior"), self.assertRaises(ValueError):
                adaptar_anexo(doc_tam, outro)
        valido = extrair_anexo(self.pdf, self.valido)
        for mudanca in self.divergencias.values():
            with self.subTest(troca_apos_sucesso=mudanca), self.assertRaises(ValueError):
                adaptar_anexo(valido, self.valido.model_copy(update=mudanca))

    def test_resultado_inconsistente_nao_passa_so_pelo_diagnostico(self):
        doc, declarado = self.extrair(self.divergencias["sha"])
        valido = extrair_anexo(self.pdf, self.valido)
        diag = doc.diagnosticos[0]
        alterado = diag.model_copy(update={"tipo": "original_alterado"})
        forjados = {
            "concluida": {"estado": "concluida", "paginas": valido.paginas},
            "parcial": {"estado": "parcial", "paginas": valido.paginas},
            "falha_com_paginas": {"paginas": valido.paginas},
            "hash_nao_preservado": {"hash_preservado": False, "diagnosticos": [diag, alterado]},
            "hash_preservado_ausente": {"hash_preservado": None},
            "diagnostico_extra": {"diagnosticos": [diag, alterado]},
            "diagnostico_em_pagina": {"diagnosticos": [diag.model_copy(update={"pagina": 1})]},
            "codigo_diferente": {"diagnosticos": [diag.model_copy(
                update={"codigo": ErroCodigo.EXTRACAO_INCOMPLETA})]},
            "sem_diagnostico": {"diagnosticos": []},
        }
        for nome, update in forjados.items():
            with self.subTest(forjado=nome), self.assertRaises(ValueError):
                adaptar_anexo(doc.model_copy(update=update), declarado)
        # Resultado aproveitável cujos metadados não correspondem aos bytes, mesmo com o diagnóstico.
        vinculo = valido.vinculo_anexo.model_copy(update={"sha256": declarado.sha256})
        for estado in ("concluida", "parcial"):
            with self.subTest(aproveitavel=estado), self.assertRaises(ValueError):
                adaptar_anexo(valido.model_copy(update={"estado": estado, "vinculo_anexo": vinculo,
                                                        "diagnosticos": [diag]}), declarado)

    def test_ausente_corrompido_e_valido_preservados(self):
        with tempfile.TemporaryDirectory() as pasta:
            ausente = Path(pasta) / "ausente.pdf"
            a = anexo(ausente, dados=b"bytes declarados")
            doc = extrair_anexo(ausente, a)
        saida = adaptar_anexo(doc, a)
        self.assertEqual(("falha", ErroCodigo.ARQUIVO_INVALIDO, ["arquivo_indisponivel"]),
                         (saida.estado, saida.erro.codigo, [d.tipo for d in saida.erro.detalhes]))
        corrompido = fixture("10")
        a = anexo(corrompido)
        saida = adaptar_anexo(extrair_anexo(corrompido, a), a)
        self.assertEqual(("falha", ErroCodigo.ARQUIVO_INVALIDO, ["pdf_corrompido"]),
                         (saida.estado, saida.erro.codigo, [d.tipo for d in saida.erro.detalhes]))
        doc = extrair_anexo(self.pdf, self.valido)
        saida = adaptar_anexo(doc, self.valido, campos_das_fixtures_qa01(doc))
        self.assertEqual("concluida", saida.estado)
        self.assertIsNone(saida.erro)
        self.assertTrue(saida.campos)
        self.assertFalse(any("divergem" in x for x in saida.alertas))


def gravar_csv(raiz, nome, campos, linhas):
    with (raiz / f"{nome}.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, campos.split())
        w.writeheader()
        w.writerows(linhas)


@contextmanager
def acervo_sintetico(*, aprovado=True):
    with tempfile.TemporaryDirectory() as pasta:
        raiz = Path(pasta)
        acervo = raiz / "acervo"
        acervo.mkdir()
        pdf = pdf_sintetico([texto_pdf(55, 735, "Fonte institucional de teste")])
        sha = hashlib.sha256(pdf).hexdigest()
        fonte = dict.fromkeys(CAMPOS.split(), "")
        fonte.update(id_fonte="F99", titulo="Teste IA02", orgao="Teste", classificacao="NORMA",
                     situacao_coleta="LOCAL", formato="PDF", tipo_copia="PDF_ORIGINAL",
                     data_coleta="01/12/2020", arquivo_local="teste.pdf", ano_letivo="2027", versao="v1",
                     sha256=sha, servicos="SED10", url_origem="https://example.org",
                     tipo_documento="ato", vigencia_informada="Vigente", status_autorizacao="APROVADO",
                     responsavel_autorizacao="Curador sintético", data_autorizacao="2020-12-01",
                     justificativa_autorizacao="Somente teste")
        if not aprovado:
            fonte.update(status_autorizacao="PENDENTE_VALIDACAO", responsavel_autorizacao="",
                         data_autorizacao="", justificativa_autorizacao="")
        manifesto = dict(id_fonte="F99", caminho_zip="teste.pdf", nome_original="teste.pdf", formato="PDF",
                         bytes=str(len(pdf)), sha256=sha, classificacao="NORMA")
        gravar_csv(acervo, "inventario_fontes", CAMPOS, [fonte])
        gravar_csv(acervo, "manifesto_arquivos", CAMPOS_MANIFESTO, [manifesto])
        gravar_csv(acervo, "referencias", CAMPOS_REFERENCIAS, [])
        gravar_csv(acervo, "conflitos_fontes", CAMPOS_CONFLITOS, [])
        pacote = raiz / "teste.zip"
        with ZipFile(pacote, "w") as z:
            z.writestr("teste.pdf", pdf)
        with (patch.object(institucional, "RAIZ", raiz),
              patch.object(institucional, "ZIP_SHA", hashlib.sha256(pacote.read_bytes()).hexdigest())):
            yield pacote, raiz / "data" / "ia02", fonte


class TestGovernancaIA02(unittest.TestCase):
    def test_pendente_bloqueada_e_inspecao_isolada(self):
        with acervo_sintetico(aprovado=False) as (zip_path, raiz, _):
            with self.assertRaises(PermissionError):
                list(institucional.extrair_acervo(zip_path))
            d, = institucional.extrair_acervo(zip_path, inspecao=True)
            self.assertFalse(d.autorizado_ia01)
            saida = institucional.persistir_fonte(d, raiz, pacote=zip_path)
            self.assertEqual("inspecao", saida.relative_to(raiz).parts[0])
            with self.assertRaises(ValueError):
                institucional.persistir_fonte(d, raiz / "autorizado", pacote=zip_path)
            self.assertFalse((raiz / "autorizado").exists())

    def test_chamada_direta_nao_basta_nem_com_booleano_verdadeiro(self):
        with acervo_sintetico() as (zip_path, raiz, _):
            d = _nova_extracao("acervo_institucional", "F99", Limites(), "v1", autorizado=False)
            with self.assertRaises(PermissionError):
                institucional.persistir_fonte(d, raiz, pacote=zip_path)
            origem, = institucional.extrair_acervo(zip_path, inspecao=True)
            for mudanca in ({"autorizado_ia01": True}, {"inspecao": False, "autorizado_ia01": True}):
                with self.subTest(mudanca=mudanca), self.assertRaises(PermissionError):
                    institucional.persistir_fonte(origem.model_copy(update=mudanca), raiz, pacote=zip_path)
            self.assertFalse(raiz.exists())

    def test_aprovada_sintetica_exige_integridade_e_politica_vigente(self):
        with acervo_sintetico() as (zip_path, raiz, fonte):
            d, = institucional.extrair_acervo(zip_path)
            self.assertTrue(d.autorizado_ia01)
            for mudanca in ({"sha256": "1"*64}, {"versao_documento": "v2"}):
                with self.subTest(mudanca=mudanca), self.assertRaises(PermissionError):
                    institucional.persistir_fonte(d.model_copy(update=mudanca), raiz, pacote=zip_path)
            with self.assertRaises(PermissionError):
                institucional.persistir_fonte(d, raiz, pacote=zip_path, servico="SED01")
            saida = institucional.persistir_fonte(d, raiz, pacote=zip_path)
            self.assertEqual("autorizado", saida.relative_to(raiz).parts[0])
            fonte.update(status_autorizacao="PENDENTE_VALIDACAO", responsavel_autorizacao="",
                         data_autorizacao="", justificativa_autorizacao="")
            gravar_csv(zip_path.parent / "acervo", "inventario_fontes", CAMPOS, [fonte])
            with self.assertRaises(PermissionError):
                institucional.persistir_fonte(d, raiz / "revogacao", pacote=zip_path)

    def test_inspecao_rejeita_hash_versao_e_redirecionamento(self):
        with acervo_sintetico() as (zip_path, raiz, _):
            d, = institucional.extrair_acervo(zip_path, inspecao=True)
            for mudanca in ({"sha256": "0"*64}, {"versao_extracao": 1}, {"documento_id": "outro"}):
                with self.subTest(mudanca=mudanca), self.assertRaises(ValueError):
                    institucional.persistir_fonte(d.model_copy(update=mudanca), raiz, pacote=zip_path)
            (raiz / "autorizado").mkdir(parents=True)
            (raiz / "inspecao").symlink_to(raiz / "autorizado", target_is_directory=True)
            with self.assertRaises(ValueError):
                institucional.persistir_fonte(d, raiz, pacote=zip_path)
            self.assertFalse(list((raiz / "autorizado").iterdir()))

    def test_cli_continua_apos_persistencia_recusada(self):
        with acervo_sintetico(aprovado=False) as (zip_path, raiz, _):
            d, = institucional.extrair_acervo(zip_path, inspecao=True)
            falha = d.model_copy(update={"sha256": None, "hash_preservado": False, "estado": "falha"})
            args = ["extrair", str(zip_path), "--inspecao", "--saida", str(raiz)]
            stdout = StringIO()
            with (patch.object(institucional, "extrair_acervo", return_value=[falha, d]),
                  patch.object(sys, "argv", args), redirect_stdout(stdout)):
                self.assertEqual(1, institucional.main())
            primeiro, segundo = json.loads(stdout.getvalue())
            self.assertIn("erro_persistencia", primeiro)
            self.assertNotIn("erro_persistencia", segundo)
            self.assertEqual(1, len(list(raiz.rglob("resultado.json"))))

    def test_execucao_nova_ignora_artefato_antigo_mesmo_com_mtime_futuro(self):
        with acervo_sintetico(aprovado=False) as (zip_path, raiz, fonte):
            velho = raiz / "antigo" / "inspecao" / "F99" / fonte["sha256"] / "v1-a" / "resultado.json"
            velho.parent.mkdir(parents=True)
            velho.write_text('{"referencia_id":"F99","versao_extracao":1}', encoding="utf-8")
            os.utime(velho, (2_100_000_000, 2_100_000_000))
            docs = gerar_inspecao(zip_path, raiz / "atual", {"F99": 1})
            self.assertEqual(fonte["sha256"], docs["F99"]["sha256"])
            self.assertGreater(docs["F99"]["versao_extracao"], 1)
            self.assertTrue(velho.is_file())
            with self.assertRaises(FileExistsError):
                gerar_inspecao(zip_path, raiz / "atual", {"F99": 1})
