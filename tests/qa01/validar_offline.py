"""Confere os originais e recalcula o gabarito da QA01 com a biblioteca padrão."""
import csv
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from statistics import median
import unittest
import wave
import xml.etree.ElementTree as ET
from zipfile import ZipFile

RAIZ = Path(__file__).resolve().parent
ORIGINAIS = RAIZ / "originais"

def ler_csv(arquivo, delimitador=";"):
    with (RAIZ / arquivo).open(encoding="utf-8-sig", newline="") as fluxo:
        return list(csv.DictReader(fluxo, delimiter=delimitador))

def ler_json(arquivo):
    return json.loads((RAIZ / arquivo).read_text(encoding="utf-8"))

def minutos(inicio, fim):
    return (fim - inicio).total_seconds() / 60

def reconstruir_pedido(envio, eventos):
    pedido = {
        "protocolo": envio["protocolo_referencia"],
        "servico": envio["servico"],
        "aberto_em": datetime.fromisoformat(envio["aberto_em"]),
        "situacao": "Aberta",
        "pendencias": set(),
        "decisao": "sem decisão",
        "entregue_em": None,
        "ativo_min": 0,
    }
    inicio_ativo = None
    for evento in eventos:
        valor = evento["referencia_ou_resultado"]
        instante = datetime.fromisoformat(evento["instante"])
        match evento["tipo"]:
            case "pendência aberta":
                pedido["pendencias"].add(valor)
                pedido["situacao"] = "Aguarda complemento documental"
            case "pendência resolvida":
                pedido["pendencias"].remove(valor)
            case "minuta enviada à revisão":
                pedido["situacao"] = "Em revisão"
            case "decisão individual":
                pedido["decisao"] = valor
                if valor in {"reprovada", "solicitar correção"}:
                    pedido["situacao"] = "Em correção"
            case "resposta entregue":
                if pedido["decisao"] != "aprovada":
                    raise ValueError(f"Entrega de referência sem aprovação em {evento['evento']}")
                pedido["situacao"] = "Respondida"
                if pedido["entregue_em"] is None:
                    pedido["entregue_em"] = instante
            case "processamento iniciado":
                if inicio_ativo is not None:
                    raise ValueError(f"Intervalos ativos sobrepostos em {evento['evento']}")
                inicio_ativo = instante
            case "processamento encerrado":
                if inicio_ativo is None or inicio_ativo > instante:
                    raise ValueError(f"Intervalo ativo inválido em {evento['evento']}")
                pedido["ativo_min"] += minutos(inicio_ativo, instante)
                inicio_ativo = None
    return pedido

def montar_recorte(inicio, fim, corte):
    primeiros_envios = {}
    recebimentos = Counter()
    for envio in sorted(ler_csv("dados/envios_gabarito.csv"), key=lambda linha: linha["aberto_em"]):
        if datetime.fromisoformat(envio["aberto_em"]) >= corte:
            continue
        chave = (envio["ator"], envio["chave_reenvio"])
        primeiro = primeiros_envios.setdefault(chave, envio)
        campos = ("protocolo_referencia", "servico", "entrada")
        if any(primeiro[campo] != envio[campo] for campo in campos):
            raise ValueError(f"Reenvio de referência divergente em {envio['envio']}")
        recebimentos[chave] += 1

    eventos_por_protocolo = defaultdict(list)
    eventos = sorted(ler_csv("dados/eventos_gabarito.csv"), key=lambda linha: (linha["instante"], linha["evento"]))
    for evento in eventos:
        if datetime.fromisoformat(evento["instante"]) < corte:
            eventos_por_protocolo[evento["protocolo_referencia"]].append(evento)

    pedidos = []
    total_recebimentos = 0
    for chave, envio in primeiros_envios.items():
        if inicio <= datetime.fromisoformat(envio["aberto_em"]) < fim:
            pedidos.append(reconstruir_pedido(envio, eventos_por_protocolo[envio["protocolo_referencia"]]))
            total_recebimentos += recebimentos[chave]
    return pedidos, total_recebimentos

