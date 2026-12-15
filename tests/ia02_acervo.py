"""Verificação institucional explícita. Fora da descoberta de um clone limpo."""

import csv
import hashlib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from app.services.documentos.modelos import Documento, VERSAO_EXTRACAO
from scripts.extrair_acervo_pdf import extrair_acervo, persistir_fonte
from scripts.validar_acervo import ZIP_SHA

RAIZ = Path(__file__).resolve().parents[1]
ACERVO = RAIZ / "acervo"
ZIP = Path(os.environ.get("IA02_ZIP", RAIZ.parent / "materiais" /
                          "Pesquisa sobre o Orgão-20261212T190153Z-1-001.zip"))
RESULTADOS = os.environ.get("IA02_RESULTADOS")
FONTES = {"F02": 10, "F04": 2, "F06": 4, "F07": 55, "F10": 4, "F11": 7}


def gerar_inspecao(pacote, execucao, fontes=FONTES):
    """Cria uma raiz inédita. Lê somente os caminhos retornados nesta execução."""
    execucao.mkdir(mode=0o700)
    inspecoes = {}
    for doc in extrair_acervo(pacote, inspecao=True, ids=fontes):
        id_fonte = doc.referencia_id
        if id_fonte not in fontes or id_fonte in inspecoes:
            raise ValueError("Fonte inesperada ou repetida na execução.")
        pasta = persistir_fonte(doc, execucao, pacote=pacote)
        caminho_esperado = execucao.resolve() / "inspecao" / id_fonte / doc.sha256 / pasta.name
        if pasta != caminho_esperado or pasta.name != f"v{VERSAO_EXTRACAO}-{doc.execucao_id}":
            raise ValueError("Artefato fora da execução atual.")
        lido = Documento.model_validate_json((pasta / "resultado.json").read_bytes())
        if (lido.execucao_id != doc.execucao_id or lido.documento_id != doc.documento_id
                or lido.referencia_id != id_fonte or lido.sha256 != doc.sha256
                or lido.versao_extracao != VERSAO_EXTRACAO or not lido.inspecao or lido.autorizado_ia01
                or lido.paginas_total != fontes[id_fonte] or len(lido.paginas) != fontes[id_fonte]):
            raise ValueError("Artefato incompleto ou não correspondente à execução.")
        inspecoes[id_fonte] = lido.model_dump(mode="json")
    if inspecoes.keys() != fontes.keys():
        raise ValueError("Execução institucional incompleta.")
    return inspecoes


def termos(documento):
    return {nome: hashlib.sha256((ACERVO / nome).read_bytes()).hexdigest() for nome in documento}


