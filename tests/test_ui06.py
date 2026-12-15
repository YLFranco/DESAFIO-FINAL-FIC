"""UI06 (#26): Dashboard gerencial com os recortes simulados de QA-IND-01 (QA-C18 e inicio da QA-C19)."""

from datetime import UTC, date, datetime, timedelta
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from app.contracts.v1 import IndicadoresV1
from app.contracts.v1.enums import Categoria, Perfil, Situacao
from app.contracts.v1.models import TaxaV1
from ui import dashboard as dsh
from ui.config import UISettings
from ui.sessao import PERFIS_DEMO, Usuario

ROOT = Path(__file__).resolve().parents[1]
GABARITO = json.loads((ROOT / "tests" / "qa01" / "gabaritos" / "indicadores.json").read_text(encoding="utf-8"))
ESPERADO = GABARITO["esperado"]
TEM_STREAMLIT = importlib.util.find_spec("streamlit") is not None
GESTOR = next(item for item in PERFIS_DEMO if item.id == "QA-ATOR-G")

GERAL = dsh.Filtros(date(2026, 12, 11), date(2026, 12, 13))
RECORTE = {
    "QA-RECORTE-01": dsh.Filtros(date(2026, 12, 11), date(2026, 12, 13), Categoria.SED10, None),
    "QA-RECORTE-02": dsh.Filtros(date(2026, 12, 11), date(2026, 12, 13), Categoria.SED10, Situacao.RESPONDIDA),
    "QA-RECORTE-03": dsh.Filtros(date(2026, 12, 11), date(2026, 12, 13), Categoria.SED04, Situacao.RESPONDIDA),
}
PERIODO_VAZIO = dsh.Filtros(date(2026, 12, 12), date(2026, 12, 13))
# Rotulos do gabarito -> codigos do contrato
SITUACAO_GABARITO = {"Respondida": "respondida", "Aguarda complemento documental": "aguardando_complementacao",
                     "Em correção": "em_correcao"}
DECISAO_GABARITO = {"aprovada": "aprovada", "reprovada": "reprovada", "solicitar correção": "solicitar_correcao",
                    "sem decisão": None}


def cenarios():
    return {item.id: item for item in dsh.carregar_cenarios()}


def consultar(filtros):
    return dsh.consultar(dsh.SimulacaoIndicadores(), filtros)


