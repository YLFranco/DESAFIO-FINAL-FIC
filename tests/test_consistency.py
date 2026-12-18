"""Regressoes de fontes privadas e agregados contraditorios no contrato."""

from copy import deepcopy
from importlib.resources import files
import json
import unittest

from pydantic import ValidationError

from app.contracts.v1 import IndicadoresV1, MinutaIndividualV1, RespostaPublicaV1


def example(name):
    return json.loads(files("app.examples").joinpath("v1", name + ".json").read_text(encoding="utf-8"))


class ConsistencyTests(unittest.TestCase):
    def approved_draft(self):
        draft = example("minuta_individual")
        draft["situacao"] = "aprovada"
        draft["revisao"] = example("revisao_individual")
        return draft

    def test_fontes_nao_autorizadas_nao_chegam_a_resposta_publica(self):
        for state in ["RESTRITO", "EXCLUIDO", "PENDENTE_VALIDACAO", "HISTORICO"]:
            with self.subTest(estado=state):
                draft = self.approved_draft()
                draft["fontes"][0]["estado"] = state
                # A minuta pode conservar evidencia interna para a revisao.
                internal = MinutaIndividualV1.model_validate(draft)
                with self.assertRaises(ValidationError):
                    RespostaPublicaV1.de_minuta(internal)
                public = example("resposta_publica")
                public["fontes"][0]["estado"] = state
                with self.assertRaises(ValidationError):
                    RespostaPublicaV1.model_validate(public)

    def test_projecao_rejeita_fonte_de_outro_ciclo(self):
        draft = self.approved_draft()
        draft["fontes"][0]["ano_letivo"] = 2026
        with self.assertRaises(ValueError):
            RespostaPublicaV1.de_minuta(MinutaIndividualV1.model_validate(draft))

    def test_taxa_de_aprovacao_corresponde_a_ultima_decisao(self):
        data = example("indicadores")
        data["taxa_aprovacao_individual"] = {"numerador": 1, "denominador": 2, "valor": 0.5}
        with self.assertRaises(ValidationError):
            IndicadoresV1.model_validate(data)

    def test_amostra_nao_inventa_observacoes_ou_omite_exclusoes(self):
        for patch in [
            {"quantidade_validos": 999},
            {"quantidade_excluidos": 0},
            {"quantidade_validos": 3, "quantidade_excluidos": 1},
        ]:
            data = example("indicadores")
            data["tempo_total"].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValidationError):
                IndicadoresV1.model_validate(data)

    def test_agregacoes_nao_repetem_chaves(self):
        for name in ["volume_por_dia", "servico_por_situacao", "decisoes_individuais", "tempos_por_servico"]:
            data = example("indicadores")
            row = deepcopy(data[name][0])
            if "quantidade" in row:
                row["quantidade"] = 0
            data[name].append(row)
            with self.subTest(tabela=name), self.assertRaises(ValidationError):
                IndicadoresV1.model_validate(data)

    def test_taxa_sed10_nao_usa_denominador_de_outro_recorte(self):
        data = example("indicadores")
        data["taxa_pendencia_documental_sed10"] = {"numerador": 1, "denominador": 4, "valor": 0.25}
        with self.assertRaises(ValidationError):
            IndicadoresV1.model_validate(data)

    def test_entregas_e_tempos_por_servico_correspondem_ao_recorte(self):
        for name in ["entregas", "sem_servico", "amostra_servico"]:
            data = example("indicadores")
            if name == "entregas":
                data["protocolos_entregues"] = 1
            elif name == "sem_servico":
                data["tempos_por_servico"].pop()
            else:
                data["tempos_por_servico"][0]["total"]["quantidade_validos"] = 0
                data["tempos_por_servico"][0]["total"]["valor"] = None
                data["tempos_por_servico"][0]["total"]["quantidade_excluidos"] = 2
            with self.subTest(caso=name), self.assertRaises(ValidationError):
                IndicadoresV1.model_validate(data)
