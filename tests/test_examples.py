"""Conferência dos exemplos de contrato com as expectativas semânticas da QA01."""

from copy import deepcopy
from importlib.resources import files
import json
import unittest

from app.contracts.v1 import CONTRACTS, CONTRACT_VERSION
from app.contracts.v1.models import RespostaPublicaV1


def example(name):
    resource = files("app.examples").joinpath("v1", name + ".json")
    return json.loads(resource.read_text(encoding="utf-8"))


class ExamplesQA01Tests(unittest.TestCase):
    def test_cada_contrato_tem_um_exemplo_empacotado(self):
        resource = files("app.examples").joinpath("v1")
        names = {item.name.removesuffix(".json") for item in resource.iterdir() if item.name.endswith(".json")}
        self.assertEqual(names, set(CONTRACTS))
        self.assertEqual(len(names), 13)

    def test_todos_exemplos_passam_pelos_modelos_versionados(self):
        for name, model in CONTRACTS.items():
            with self.subTest(contrato=name):
                payload = example(name)
                validated = model.model_validate(payload)
                self.assertEqual(validated.versao_contrato, CONTRACT_VERSION)

    def test_exemplos_sobrevivem_a_serializacao_json(self):
        for name, model in CONTRACTS.items():
            with self.subTest(contrato=name):
                first = model.model_validate(example(name))
                restored = model.model_validate_json(first.model_dump_json())
                self.assertEqual(restored, first)

    def test_solicitacao_mapeia_estudante_e_responsavel_qa(self):
        create = example("solicitacao_criar")
        request = example("solicitacao")
        self.assertEqual(create["titular_id"], "EST-TESTE-001")
        self.assertEqual(create["solicitante_id"], "QA-ATOR-A")
        self.assertEqual(create["vinculo"], "responsavel_legal")
        self.assertEqual(create["chave_idempotencia"], "QA-REC-A")
        self.assertEqual(request["protocolo"], "LAB-EDU-0001")
        self.assertEqual(request["categoria"], "SED10")
        self.assertEqual(request["ano_letivo"], 2027)
        for key in create:
            self.assertEqual(request[key], create[key])

    def test_extracao_qa_exp_09_preserva_endereco_ilegivel_e_origem(self):
        payload = example("extracao")
        validated = CONTRACTS["extracao"].model_validate(payload)
        fields = {field.nome: field for field in validated.campos}
        address = fields["endereco_simulado"]
        self.assertEqual(payload["id"], "QA-EXP-09")
        self.assertEqual(address.estado, "ilegivel")
        self.assertIsNone(address.valor)
        self.assertEqual(address.origem.anexo_id, example("anexo")["id"])
        self.assertEqual(address.origem.pagina, 1)
        self.assertEqual(fields["ano_letivo"].valor, 2027)
        self.assertEqual(validated.estado, "parcial")
        self.assertEqual(validated.erro.codigo, "EXTRACAO_INCOMPLETA")
        self.assertIsNone(json.loads(validated.model_dump_json())["campos"][0]["valor"])

    def test_fonte_qa_ficticia_nao_inventa_url_oficial(self):
        source = example("fonte")
        rag = example("resposta_rag")
        self.assertEqual(source["id"], "QA-FONTE-01")
        self.assertIsNone(source["url"])
        self.assertIn("FICTÍCIO", source["titulo"])
        self.assertEqual(source["ano_letivo"], 2027)
        self.assertEqual(rag["fontes"], [source])
        self.assertIn("QA-COR é ALFA", rag["texto"])
        self.assertEqual(rag["resultado"], "fundamentada")

    def test_resposta_publica_corresponde_a_minuta_aprovada_da_mesma_versao(self):
        draft = deepcopy(example("minuta_individual"))
        draft["situacao"] = "aprovada"
        draft["revisao"] = example("revisao_individual")
        approved = CONTRACTS["minuta_individual"].model_validate(draft)
        public = RespostaPublicaV1.de_minuta(approved)
        expected = CONTRACTS["resposta_publica"].model_validate(example("resposta_publica"))
        self.assertEqual(public, expected)
        self.assertEqual(public.protocolo, "LAB-EDU-0001")

    def test_minuta_pendente_do_exemplo_nao_pode_ser_projetada(self):
        draft = CONTRACTS["minuta_individual"].model_validate(example("minuta_individual"))
        with self.assertRaises(ValueError):
            RespostaPublicaV1.de_minuta(draft)

    def test_qa_ind_01_preserva_protocolos_reenvio_e_entregas(self):
        payload = example("indicadores")
        self.assertEqual(payload["versao_dados"], "QA-IND-01/0.1")
        self.assertEqual(payload["protocolos_distintos"], 4)
        self.assertEqual(payload["recebimentos_incluindo_reenvio"], 5)
        self.assertEqual(payload["reenvios_idempotentes"], 1)
        self.assertEqual(payload["protocolos_entregues"], 2)
        self.assertEqual(payload["volume_por_dia"], [
            {"dia": "2026-12-11", "quantidade": 4},
            {"dia": "2026-12-12", "quantidade": 0},
        ])

    def test_qa_ind_01_preserva_taxas_e_denominadores(self):
        payload = example("indicadores")
        self.assertEqual(payload["taxa_pendencia_documental_sed10"], {
            "numerador": 1, "denominador": 2, "valor": 0.5,
        })
        rate = payload["taxa_aprovacao_individual"]
        self.assertEqual((rate["numerador"], rate["denominador"]), (2, 3))
        self.assertAlmostEqual(rate["valor"], 2 / 3)

    def test_qa_ind_01_expressa_tempos_em_minutos(self):
        payload = example("indicadores")
        total, active = payload["tempo_total"], payload["tempo_ativo"]
        self.assertEqual(total["unidade"], "minutos")
        self.assertEqual(active["unidade"], "minutos")
        self.assertEqual(total["valor"], 180)
        self.assertEqual(active["valor"], 22.5)
        self.assertEqual((total["quantidade_validos"], total["quantidade_excluidos"]), (2, 2))
        self.assertEqual((active["quantidade_validos"], active["quantidade_excluidos"]), (2, 2))
        self.assertEqual(total["valor"] / 60, 3)
        self.assertEqual(active["valor"] / 60, 0.375)

    def test_qa_ind_01_mantem_mediana_sed04_sem_entrega_como_null(self):
        payload = example("indicadores")
        rows = {row["categoria"]: row for row in payload["tempos_por_servico"]}
        self.assertEqual(set(rows), {"SED10", "SED04", "SED07"})
        for name in ("total", "ativo"):
            self.assertIsNone(rows["SED04"][name]["valor"])
            self.assertEqual(rows["SED04"][name]["quantidade_validos"], 0)
            self.assertEqual(rows["SED04"][name]["quantidade_excluidos"], 1)
        self.assertEqual(rows["SED10"]["total"]["valor"], 240)
        self.assertEqual(rows["SED07"]["total"]["valor"], 120)

    def test_qa_ind_01_preserva_estados_e_sem_decisao(self):
        payload = example("indicadores")
        by_service = {(row["categoria"], row["situacao"]): row["quantidade"] for row in payload["servico_por_situacao"]}
        self.assertEqual(by_service, {
            ("SED10", "respondida"): 1,
            ("SED10", "aguardando_complementacao"): 1,
            ("SED04", "em_correcao"): 1,
            ("SED07", "respondida"): 1,
        })
        decisions = {row["decisao"]: row["quantidade"] for row in payload["decisoes_individuais"]}
        self.assertEqual(decisions, {"aprovada": 2, "reprovada": 1, "solicitar_correcao": 0, None: 1})

    def test_recorte_qa_usa_fuso_e_limites_exclusivos_de_referencia(self):
        cut = example("indicadores")["recorte"]
        self.assertEqual(cut["fuso"], "America/Cuiaba")
        self.assertEqual(cut["inicio"], "2026-12-11T00:00:00-04:00")
        self.assertEqual(cut["fim"], "2026-12-13T00:00:00-04:00")
        self.assertEqual(cut["corte"], cut["fim"])
        self.assertIsNone(cut["categoria"])
        self.assertIsNone(cut["situacao"])

    def test_recorte_vazio_qa_representa_taxa_incalculavel_com_null(self):
        payload = deepcopy(example("indicadores"))
        payload["recorte"]["categoria"] = "SED04"
        payload["recorte"]["situacao"] = "respondida"
        for key in ("protocolos_distintos", "recebimentos_incluindo_reenvio", "reenvios_idempotentes", "protocolos_entregues"):
            payload[key] = 0
        for key in ("taxa_pendencia_documental_sed10", "taxa_aprovacao_individual"):
            payload[key] = {"numerador": 0, "denominador": 0, "valor": None}
        for key in ("tempo_total", "tempo_ativo"):
            payload[key] = {"valor": None, "quantidade_validos": 0, "quantidade_excluidos": 0, "unidade": "minutos"}
        for key in ("volume_por_dia", "servico_por_situacao", "pendencias_por_motivo", "decisoes_individuais", "tempos_por_servico"):
            payload[key] = []
        validated = CONTRACTS["indicadores"].model_validate(payload)
        self.assertIsNone(validated.taxa_aprovacao_individual.valor)
        self.assertIsNone(validated.taxa_pendencia_documental_sed10.valor)

    def test_relatorio_preserva_snapshot_dos_indicadores_e_revisao_independente(self):
        report = deepcopy(example("relatorio_gerencial"))
        draft_before = example("minuta_individual")
        self.assertEqual(report["indicadores"], example("indicadores"))
        self.assertIsNone(report["revisao"])
        report["situacao"] = "aprovada"
        report["revisao"] = example("revisao_gerencial")
        validated = CONTRACTS["relatorio_gerencial"].model_validate(report)
        self.assertEqual(validated.revisao.revisor_id, "QA-ATOR-G")
        self.assertEqual(validated.revisao.artefato, "relatorio_gerencial")
        self.assertNotIn("protocolo", report["revisao"])
        self.assertEqual(example("minuta_individual"), draft_before)
        self.assertEqual(example("revisao_individual")["revisor_id"], "QA-ATOR-R")

    def test_erro_qa_ent_10_tem_codigo_correlacao_e_local(self):
        payload = example("erro")
        self.assertEqual(payload["codigo"], "ARQUIVO_INVALIDO")
        self.assertEqual(payload["detalhes"][0]["local"], ["arquivo"])
        self.assertIn("QA-ENT-10", payload["detalhes"][0]["mensagem"])
        self.assertTrue(payload["correlacao_id"])


if __name__ == "__main__":
    unittest.main()