def taxa(numerador, denominador):
    return {
        "numerador": numerador,
        "denominador": denominador,
        "valor": numerador / denominador if denominador else None,
    }

def indicadores_de_pendencias_e_decisoes(pedidos):
    sed10 = [pedido for pedido in pedidos if pedido["servico"] == "SED10"]
    decisoes = Counter({"aprovada": 0, "reprovada": 0, "solicitar correção": 0, "sem decisão": 0})
    decisoes.update(pedido["decisao"] for pedido in pedidos)
    return {
        "pendencias_abertas_por_motivo": dict(Counter(
            motivo for pedido in pedidos for motivo in pedido["pendencias"]
        )),
        "taxa_pendencia_documental_SED10": taxa(
            sum("documental" in pedido["pendencias"] for pedido in sed10), len(sed10)
        ),
        "decisoes_individuais": dict(decisoes),
        "taxa_aprovacao_individual": taxa(
            decisoes["aprovada"], decisoes["aprovada"] + decisoes["reprovada"]
        ),
    }

def tempos_individuais(pedidos):
    return {
        pedido["protocolo"]: {
            "ate_entrega": minutos(pedido["aberto_em"], pedido["entregue_em"]),
            "ativo": pedido["ativo_min"],
        }
        for pedido in pedidos
        if pedido["entregue_em"] is not None and pedido["entregue_em"] >= pedido["aberto_em"]
    }

def resumir_tempos(pedidos):
    amostra = list(tempos_individuais(pedidos).values())
    return {
        "entrega_mediana_min": median(tempo["ate_entrega"] for tempo in amostra) if amostra else None,
        "ativo_mediana_min": median(tempo["ativo"] for tempo in amostra) if amostra else None,
        "protocolos_com_tempos_validos": len(amostra),
        "protocolos_sem_entrega": sum(pedido["entregue_em"] is None for pedido in pedidos),
    }

def resumir_recorte(pedidos, total_recebimentos, inicio, fim):
    dias = [str(inicio.date() + timedelta(days=i)) for i in range((fim.date() - inicio.date()).days)]
    volume_diario = Counter(dict.fromkeys(dias, 0))
    volume_diario.update(str(pedido["aberto_em"].date()) for pedido in pedidos)
    por_servico = defaultdict(list)
    for pedido in pedidos:
        por_servico[pedido["servico"]].append(pedido)
    return {
        "protocolos_distintos": len(pedidos),
        "recebimentos_incluindo_reenvio": total_recebimentos,
        "reenvios_idempotentes": total_recebimentos - len(pedidos),
        "volume_por_dia": dict(volume_diario),
        "servico_por_situacao": {
            servico: dict(Counter(pedido["situacao"] for pedido in grupo))
            for servico, grupo in por_servico.items()
        },
        **indicadores_de_pendencias_e_decisoes(pedidos),
        "protocolos_entregues": sum(pedido["entregue_em"] is not None for pedido in pedidos),
        "tempos_globais": resumir_tempos(pedidos),
        "tempos_por_servico": {servico: resumir_tempos(grupo) for servico, grupo in por_servico.items()},
    }