class TestInspecaoInstitucional(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ZIP.is_file():
            raise unittest.SkipTest("ZIP controlado da IA01 indisponível.")
        cls.originais_ia01 = termos(("inventario_fontes.csv", "manifesto_arquivos.csv", "conflitos_fontes.csv"))
        if RESULTADOS:
            execucao = Path(RESULTADOS)
        else:
            pasta = tempfile.TemporaryDirectory(prefix="ia02-testes-")
            cls.addClassCleanup(pasta.cleanup)
            execucao = Path(pasta.name) / "atual"
        cls.docs = gerar_inspecao(ZIP, execucao)

    def pagina(self, fonte, numero):
        return self.docs[fonte]["paginas"][numero - 1]

    def test_hashes_paginas_e_isolamento(self):
        with ZIP.open("rb") as f:
            self.assertEqual(ZIP_SHA, hashlib.file_digest(f, "sha256").hexdigest())
        with (ACERVO / "inventario_fontes.csv").open(encoding="utf-8", newline="") as f:
            fontes = {r["id_fonte"]: r for r in csv.DictReader(f)}
        for i, total in FONTES.items():
            with self.subTest(fonte=i):
                d = self.docs[i]
                self.assertEqual(fontes[i]["sha256"], d["sha256"])
                self.assertEqual(fontes[i]["versao"], d["versao_documento"])
                self.assertTrue(d["hash_preservado"] and d["inspecao"])
                self.assertFalse(d["autorizado_ia01"])
                self.assertEqual("acervo_institucional", d["origem"])
                self.assertEqual(total, d["paginas_total"])
                self.assertEqual(list(range(1, total+1)), [p["numero"] for p in d["paginas"]])
                self.assertTrue(all(p["texto_bruto"] and p["glifos"] for p in d["paginas"]))
        self.assertEqual(self.originais_ia01, termos(self.originais_ia01))

    def test_operacional_consulta_ia01(self):
        with self.assertRaises(PermissionError):
            next(extrair_acervo(ZIP, ids=("F07",)))
        self.assertEqual(self.originais_ia01, termos(self.originais_ia01))

    def test_textual_f11(self):
        self.assertTrue(all(p["classificacao"] == "textual" and p["metodos"] == ["pdfplumber"]
                            for p in self.docs["F11"]["paginas"]))

    def test_colunas_e_tabela_f06(self):
        for n in (1, 2, 3, 4):
            p = self.pagina("F06", n)
            self.assertEqual(2, len(p["colunas"]))
            self.assertTrue(288 <= p["colunas"][0][2] <= 307)
            self.assertIn("\ue001", p["texto_bruto"])
            self.assertNotIn("\ue001", p["texto_tratado"])
        p1 = self.pagina("F06", 1)
        self.assertLess(p1["texto_tratado"].index("PORTARIA Nº 755"),
                        p1["texto_tratado"].index("documentação pendente"))
        p4 = self.pagina("F06", 4)
        self.assertTrue(any(t["coluna"] == 2 and len(t["celulas"]) >= 25 for t in p4["tabelas"]))

    def test_portaria_f02_sobreposicao_e_cronograma(self):
        p9, p10 = self.pagina("F02", 9), self.pagina("F02", 10)
        self.assertIn("Após a convocação", p9["texto_tratado"])
        self.assertTrue(any(b["descarte"] == "barra_iomat_sobreposta" for b in p9["blocos"]))
        tabela = next(t for t in p10["tabelas"] if len(t["celulas"]) == 2 and t["bbox"][1] < 50)
        primeira, segunda = [linha[0] for linha in tabela["linhas_tratadas"]]
        self.assertIn("matrícula presencial", primeira)
        self.assertIn("18/12/2026 à 08/01/2027", primeira)
        self.assertIn("Início do ano letivo 2027 01/02/2027", segunda)
        self.assertLess(tabela["celulas"][0][0][1], tabela["celulas"][1][0][1])
        self.assertTrue(any(len(t["celulas"]) >= 30 and t["bbox"][1] > 100 for t in p10["tabelas"]))

    def test_carta_ocr_seletivo_e_deduplicacao(self):
        capa = self.pagina("F07", 1)
        duplicados = [b for b in capa["blocos"] if b["descarte"] == "duplicado_nativo"]
        self.assertGreaterEqual(len(duplicados), 2)
        self.assertTrue(all(b["texto_bruto"] and not b["texto_tratado"] for b in duplicados))
        p7 = self.pagina("F07", 7)
        self.assertEqual("mista", p7["classificacao"])
        fortes = [r for r in p7["imagens"] if r["tentativas"]]
        self.assertEqual(4, len(fortes))
        for regiao, termo in zip(fortes, ("institui", "aprendiz", "forma", "democracia")):
            bruto = " ".join(b["texto_bruto"] for t in regiao["tentativas"] for b in t["blocos"])
            self.assertIn(termo, bruto.casefold())
            ids = [b for b in p7["blocos"] if b["id"].startswith(f"p7-{regiao['id']}-")]
            self.assertTrue(any(b["confirmacao"] == "a_confirmar" for b in ids))
            for b in ids:
                self.assertGreaterEqual(b["bbox"][1], regiao["bbox"][1])
                if b["confirmacao"] == "a_confirmar":
                    self.assertEqual(re.findall(r"\d+", b["texto_bruto"]), re.findall(r"\d+", b["texto_tratado"]))
        ordem = [b["regiao_id"] for b in sorted(p7["blocos"], key=lambda b: b["ordem"])
                 if b["ordem"] and b["regiao_id"]]
        self.assertEqual(["r2", "r1", "r3", "r4"], list(dict.fromkeys(ordem)))
        self.assertEqual(ordem, sorted(ordem, key=["r2", "r1", "r3", "r4"].index))
        p8 = self.pagina("F07", 8)
        ocr = " ".join(b["texto_bruto"] for b in p8["blocos"] if b["metodo"] == "tesseract").casefold()
        self.assertIn("cadeia de valor", ocr)
        self.assertIn("macroprocessos", ocr)
        self.assertEqual("parcial", p8["estado"])
        self.assertTrue(any(d["tipo"] == "leitura_ocr_incompleta" and d["bbox"]
                            for d in p8["diagnosticos"]))
        self.assertNotIn("[ilegível]", p8["texto_tratado"])
        # NC-17: linhas legíveis de baixa confiança voltam ao tratado como a_confirmar,
        # e cada lacuna fica na posição da linha sem leitura, com diagnóstico próprio.
        for termo in ("referência neciondal", "em aprendizagem", "na sociedade.", "Respeito à Diversidade"):
            self.assertIn(termo, p7["texto_tratado"])
        linhas = p7["texto_tratado"].splitlines()
        visao = linhas.index("Ser Instituição de")
        self.assertEqual(["referência neciondal", "em aprendizagem", "proficiente oté 2026."], linhas[visao+1:visao+4])
        for pagina in (p7, p8):
            blocos = {b["id"]: b for b in pagina["blocos"]}
            lacunas = [b for b in pagina["blocos"] if b["qualidade_ocr"] == "lacuna"]
            self.assertTrue(lacunas)
            diagnosticos = {d["elemento_id"]: d["bbox"] for d in pagina["diagnosticos"]
                            if d["tipo"] == "leitura_ocr_incompleta"}
            for lacuna in lacunas:
                self.assertEqual(lacuna["bbox"], diagnosticos[lacuna["id"]])
                origem = [blocos[t.split(":", 1)[1]] for t in lacuna["transformacoes"]]
                self.assertTrue(origem and all(b["qualidade_ocr"] == "ilegivel" and b["texto_bruto"]
                                               and not b["texto_tratado"] for b in origem))
                self.assertGreater(lacuna["ordem"], 0)
            for b in pagina["blocos"]:
                if b["qualidade_ocr"] in {"reconhecivel", "incerta"} and not b["descarte"]:
                    self.assertEqual("a_confirmar", b["confirmacao"])
                    self.assertIn(b["texto_tratado"], pagina["texto_tratado"])
        imagens = [r for p in self.docs["F07"]["paginas"] for r in p["imagens"]]
        self.assertLess(sum(bool(r["tentativas"]) for r in imagens), len(imagens) / 4)

    def test_carta_tabelas_confirmadas_espacialmente_e_ambiguas(self):
        p11, p26 = self.pagina("F07", 11), self.pagina("F07", 26)
        tabela = p11["tabelas"][0]
        self.assertEqual("coerente_espacialmente", tabela["conferencia"])
        self.assertIn("CICLOS", tabela["linhas_tratadas"][1][0])
        self.assertEqual("revisao_necessaria", p26["tabelas"][0]["conferencia"])
        self.assertEqual("parcial", p26["estado"])
        residuos = [b for b in p26["blocos"] if b["tabela_id"] and "Fora da grade" in b["texto_tratado"]]
        self.assertTrue(residuos)
        regiao = [w for w in p26["palavras_nativas"] if w["bbox"][0] >= 495 and 180 <= w["bbox"][1] <= 195]
        numeros = [w["texto"] for w in regiao if re.fullmatch(r"[0-9]{8}", w["texto"])]
        self.assertTrue(numeros)
        for numero in numeros:
            self.assertIn(numero, p26["texto_bruto"])
            self.assertTrue(any(numero in b["texto_bruto"] and b["confirmacao"] == "a_confirmar" for b in residuos))
            self.assertTrue(any(numero in b["texto_tratado"] for b in residuos))
        self.assertIn("tabela_inconsistente", {d["tipo"] for d in p26["diagnosticos"]})

    def test_catalogo_preserva_aviso_excluido(self):
        paginas_institucionais = "\n".join(self.pagina("F10", n)["texto_tratado"] for n in (1, 2))
        self.assertIn("catálogo", paginas_institucionais.casefold())
        self.assertIn("escolas", paginas_institucionais.casefold())
        for n in (3, 4):
            p = self.pagina("F10", n)
            descartados = [b for b in p["blocos"] if b["descarte"] == "aviso_cookies_sobreposto"]
            self.assertTrue(descartados and all(b["texto_bruto"] and not b["texto_tratado"] for b in descartados))
            self.assertIn("cookies", p["texto_bruto"].casefold())
            self.assertEqual("", p["texto_tratado"])
            self.assertIn("pagina_esvaziada_apos_limpeza", p["alertas"])


if __name__ == "__main__":
    unittest.main()