class CenariosConferidosComGabaritoTests(unittest.TestCase):
    def test_recorte_geral_e_o_exemplo_do_contrato(self):
        exemplo = json.loads((ROOT / "app" / "examples" / "v1" / "indicadores.json").read_text(encoding="utf-8"))
        self.assertEqual(consultar(GERAL).model_dump(mode="json"),
                         IndicadoresV1.model_validate(exemplo).model_dump(mode="json"))

    def test_recorte_geral_confere_as_cinco_visoes_com_o_gabarito(self):
        ind = consultar(GERAL)
        self.assertEqual(ind.recorte.inicio, datetime.fromisoformat(GABARITO["periodo_abertura"]["inicio_inclusivo"]))
        self.assertEqual(ind.recorte.fim, datetime.fromisoformat(GABARITO["periodo_abertura"]["fim_exclusivo"]))
        self.assertEqual(ind.recorte.corte, datetime.fromisoformat(GABARITO["corte_exclusivo"]))
        self.assertEqual(ind.versao_dados, f"{GABARITO['id']}/{GABARITO['versao_gabarito']}")
        for campo in ("protocolos_distintos", "recebimentos_incluindo_reenvio", "reenvios_idempotentes",
                      "protocolos_entregues"):
            self.assertEqual(getattr(ind, campo), ESPERADO[campo], campo)
        self.assertEqual({item.dia.isoformat(): item.quantidade for item in ind.volume_por_dia},
                         ESPERADO["volume_por_dia"])
        self.assertEqual({(item.categoria.value, item.situacao.value): item.quantidade
                          for item in ind.servico_por_situacao},
                         {(servico, SITUACAO_GABARITO[rotulo]): quantidade
                          for servico, grupos in ESPERADO["servico_por_situacao"].items()
                          for rotulo, quantidade in grupos.items()})
        self.assertEqual({item.motivo: item.quantidade for item in ind.pendencias_por_motivo},
                         ESPERADO["pendencias_abertas_por_motivo"])
        self.assertEqual({(item.decisao.value if item.decisao else None): item.quantidade
                          for item in ind.decisoes_individuais},
                         {DECISAO_GABARITO[rotulo]: quantidade
                          for rotulo, quantidade in ESPERADO["decisoes_individuais"].items()})
        tempos = {item.categoria.value: item for item in ind.tempos_por_servico}
        for servico, esperado in ESPERADO["tempos_por_servico"].items():
            self.assertEqual(tempos[servico].total.valor, esperado["entrega_mediana_min"])
            self.assertEqual(tempos[servico].ativo.valor, esperado["ativo_mediana_min"])
            self.assertEqual(tempos[servico].total.quantidade_validos, esperado["protocolos_com_tempos_validos"])
            self.assertEqual(tempos[servico].total.quantidade_excluidos, esperado["protocolos_sem_entrega"])
        self.assertEqual(ind.tempo_total.valor, ESPERADO["tempos_globais"]["entrega_mediana_min"])
        self.assertEqual(ind.tempo_ativo.valor, ESPERADO["tempos_globais"]["ativo_mediana_min"])
        for campo, chave in (("taxa_pendencia_documental_sed10", "taxa_pendencia_documental_SED10"),
                             ("taxa_aprovacao_individual", "taxa_aprovacao_individual")):
            self.assertEqual(getattr(ind, campo).model_dump(), ESPERADO[chave])

    def test_recortes_de_conferencia_batem_com_o_gabarito(self):
        for item in GABARITO["recortes_de_conferencia"]:
            with self.subTest(recorte=item["id"]):
                ind = consultar(RECORTE[item["id"]])
                self.assertEqual(ind.recorte.categoria, item["servico"])
                self.assertEqual(ind.recorte.situacao, SITUACAO_GABARITO.get(item["situacao"]))
                self.assertEqual(ind.protocolos_distintos, item["protocolos_distintos"])
                self.assertEqual(ind.taxa_pendencia_documental_sed10.denominador, item["denominador_pendencia_sed10"])
                self.assertEqual(ind.taxa_pendencia_documental_sed10.valor, item["taxa_de_pendencia_sed10"])
                self.assertEqual(ind.taxa_aprovacao_individual.denominador, item["denominador_aprovacao"])
                self.assertEqual(ind.taxa_aprovacao_individual.valor, item["taxa_de_aprovacao"])

    def test_recortes_repetem_as_linhas_do_recorte_geral(self):
        """Cada recorte so traz linhas que o recorte geral ja traz, sem valores novos por servico."""
        geral = consultar(GERAL)
        linhas_gerais = {(item.categoria, item.situacao): item.quantidade for item in geral.servico_por_situacao}
        tempos_gerais = {item.categoria: item for item in geral.tempos_por_servico}
        for nome, filtros in RECORTE.items():
            with self.subTest(recorte=nome):
                ind = consultar(filtros)
                for item in ind.servico_por_situacao:
                    self.assertEqual(item.categoria, filtros.categoria)
                    self.assertTrue(filtros.situacao is None or item.situacao == filtros.situacao)
                    self.assertEqual(item.quantidade, linhas_gerais[(item.categoria, item.situacao)])
                for item in ind.tempos_por_servico:
                    self.assertEqual(item.total.valor, tempos_gerais[item.categoria].total.valor)
                    self.assertEqual(item.ativo.valor, tempos_gerais[item.categoria].ativo.valor)
                self.assertEqual([item.dia for item in ind.volume_por_dia], [item.dia for item in geral.volume_por_dia])

    def test_periodo_sem_solicitacoes_e_o_dia_vazio_do_gabarito(self):
        ind = consultar(PERIODO_VAZIO)
        self.assertEqual(ESPERADO["volume_por_dia"]["2026-12-12"], 0)
        self.assertEqual([(item.dia.isoformat(), item.quantidade) for item in ind.volume_por_dia], [("2026-12-12", 0)])
        self.assertEqual(ind.protocolos_distintos, 0)
        self.assertIsNone(ind.taxa_pendencia_documental_sed10.valor)
        self.assertIsNone(ind.taxa_aprovacao_individual.valor)

    def test_todos_os_cenarios_usam_a_mesma_versao_e_corte(self):
        for cenario in cenarios().values():
            self.assertEqual(cenario.indicadores.versao_dados, "QA-IND-01/0.1")
            self.assertEqual(cenario.indicadores.recorte.corte, datetime.fromisoformat(GABARITO["corte_exclusivo"]))