class ValidacaoQA01(unittest.TestCase):
    def test_catalogo_e_expectativas(self):
        catalogo = ler_csv("dados/catalogo_originais.csv")
        extracoes = ler_json("gabaritos/extracoes.json")["itens"]
        originais = {linha["arquivo"] for linha in catalogo}
        self.assertEqual(len(originais), len(catalogo))
        self.assertEqual(originais, {arquivo.relative_to(RAIZ).as_posix() for arquivo in ORIGINAIS.iterdir()})
        self.assertEqual(
            {linha["formato"] for linha in catalogo[:8]},
            {"texto digitado", "áudio WAV", "PDF textual", "PDF digitalizado", "DOCX", "JSON", "XLSX", "CSV"}
        )
        self.assertEqual(
            [(linha["entrada"], linha["gabarito"]) for linha in catalogo],
            [(linha["entrada"], linha["gabarito"]) for linha in extracoes],
        )
        self.assertEqual(len({linha["gabarito"] for linha in extracoes}), len(extracoes))

    def test_texto_audio_json_e_csv(self):
        texto = (ORIGINAIS / "QA-ENT-01_texto_digitado.txt").read_text(encoding="utf-8")
        self.assertIn("2027", texto)
        self.assertIn("EST-TESTE-001", texto)
        for entrada, duracao in (("QA-ENT-02", 7.525), ("QA-ENT-12", 8.7765)):
            with self.subTest(audio=entrada):
                with wave.open(str(ORIGINAIS / f"{entrada}_audio_sintetico.wav"), "rb") as audio:
                    self.assertEqual((audio.getnchannels(), audio.getsampwidth(), audio.getframerate()), (1, 2, 16000))
                    self.assertAlmostEqual(audio.getnframes() / audio.getframerate(), duracao, places=3)
                    self.assertTrue(any(audio.readframes(audio.getnframes())))
        registro = ler_json("originais/QA-ENT-06_entrada_estruturada.json")["registro"]
        self.assertEqual(registro["ciclo_letivo"], 2027)
        self.assertNotIn("endereco_simulado", registro)
        linhas_csv = ler_csv("originais/QA-ENT-08_registros.csv", ",")
        self.assertEqual([linha["referencia"] for linha in linhas_csv], ["QA-REG-004", "QA-REG-004", "QA-REG-005"])
        self.assertEqual(linhas_csv[0], linhas_csv[1])

    def test_containers_pdf_docx_e_xlsx(self):
        for caminho in sorted(ORIGINAIS.glob("*.pdf")):
            with self.subTest(pdf=caminho.name):
                original = caminho.read_bytes()
                self.assertTrue(original.startswith(b"%PDF-"))
                if "corrompido" in caminho.name:
                    self.assertNotIn(b"%%EOF", original)
                else:
                    self.assertTrue(original.rstrip().endswith(b"%%EOF"))
                    self.assertEqual(b"/Subtype /Image" in original, "digitalizado" in caminho.name)

        ns_doc = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        with ZipFile(ORIGINAIS / "QA-ENT-05_documento.docx") as docx:
            self.assertIsNone(docx.testzip())
            documento = ET.fromstring(docx.read("word/document.xml"))
        self.assertEqual(len(documento.findall(".//w:tbl/w:tr", ns_doc)), 4)
        self.assertIn("EST-TESTE-001", [no.text for no in documento.findall(".//w:t", ns_doc)])

        ns_xlsx = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        with ZipFile(ORIGINAIS / "QA-ENT-07_planilha.xlsx") as xlsx:
            self.assertIsNone(xlsx.testzip())
            livro = ET.fromstring(xlsx.read("xl/workbook.xml"))
            planilha = ET.fromstring(xlsx.read("xl/worksheets/sheet1.xml"))
        self.assertEqual(livro.find("s:sheets/s:sheet", ns_xlsx).get("name"), "Entradas")
        self.assertEqual(len(planilha.findall("s:sheetData/s:row", ns_xlsx)), 3)
        valores = [no.text for no in planilha.findall(".//s:t", ns_xlsx)]
        self.assertTrue({"QA-REG-002", "QA-REG-003"}.issubset(valores))

    def test_perfis_e_fontes_simulados(self):
        perfis = {perfil["id"]: perfil for perfil in ler_json("dados/perfis.json")["perfis"]}
        self.assertEqual(set(perfis), {"QA-ATOR-A", "QA-ATOR-B", "QA-ATOR-R", "QA-ATOR-G"})
        protocolos_a = set(perfis["QA-ATOR-A"]["protocolos_no_gabarito"])
        protocolos_b = set(perfis["QA-ATOR-B"]["protocolos_no_gabarito"])
        self.assertFalse(protocolos_a & protocolos_b)
        for envio in ler_csv("dados/envios_gabarito.csv"):
            self.assertIn(envio["protocolo_referencia"], perfis[envio["ator"]]["protocolos_no_gabarito"])

        fontes = {fonte["id"]: fonte for fonte in ler_json("dados/fontes_simuladas.json")["fontes"]}
        self.assertEqual({fontes["QA-FONTE-01"]["ciclo"], fontes["QA-FONTE-02"]["ciclo"]}, {2027})
        self.assertIn("ALFA", fontes["QA-FONTE-01"]["trecho"])
        self.assertIn("BETA", fontes["QA-FONTE-02"]["trecho"])
        self.assertEqual(fontes["QA-FONTE-03"]["ciclo"], 2026)
        self.assertEqual(fontes["QA-FONTE-04"]["situacao_de_teste"], "excluída")

    def test_gabarito_e_filtros(self):
        gabarito = ler_json("gabaritos/indicadores.json")
        inicio = datetime.fromisoformat(gabarito["periodo_abertura"]["inicio_inclusivo"])
        fim = datetime.fromisoformat(gabarito["periodo_abertura"]["fim_exclusivo"])
        corte = datetime.fromisoformat(gabarito["corte_exclusivo"])
        pedidos, recebimentos = montar_recorte(inicio, fim, corte)
        self.assertEqual(len({pedido["protocolo"] for pedido in pedidos}), len(pedidos))
        self.assertEqual(resumir_recorte(pedidos, recebimentos, inicio, fim), gabarito["esperado"])
        self.assertEqual(tempos_individuais(pedidos), gabarito["tempos_individuais_entregues_min"])
        for teste in gabarito["recortes_de_conferencia"]:
            with self.subTest(filtro=teste["id"]):
                filtrados = [
                    pedido for pedido in pedidos
                    if pedido["servico"] == teste["servico"] and (
                        teste["situacao"] is None or pedido["situacao"] == teste["situacao"]
                    )
                ]
                taxas = indicadores_de_pendencias_e_decisoes(filtrados)
                self.assertEqual(len(filtrados), teste["protocolos_distintos"])
                pendencias = taxas["taxa_pendencia_documental_SED10"]
                aprovacoes = taxas["taxa_aprovacao_individual"]
                self.assertEqual(pendencias["denominador"], teste["denominador_pendencia_sed10"])
                self.assertEqual(pendencias["valor"], teste["taxa_de_pendencia_sed10"])
                self.assertEqual(aprovacoes["denominador"], teste["denominador_aprovacao"])
                self.assertEqual(aprovacoes["valor"], teste["taxa_de_aprovacao"])

    def test_matriz_e_vinculos(self):
        casos = ler_csv("matriz_aceite.csv")
        ids = {caso["caso"] for caso in casos}
        self.assertEqual(len(ids), len(casos))
        self.assertTrue({f"QA-C{i:02d}" for i in range(1, 21)}.issubset(ids))
        self.assertEqual({rf for caso in casos for rf in caso["rf"].split("/")}, {f"RF{i:02d}" for i in range(1, 13)})
        roteiro = (RAIZ / "casos_de_aceite.md").read_text(encoding="utf-8")
        extracoes = {linha["gabarito"] for linha in ler_json("gabaritos/extracoes.json")["itens"]}
        for caso in casos:
            with self.subTest(caso=caso["caso"]):
                self.assertTrue(caso["entradas"])
                self.assertTrue(caso["saida_esperada"])
                self.assertTrue(caso["versao_gabarito"])
                referencia = caso["referencia_gabarito"]
                self.assertTrue(referencia)
                self.assertTrue(set(re.findall(r"QA-EXP-\d+", referencia)).issubset(extracoes))
                if "#" in referencia:
                    ancora = referencia.split("#", 1)[1].upper()
                    self.assertRegex(roteiro, fr"(?m)^## {re.escape(ancora)}\b")
                if caso["resultado_teste"] in {"Aprovado", "Reprovado"}:
                    for coluna in ("versao_aplicacao", "resultado_observado", "evidencia", "data_execucao"):
                        self.assertTrue(caso[coluna], f"{coluna} obrigatória para resultado executado")

if __name__ == "__main__":
    unittest.main(verbosity=2)
