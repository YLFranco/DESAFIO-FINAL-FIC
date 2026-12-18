"""Invariantes dos contratos; não são testes de jornadas ainda não implementadas."""

from copy import deepcopy
import unittest

from pydantic import ValidationError

from app.contracts.v1.models import (
    AnexoV1, CampoExtraidoV1, ExtracaoV1, FonteV1, IndicadoresV1,
    MedianaV1, MinutaIndividualV1, OrigemExtracaoV1, RecorteV1,
    RelatorioGerencialV1, RespostaPublicaV1, RespostaRAGV1,
    RevisaoGerencialV1, RevisaoIndividualV1, SolicitacaoCriarV1,
    SolicitacaoV1, TaxaV1,
)


class ContratosV1Tests(unittest.TestCase):
    def setUp(self):
        self.solicitacao = {
            "titular_id": "EST-TESTE-001", "solicitante_id": "QA-ATOR-A",
            "vinculo": "responsavel_legal", "mensagem": "Pedido fictício de conferência.",
            "categoria": "SED10", "ano_letivo": 2027, "chave_idempotencia": "QA-REC-A",
        }
        self.fonte = {
            "id": "QA-FONTE-01", "titulo": "Fonte sintética, sem validade institucional",
            "versao": "qa01-0.1", "localizador": "trecho 1", "url": None,
            "data_acesso": "2026-12-11", "ano_letivo": 2027, "estado": "APROVADO",
        }
        self.origem = {
            "anexo_id": "QA-ENT-09", "formato": "pdf_digitalizado",
            "localizador": "Página 1, campo ENDERECO", "pagina": 1,
        }
        self.revisao = {
            "artefato_id": "QA-MIN-A-1", "protocolo": "LAB-EDU-0001", "versao": 1,
            "decisao": "aprovada", "revisor_id": "QA-ATOR-R",
            "instante": "2026-12-11T11:50:00-04:00", "justificativa": "Conferência fictícia.",
        }
        self.minuta = {
            "id": "QA-MIN-A-1", "protocolo": "LAB-EDU-0001", "versao": 1,
            "situacao": "aguardando_revisao", "categoria": "SED10", "ano_letivo": 2027,
            "texto": "Resposta fictícia sobre o marcador de teste.", "fontes": [self.fonte],
            "verificacoes": [], "pendencias": [], "criada_em": "2026-12-11T09:25:00-04:00",
            "revisao": None,
        }
        self.recorte = {
            "inicio": "2026-12-11T00:00:00-04:00", "fim": "2026-12-13T00:00:00-04:00",
            "corte": "2026-12-13T00:00:00-04:00", "categoria": None, "situacao": None,
        }
        self.indicadores = {
            "versao_dados": "QA-IND-VAZIO", "gerados_em": "2026-12-13T01:00:00-04:00",
            "recorte": self.recorte, "protocolos_distintos": 0,
            "recebimentos_incluindo_reenvio": 0, "reenvios_idempotentes": 0, "protocolos_entregues": 0,
            "taxa_pendencia_documental_sed10": {"numerador": 0, "denominador": 0, "valor": None},
            "taxa_aprovacao_individual": {"numerador": 0, "denominador": 0, "valor": None},
            "tempo_total": {"valor": None, "quantidade_validos": 0, "quantidade_excluidos": 0},
            "tempo_ativo": {"valor": None, "quantidade_validos": 0, "quantidade_excluidos": 0},
            "volume_por_dia": [], "servico_por_situacao": [], "pendencias_por_motivo": [],
            "decisoes_individuais": [], "tempos_por_servico": [],
        }

    def test_criacao_nao_aceita_protocolo_situacao_ou_revisao_do_cliente(self):
        for campo, valor in [("protocolo", "LAB-EDU-0001"), ("situacao", "aprovada"), ("revisao", {})]:
            with self.subTest(campo=campo), self.assertRaises(ValidationError):
                SolicitacaoCriarV1.model_validate({**self.solicitacao, campo: valor})

    def test_ano_e_obrigatorio_nas_categorias_dependentes_de_ciclo(self):
        for categoria in ["SED01", "SED02", "SED03", "SED10"]:
            with self.subTest(categoria=categoria), self.assertRaises(ValidationError):
                SolicitacaoCriarV1.model_validate({**self.solicitacao, "categoria": categoria, "ano_letivo": None})
        self.assertIsNone(SolicitacaoCriarV1.model_validate({**self.solicitacao, "categoria": "SED04", "ano_letivo": None}).ano_letivo)

    def test_strings_vazias_numeros_coagidos_e_versao_incompativel_sao_rejeitados(self):
        for alteracao in [{"mensagem": "  "}, {"mensagem": 7}, {"ano_letivo": "2027"}, {"ano_letivo": True}, {"versao_contrato": "2.0.0"}]:
            with self.subTest(alteracao=alteracao), self.assertRaises(ValidationError):
                SolicitacaoCriarV1.model_validate({**self.solicitacao, **alteracao})

    def test_protocolo_e_versao_da_solicitacao_sao_controlados(self):
        dados = {**self.solicitacao, "protocolo": "LAB-EDU-0001", "situacao": "recebida", "versao": 1,
                 "criada_em": "2026-12-11T08:00:00-04:00", "atualizada_em": "2026-12-11T08:00:00-04:00"}
        for alteracao in [{"protocolo": "QA-PROT-A"}, {"versao": 0}, {"versao": True}, {"versao": "1"}, {"atualizada_em": "2026-12-10T08:00:00-04:00"}]:
            with self.subTest(alteracao=alteracao), self.assertRaises(ValidationError):
                SolicitacaoV1.model_validate({**dados, **alteracao})

    def test_datas_sem_fuso_e_timestamps_numericos_sao_rejeitados(self):
        for instante in ["2026-12-11T11:50:00", 1797033000]:
            with self.subTest(instante=instante), self.assertRaises(ValidationError):
                RevisaoIndividualV1.model_validate({**self.revisao, "instante": instante})

    def test_metadados_de_anexo_particular_nao_se_tornam_acervo(self):
        anexo = {"id": "QA-ENT-09", "protocolo": "LAB-EDU-0001", "formato": "pdf_digitalizado",
                 "nome_original": "ficticio.pdf", "tipo_mime": "application/pdf", "tamanho_bytes": 128,
                 "sha256": "a" * 64, "recebido_em": "2026-12-11T08:00:00-04:00"}
        for alteracao in [{"origem": "acervo_institucional"}, {"tamanho_bytes": -1}, {"sha256": "inexistente"}]:
            with self.subTest(alteracao=alteracao), self.assertRaises(ValidationError):
                AnexoV1.model_validate({**anexo, **alteracao})
        self.assertEqual(AnexoV1.model_validate(anexo).origem, "anexo_particular")

    def test_origens_cobrem_os_oito_formatos(self):
        localizadores = {
            "texto": {"linha": 2}, "audio": {"inicio_segundos": 0.0, "fim_segundos": 7.525},
            "pdf_textual": {"pagina": 1}, "pdf_digitalizado": {"pagina": 1}, "docx": {},
            "json": {"caminho_json": "$.registro"}, "xlsx": {"planilha": "Entradas", "celula": "A2:E3"},
            "csv": {"linha": 2},
        }
        for formato, campos in localizadores.items():
            with self.subTest(formato=formato):
                origem = OrigemExtracaoV1.model_validate({"anexo_id": "QA-ENT-01", "formato": formato, "localizador": "Ponto de origem fictício", **campos})
                self.assertEqual(origem.formato.value, formato)

    def test_pdf_audio_planilha_e_json_exigem_localizacao_estruturada(self):
        for formato in ["pdf_textual", "pdf_digitalizado", "audio", "xlsx", "json", "texto", "csv"]:
            with self.subTest(formato=formato), self.assertRaises(ValidationError):
                OrigemExtracaoV1.model_validate({"anexo_id": "QA-ENT-01", "formato": formato, "localizador": "A confirmar"})
        with self.assertRaises(ValidationError):
            OrigemExtracaoV1.model_validate({"anexo_id": "QA-ENT-02", "formato": "audio", "localizador": "Trecho", "inicio_segundos": 8.0, "fim_segundos": 7.0})

    def test_ilegivel_e_ausente_preservam_null_explicito(self):
        campo = {"nome": "endereco", "valor": None, "estado": "ilegivel", "origem": self.origem}
        self.assertIsNone(CampoExtraidoV1.model_validate(campo).valor)
        for estado in ["ilegivel", "ausente_no_material"]:
            with self.subTest(estado=estado), self.assertRaises(ValidationError):
                CampoExtraidoV1.model_validate({**campo, "estado": estado, "valor": "Endereço inferido"})
        del campo["valor"]
        with self.assertRaises(ValidationError):
            CampoExtraidoV1.model_validate(campo)

    def test_valor_json_extraido_nao_aceita_numeros_nao_finitos(self):
        for valor in [float("nan"), {"observacao": [float("inf")]}]:
            with self.subTest(valor=valor), self.assertRaises(ValidationError):
                CampoExtraidoV1.model_validate({"nome": "medida", "valor": valor, "estado": "apresentado_legivel", "origem": self.origem})

    def test_extracao_nao_atribui_valor_ao_anexo_errado(self):
        campo = {"nome": "endereco", "valor": None, "estado": "ilegivel", "origem": self.origem}
        dados = {"id": "EXT-01", "anexo_id": "QA-ENT-09", "formato": "pdf_digitalizado", "versao": 1,
                 "metodo": "fixture-sem-extrator", "extraida_em": "2026-12-11T08:15:00-04:00",
                 "estado": "concluida", "campos": [campo], "alertas": ["Campo ilegível"], "erro": None}
        self.assertIsNone(ExtracaoV1.model_validate(dados).campos[0].valor)
        for alteracao in [{"anexo_id": "OUTRO-ANEXO"}, {"formato": "pdf_textual"}, {"campos": [campo, campo]}, {"estado": "falha"}]:
            with self.subTest(alteracao=alteracao), self.assertRaises(ValidationError):
                ExtracaoV1.model_validate({**dados, **alteracao})

    def test_rag_so_fundamenta_com_fonte_aprovada_e_ciclo_compativel(self):
        dados = {"resultado": "fundamentada", "texto": "Marcador sintético ALFA", "ano_letivo": 2027,
                 "fontes": [self.fonte], "requer_revisao": False}
        RespostaRAGV1.model_validate(dados)
        for estado in ["PENDENTE_VALIDACAO", "HISTORICO", "RESTRITO", "EXCLUIDO"]:
            with self.subTest(estado=estado), self.assertRaises(ValidationError):
                RespostaRAGV1.model_validate({**dados, "fontes": [{**self.fonte, "estado": estado}]})
        for alteracao in [{"fontes": []}, {"ano_letivo": None}, {"ano_letivo": 2026}]:
            with self.subTest(alteracao=alteracao), self.assertRaises(ValidationError):
                RespostaRAGV1.model_validate({**dados, **alteracao})

    def test_rag_abstencao_e_conflito_exigem_revisao(self):
        for resultado in ["sem_evidencia", "conflito"]:
            dados = {"resultado": resultado, "texto": "Necessária conferência humana.", "ano_letivo": 2027, "fontes": [], "requer_revisao": True}
            RespostaRAGV1.model_validate(dados)
            with self.subTest(resultado=resultado), self.assertRaises(ValidationError):
                RespostaRAGV1.model_validate({**dados, "requer_revisao": False})

    def test_revisoes_individual_e_gerencial_sao_distintas(self):
        for alteracao in [{"perfil": "gestor"}, {"artefato": "relatorio_gerencial"}]:
            with self.subTest(alteracao=alteracao), self.assertRaises(ValidationError):
                RevisaoIndividualV1.model_validate({**self.revisao, **alteracao})
        gerencial = {k: v for k, v in self.revisao.items() if k != "protocolo"}
        for alteracao in [{"perfil": "revisor_individual"}, {"decisao": "solicitar_complementacao"}, {"protocolo": "LAB-EDU-0001"}]:
            with self.subTest(alteracao=alteracao), self.assertRaises(ValidationError):
                RevisaoGerencialV1.model_validate({**gerencial, **alteracao})

    def test_minuta_nao_aproveita_aprovacao_de_outra_versao_ou_protocolo(self):
        aprovada = {**self.minuta, "situacao": "aprovada", "revisao": self.revisao}
        MinutaIndividualV1.model_validate(aprovada)
        for alteracao in [{"versao": 2}, {"protocolo": "LAB-EDU-0002"}, {"artefato_id": "OUTRA-MINUTA"}, {"decisao": "reprovada"}, {"instante": "2026-12-11T08:00:00-04:00"}]:
            with self.subTest(alteracao=alteracao), self.assertRaises(ValidationError):
                MinutaIndividualV1.model_validate({**aprovada, "revisao": {**self.revisao, **alteracao}})
        with self.assertRaises(ValidationError):
            MinutaIndividualV1.model_validate({**aprovada, "revisao": None})

    def test_projecao_publica_preserva_texto_e_exclui_dados_internos(self):
        minuta = MinutaIndividualV1.model_validate({**self.minuta, "situacao": "aprovada", "revisao": self.revisao})
        publica = RespostaPublicaV1.de_minuta(minuta)
        self.assertEqual(publica.texto, minuta.texto)
        self.assertEqual(set(publica.model_dump()), {"versao_contrato", "protocolo", "situacao", "texto", "fontes"})
        with self.assertRaises(ValueError):
            RespostaPublicaV1.de_minuta(MinutaIndividualV1.model_validate(self.minuta))
        with self.assertRaises(ValidationError):
            RespostaPublicaV1.model_validate({"protocolo": "LAB-EDU-0001", "situacao": "aguardando_revisao", "texto": "Rascunho interno", "fontes": []})

    def test_taxa_distingue_zero_de_nao_calculavel_e_confere_denominador(self):
        self.assertIsNone(TaxaV1(numerador=0, denominador=0, valor=None).valor)
        self.assertEqual(TaxaV1(numerador=0, denominador=2, valor=0.0).valor, 0.0)
        for dados in [{"numerador": 0, "denominador": 0, "valor": 0.0}, {"numerador": 2, "denominador": 1, "valor": 1.0}, {"numerador": 1, "denominador": 2, "valor": 0.7}, {"numerador": 1, "denominador": 2, "valor": float("nan")}, {"numerador": True, "denominador": 2, "valor": 0.5}]:
            with self.subTest(dados=dados), self.assertRaises(ValidationError):
                TaxaV1.model_validate(dados)

    def test_mediana_exige_amostra_e_valor_finito(self):
        for dados in [{"valor": 0.0, "quantidade_validos": 0, "quantidade_excluidos": 2}, {"valor": None, "quantidade_validos": 1, "quantidade_excluidos": 0}, {"valor": float("inf"), "quantidade_validos": 1, "quantidade_excluidos": 0}]:
            with self.subTest(dados=dados), self.assertRaises(ValidationError):
                MedianaV1.model_validate(dados)
        self.assertEqual(MedianaV1(valor=0.0, quantidade_validos=1, quantidade_excluidos=0).valor, 0.0)

    def test_recorte_e_contagens_nao_escondem_reenvios_ou_totais_divergentes(self):
        with self.assertRaises(ValidationError):
            RecorteV1.model_validate({**self.recorte, "fim": self.recorte["inicio"]})
        IndicadoresV1.model_validate(self.indicadores)
        for alteracao in [{"protocolos_entregues": 1}, {"recebimentos_incluindo_reenvio": 1}, {"volume_por_dia": [{"dia": "2026-12-11", "quantidade": 1}]}]:
            with self.subTest(alteracao=alteracao), self.assertRaises(ValidationError):
                IndicadoresV1.model_validate({**self.indicadores, **alteracao})

    def test_relatorio_gerencial_nao_reutiliza_decisao_individual(self):
        dados = {"id": "REL-QA-01", "versao": 1, "situacao": "aguardando_revisao",
                 "criado_em": "2026-12-13T01:05:00-04:00", "indicadores": self.indicadores,
                 "texto": "Relatório do recorte fictício vazio.", "revisao": None}
        RelatorioGerencialV1.model_validate(dados)
        with self.assertRaises(ValidationError):
            RelatorioGerencialV1.model_validate({**dados, "situacao": "aprovada", "revisao": self.revisao})
        revisao = {"artefato_id": "REL-QA-01", "versao": 1, "decisao": "aprovada", "revisor_id": "QA-ATOR-G", "instante": "2026-12-13T01:10:00-04:00", "justificativa": "Recorte conferido."}
        RelatorioGerencialV1.model_validate({**dados, "situacao": "publicada", "revisao": revisao})
        with self.assertRaises(ValidationError):
            RelatorioGerencialV1.model_validate({**dados, "situacao": "publicada", "revisao": {**revisao, "versao": 2}})


if __name__ == "__main__":
    unittest.main()