def indicadores_com_limite_deslocado(ind: IndicadoresV1, limite: str) -> IndicadoresV1:
    recorte = ind.recorte.model_copy(update={limite: getattr(ind.recorte, limite) + timedelta(hours=12)})
    return ind.model_copy(update={"recorte": recorte})


class FiltrosEFonteTests(unittest.TestCase):
    def test_periodo_da_tela_inclui_o_ultimo_dia_e_o_contrato_usa_fim_exclusivo(self):
        filtros = dsh.Filtros.por_dias(date(2026, 12, 11), date(2026, 12, 12))
        self.assertEqual(filtros, GERAL)
        self.assertEqual(filtros.descrever(), "11/12/2026 a 12/12/2026 · todos os serviços · todas as situações")
        with self.assertRaises(ValueError):
            dsh.Filtros.por_dias(date(2026, 12, 12), date(2026, 12, 11))

    def test_filtro_fora_dos_cenarios_e_informado(self):
        for filtros in (dsh.Filtros(date(2026, 12, 11), date(2026, 12, 13), Categoria.SED07),
                        dsh.Filtros(date(2026, 12, 11), date(2026, 12, 12))):
            with self.subTest(filtros=filtros):
                with self.assertRaisesRegex(dsh.RecorteNaoSimulado, "fora dos cenários simulados"):
                    consultar(filtros)

    def test_retorno_de_outro_recorte_ou_fora_do_contrato_e_falha(self):
        geral = consultar(GERAL)
        outro = mock.Mock(consultar=mock.Mock(return_value=geral))
        with self.assertRaisesRegex(dsh.FalhaCarga, "outro recorte"):
            dsh.consultar(outro, RECORTE["QA-RECORTE-01"])
        invalido = geral.model_dump(mode="json")
        invalido["protocolos_distintos"] = 5
        with self.assertRaisesRegex(dsh.FalhaCarga, "contrato"):
            dsh.consultar(mock.Mock(consultar=mock.Mock(return_value=invalido)), GERAL)

    def test_rejeita_inicio_ou_fim_com_horario_diferente_no_mesmo_dia(self):
        geral = consultar(GERAL)
        for limite in ("inicio", "fim"):
            with self.subTest(limite=limite):
                parcial = indicadores_com_limite_deslocado(geral, limite)
                fonte = mock.Mock(consultar=mock.Mock(return_value=parcial))
                with self.assertRaisesRegex(dsh.FalhaCarga, "outro recorte"):
                    dsh.consultar(fonte, GERAL)

    def test_aceita_instantes_equivalentes_expressos_em_utc(self):
        geral = consultar(GERAL)
        recorte = geral.recorte.model_copy(update={
            "inicio": geral.recorte.inicio.astimezone(UTC),
            "fim": geral.recorte.fim.astimezone(UTC),
        })
        em_utc = geral.model_copy(update={"recorte": recorte})
        recebido = dsh.consultar(mock.Mock(consultar=mock.Mock(return_value=em_utc.model_dump(mode="json"))), GERAL)
        self.assertEqual(recebido.recorte.model_dump(mode="json"), recorte.model_dump(mode="json"))

    def test_periodo_incompativel_nao_e_guardado_na_previa(self):
        geral = consultar(GERAL)
        estado = {}
        previa = dsh.solicitar_minuta(estado, "QA-ATOR-G", GERAL, geral)
        parcial = indicadores_com_limite_deslocado(geral, "inicio")
        with self.assertRaisesRegex(dsh.FalhaCarga, "outro recorte"):
            dsh.solicitar_minuta(estado, "QA-ATOR-G", GERAL, parcial)
        self.assertEqual(estado[dsh.CHAVE_SOLICITACOES], [previa])

    def test_arquivo_de_cenarios_corrompido_e_falha_de_carga(self):
        with tempfile.TemporaryDirectory() as pasta:
            quebrado = Path(pasta) / "recortes.json"
            quebrado.write_text("{", encoding="utf-8")
            with self.assertRaises(dsh.FalhaCarga):
                dsh.carregar_cenarios(arquivo_recortes=quebrado)
            with self.assertRaises(dsh.FalhaCarga):
                dsh.carregar_cenarios(arquivo_geral=Path(pasta) / "inexistente.json")

    def test_simulacao_apenas_com_perfil_ficticio_em_ambiente_local(self):
        local = UISettings(app_env="local", perfis_demo=True)
        estado = {}
        self.assertIsInstance(dsh.criar_fonte(local, GESTOR, estado), dsh.SimulacaoIndicadores)
        self.assertIs(dsh.criar_fonte(local, GESTOR, estado), estado[dsh.CHAVE_SIMULACAO])
        real = Usuario("G-1", "Gestor", Perfil.GESTOR, "api")
        self.assertIsInstance(dsh.criar_fonte(local, real, {}), dsh.IndicadoresPendentes)
        self.assertIsInstance(dsh.criar_fonte(UISettings(app_env="homologacao"), GESTOR, {}), dsh.IndicadoresPendentes)
        with self.assertRaisesRegex(dsh.IndicadoresIndisponiveis, "#25"):
            dsh.IndicadoresPendentes().consultar(GERAL)


class VisoesTests(unittest.TestCase):
    def test_cinco_visoes_com_unidade_e_denominador(self):
        lista = dsh.visoes(consultar(GERAL))
        self.assertEqual([item.id for item in lista], ["volume_por_dia", "servico_por_situacao",
                                                       "pendencias_por_motivo", "decisoes_individuais",
                                                       "tempos_por_servico"])
        for visao in lista:
            self.assertTrue(visao.unidade and visao.denominador and visao.grafico)
            self.assertEqual(visao.estado, "dados")
        tempos = lista[4]
        self.assertEqual(tempos.unidade, "minutos (mediana)")
        self.assertEqual([(linha["servico"], linha["total"], linha["ativo"]) for linha in tempos.linhas],
                         [("SED10", "240 min", "30 min"), ("SED04", "não calculável", "não calculável"),
                          ("SED07", "120 min", "15 min")])
        self.assertIn("2 de 3", lista[3].denominador)
        self.assertIn("1 de 2", lista[2].denominador)

    def test_distingue_zero_ausencia_e_nao_calculavel(self):
        recorte02 = {item.id: item for item in dsh.visoes(consultar(RECORTE["QA-RECORTE-02"]))}
        self.assertEqual(recorte02["pendencias_por_motivo"].estado, "zero")
        self.assertIn("0% (0 de 1)", recorte02["pendencias_por_motivo"].denominador)

        recorte03 = {item.id: item for item in dsh.visoes(consultar(RECORTE["QA-RECORTE-03"]))}
        self.assertEqual(recorte03["volume_por_dia"].estado, "zero")
        for chave in ("servico_por_situacao", "pendencias_por_motivo", "decisoes_individuais", "tempos_por_servico"):
            self.assertEqual(recorte03[chave].estado, "sem_dados", chave)
        self.assertIn("não calculável (0 de 0; denominador zero)", recorte03["decisoes_individuais"].denominador)

        geral = consultar(GERAL)
        so_sed04 = geral.model_copy(update={"tempos_por_servico": [geral.tempos_por_servico[1]]})
        self.assertEqual(dsh.visao_tempos(so_sed04).estado, "nao_calculavel")
        sem_motivo = geral.model_copy(update={"pendencias_por_motivo": []})
        self.assertEqual(dsh.visao_pendencias(sem_motivo).estado, "zero")

    def test_tela_exibe_o_valor_do_contrato_sem_recalcular(self):
        # Valor propositalmente diferente de numerador/denominador: a tela mostra o que o contrato traz.
        taxa = TaxaV1.model_construct(numerador=1, denominador=3, valor=0.25)
        self.assertEqual(dsh.formatar_taxa(taxa), "25% (1 de 3)")
        self.assertEqual(dsh.valor_taxa(TaxaV1(numerador=0, denominador=0, valor=None)), "não calculável")
        self.assertEqual(dsh.formatar_minutos(22.5), "22,5 min")
        self.assertEqual(dsh.formatar_mediana(consultar(GERAL).tempo_ativo),
                         "22,5 min (2 válido(s), 2 excluído(s))")


class SolicitacaoMinutaTests(unittest.TestCase):
    def test_previa_guarda_copia_e_nao_muda_com_novos_filtros(self):
        estado = {}
        instante = datetime.fromisoformat("2026-12-13T10:00:00-04:00")
        geral = consultar(GERAL)
        primeira = dsh.solicitar_minuta(estado, "QA-ATOR-G", GERAL, geral, agora=lambda: instante)
        geral.protocolos_distintos = 99  # alterar o objeto exibido nao altera a copia
        segunda = dsh.solicitar_minuta(estado, "QA-ATOR-G", RECORTE["QA-RECORTE-01"],
                                       consultar(RECORTE["QA-RECORTE-01"]), agora=lambda: instante)
        self.assertEqual(estado[dsh.CHAVE_SOLICITACOES], [primeira, segunda])
        self.assertEqual(primeira.indicadores["protocolos_distintos"], 4)
        self.assertEqual(primeira.filtros, {"inicio": "2026-12-11", "fim_exclusivo": "2026-12-13",
                                            "categoria": None, "situacao": None})
        self.assertEqual(segunda.filtros["categoria"], "SED10")
        self.assertEqual(primeira.corte, datetime.fromisoformat("2026-12-13T00:00:00-04:00"))
        self.assertEqual(primeira.versao_dados, "QA-IND-01/0.1")
        self.assertTrue(primeira.simulacao)
        for issue in ("#25", "#27", "#28"):
            self.assertIn(issue, primeira.situacao_envio)


def roteiro_dashboard():
    from ui.tela_dashboard import pagina_dashboard

    pagina_dashboard()


def falha_ao_carregar():
    raise dsh.FalhaCarga("arquivo ilegível.")


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class TelaDashboardTests(unittest.TestCase):
    def abrir(self, usuario=GESTOR, config=None, simulacao=None):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_function(roteiro_dashboard, default_timeout=30)
        app.session_state["usuario"] = usuario
        app.session_state["_config"] = config or UISettings(
            app_env="local", perfis_demo=True, api_url="http://127.0.0.1:9", api_timeout=1,
        )
        if simulacao is not None:
            app.session_state[dsh.CHAVE_SIMULACAO] = simulacao
        return app.run()

    @staticmethod
    def filtrar(app, categoria="todos", situacao="todos", periodo=None):
        from ui.tela_dashboard import CHAVE_CATEGORIA, CHAVE_PERIODO, CHAVE_SITUACAO

        if periodo is not None:
            app.date_input(key=CHAVE_PERIODO).set_value(periodo)
        app.selectbox(key=CHAVE_CATEGORIA).set_value(categoria)
        app.selectbox(key=CHAVE_SITUACAO).set_value(situacao)
        return app.run()

    @staticmethod
    def texto(app):
        partes = [item.value for grupo in (app.markdown, app.caption, app.info, app.warning, app.error, app.success,
                                           app.subheader, app.metric) for item in grupo]
        return " ".join(str(item) for item in partes).replace("\\", "")

    @staticmethod
    def tabelas(app):
        return [item.value for item in app.dataframe]

    @staticmethod
    def graficos(app):
        return app.get("vega_lite_chart")

    def botao_minuta(self, app):
        return next(item for item in app.button if item.label == "Solicitar minuta gerencial")

    def test_cinco_pares_tabela_grafico_no_recorte_geral(self):
        app = self.abrir()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Dashboard gerencial")
        self.assertEqual([item.value for item in app.subheader],
                         ["Volume por dia", "Serviço por situação", "Motivos de pendência", "Decisões individuais",
                          "Tempos por serviço"])
        self.assertEqual(len(self.graficos(app)), 5)
        self.assertEqual(len(app.dataframe), 5)
        volume, servico, pendencias, decisoes, tempos = self.tabelas(app)
        self.assertEqual(volume.to_dict("records"), [{"Dia": "11/12/2026", "Protocolos": 4},
                                                     {"Dia": "12/12/2026", "Protocolos": 0}])
        self.assertEqual(servico["Protocolos"].sum(), 4)
        self.assertEqual(pendencias.to_dict("records"), [{"Motivo": "Documental", "Pendências abertas": 1}])
        self.assertEqual(dict(zip(decisoes["Última decisão"], decisoes["Protocolos"])),
                         {"Aprovada": 2, "Reprovada": 1, "Pedido de correção": 0, "Sem decisão": 1})
        self.assertEqual(list(tempos["Mediana até a entrega"]), ["240 min", "não calculável", "120 min"])
        texto = self.texto(app)
        for trecho in ("Simulação local", "Versão dos dados: QA-IND-01/0.1", "Corte: 13/12/2026 00:00 (exclusivo)",
                       "Unidade: minutos (mediana)", "Unidade: protocolos distintos abertos no dia",
                       "Recorte: 11/12/2026 a 12/12/2026 · todos os serviços · todas as situações",
                       "66,67% (2 de 3)", "50% (1 de 2)", "22,5 min (2 válido(s), 2 excluído(s))"):
            self.assertIn(trecho, texto)
        self.assertEqual([item.value for item in app.metric], ["4", "2", "50%", "66,67%"])

    def test_graficos_usam_os_mesmos_valores_das_tabelas(self):
        import pyarrow as pa

        app = self.abrir()
        dados = [pa.ipc.open_stream(item.proto.datasets[0].data.data).read_all().to_pandas()
                 for item in self.graficos(app)]
        volume, servico, pendencias, decisoes, tempos = self.tabelas(app)
        self.assertEqual(list(dados[0]["quantidade"]), list(volume["Protocolos"]))
        self.assertEqual(list(dados[1]["quantidade"]), list(servico["Protocolos"]))
        self.assertEqual(list(dados[2]["quantidade"]), list(pendencias["Pendências abertas"]))
        self.assertEqual(list(dados[3]["quantidade"]), list(decisoes["Protocolos"]))
        # Mediana nula (SED04) nao vira barra de zero: fica so na tabela, como "nao calculavel".
        self.assertEqual(dados[4][["servico", "medida", "minutos"]].values.tolist(),
                         [["SED10", "Até a entrega", 240], ["SED10", "Tempo ativo", 30],
                          ["SED07", "Até a entrega", 120], ["SED07", "Tempo ativo", 15]])

    def test_mesmo_recorte_vale_para_as_cinco_visoes(self):
        app = self.filtrar(self.abrir(), "SED10")
        self.assertFalse(app.exception)
        legendas = [item.value for item in app.caption if str(item.value).startswith("Unidade:")]
        self.assertEqual(len(legendas), 5)
        self.assertTrue(all("11/12/2026 a 12/12/2026 · SED10 · todas as situações" in item for item in legendas))
        volume, servico, _, decisoes, tempos = self.tabelas(app)
        self.assertEqual(list(volume["Protocolos"]), [2, 0])
        self.assertEqual(set(servico["Serviço"]), {"SED10"})
        self.assertEqual(list(tempos["Serviço"]), ["SED10"])
        self.assertEqual([item.value for item in app.metric], ["2", "1", "50%", "100%"])

    def test_taxa_zero_e_diferente_de_taxa_nao_calculavel(self):
        app = self.filtrar(self.abrir(), "SED10", "respondida")
        self.assertIn("0% (0 de 1)", self.texto(app))
        self.assertIn("todas as quantidades desta visão são zero", self.texto(app))
        self.assertEqual(len(self.graficos(app)), 5)

        app = self.filtrar(app, "SED04", "respondida")
        texto = self.texto(app)
        self.assertIn("não calculável (0 de 0; denominador zero)", texto)
        self.assertEqual(texto.count("Sem dados nesta visão"), 4)
        # So o volume por dia tem linhas (dias com zero); as demais visoes informam ausencia de dados.
        self.assertEqual(len(self.graficos(app)), 1)
        self.assertEqual(len(app.dataframe), 1)
        self.assertEqual([item.value for item in app.metric], ["0", "0", "não calculável", "não calculável"])

    def test_periodo_sem_solicitacoes(self):
        app = self.filtrar(self.abrir(), periodo=(date(2026, 12, 12), date(2026, 12, 12)))
        self.assertFalse(app.exception)
        self.assertEqual(self.tabelas(app)[0].to_dict("records"), [{"Dia": "12/12/2026", "Protocolos": 0}])
        self.assertIn("Recorte: 12/12/2026 · todos os serviços", self.texto(app))

    def test_filtro_fora_dos_cenarios_simulados(self):
        app = self.filtrar(self.abrir(), "SED07")
        self.assertIn("fora dos cenários simulados", " ".join(item.value for item in app.warning))
        self.assertEqual(len(app.subheader), 0)
        self.assertEqual(len(self.graficos(app)), 0)
        self.assertTrue(self.botao_minuta(app).disabled)

    def test_atalho_aplica_recorte_de_conferencia(self):
        app = self.abrir()
        next(item for item in app.button if item.key == "dash_cenario_QA-RECORTE-02").click().run()
        self.assertEqual(app.selectbox(key="dash_categoria").value, "SED10")
        self.assertEqual(app.selectbox(key="dash_situacao").value, "respondida")
        self.assertIn("0% (0 de 1)", self.texto(app))

    def test_falha_ao_carregar_nao_exibe_valores(self):
        app = self.abrir(simulacao=dsh.SimulacaoIndicadores(carregar=falha_ao_carregar))
        self.assertFalse(app.exception)
        self.assertIn("Falha ao carregar os indicadores", " ".join(item.value for item in app.error))
        self.assertEqual(len(app.metric), 0)
        self.assertEqual(len(app.dataframe), 0)
        self.assertTrue(self.botao_minuta(app).disabled)

    def test_retorno_com_horario_divergente_bloqueia_painel_e_solicitacao_de_minuta(self):
        parcial = indicadores_com_limite_deslocado(consultar(GERAL), "inicio")
        simulacao = dsh.SimulacaoIndicadores(carregar=lambda: [
            dsh.CenarioSimulado("QA-IND-01", "Recorte incompatível", parcial),
        ])
        app = self.abrir(simulacao=simulacao)
        self.assertFalse(app.exception)
        self.assertIn("outro recorte", self.texto(app))
        self.assertEqual(len(app.metric), 0)
        self.assertEqual(len(app.dataframe), 0)
        self.assertTrue(self.botao_minuta(app).disabled)
        self.assertNotIn(dsh.CHAVE_SOLICITACOES, app.session_state)

    def test_sem_simulacao_informa_dependencia_da_api09(self):
        real = Usuario("G-1", "Gestor", Perfil.GESTOR, "api")
        app = self.abrir(usuario=real)
        self.assertIn("API09, Issue #25", " ".join(item.value for item in app.info))
        self.assertNotIn("Simulação local", self.texto(app))
        self.assertEqual(len(app.dataframe), 0)
        self.assertTrue(self.botao_minuta(app).disabled)

    def test_solicitacao_preserva_copia_apos_mudar_filtros(self):
        app = self.abrir()
        self.botao_minuta(app).click().run()
        app = self.filtrar(app, "SED10")
        self.botao_minuta(app).click().run()
        app = self.filtrar(app, "SED07")  # fora dos cenarios: as previas anteriores continuam
        primeira, segunda = app.session_state[dsh.CHAVE_SOLICITACOES]
        self.assertEqual((primeira.filtros["categoria"], primeira.indicadores["protocolos_distintos"]), (None, 4))
        self.assertEqual((segunda.filtros["categoria"], segunda.indicadores["protocolos_distintos"]), ("SED10", 2))
        texto = self.texto(app)
        self.assertIn("Prévia nº 1 · SIMULAÇÃO LOCAL", texto)
        self.assertIn("Prévia nº 2 · SIMULAÇÃO LOCAL", texto)
        self.assertIn("Recorte: 11/12/2026 a 12/12/2026 · todos os serviços · todas as situações", texto)
        self.assertIn("Versão dos dados: QA-IND-01/0.1", texto)
        self.assertIn("Data de corte: 13/12/2026 00:00", texto)
        self.assertIn("não enviada", texto)

    def test_outros_perfis_nao_acessam(self):
        revisor = next(item for item in PERFIS_DEMO if item.id == "QA-ATOR-R")
        app = self.abrir(usuario=revisor)
        self.assertIn("não está disponível", app.error[0].value)
        self.assertEqual(len(app.title), 0)


@unittest.skipUnless(TEM_STREAMLIT, "instale requirements-ui.txt para os testes de interface")
class NavegacaoGestorTests(unittest.TestCase):
    def test_area_do_gestor_leva_ao_dashboard(self):
        from streamlit.testing.v1 import AppTest

        ambiente = {"EDUORIENTA_APP_ENV": "local", "EDUORIENTA_UI_PERFIS_DEMO": "true",
                    "EDUORIENTA_API_URL": "http://127.0.0.1:9", "EDUORIENTA_API_TIMEOUT": "1"}
        with mock.patch.dict(os.environ, ambiente):
            app = AppTest.from_file(str(ROOT / "ui" / "streamlit_app.py"), default_timeout=30).run()
            app.radio[0].set_value("QA-ATOR-G")
            next(item for item in app.button if item.label == "Entrar com perfil fictício").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.title[0].value, "Área do gestor")
            legendas = " ".join(item.value for item in app.caption)
            self.assertNotIn("UI06 #26", legendas)
            links = [item.label for item in app.get("page_link")]
            self.assertIn("Ir para Dashboard gerencial", links)
            self.assertIn("Ir para Revisão do relatório", links)


if __name__ == "__main__":
    unittest.main()
