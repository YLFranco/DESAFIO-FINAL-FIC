"""UI06 (#26): Dashboard gerencial com a API09 e os recortes simulados de QA-IND-01 (QA-C18 e inicio da QA-C19)."""

from copy import deepcopy
from datetime import UTC, date, datetime, time, timedelta
from email.message import Message
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from pydantic import SecretStr

from app.contracts.v1 import IndicadoresV1
from app.contracts.v1.enums import Categoria, Perfil, Situacao
from app.contracts.v1.models import TaxaV1
from ui import dashboard as dsh
from ui.conexao import ClienteAPI, FalhaConexao
from ui.config import UISettings
from ui.sessao import CHAVE_SESSAO_API, PERFIS_DEMO, SessaoAPI, Usuario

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


# --- API09 ficticia: ClienteAPI real com `abrir` substituido; nenhum acesso a rede ------------

URL_API = "http://127.0.0.1:9"
TOKEN = SecretStr("t" * 43)  # token ficticio
GESTOR_API = Usuario("G-1", "Gestor fictício", Perfil.GESTOR, "api", (Perfil.GESTOR,))
EXEMPLO = json.loads((ROOT / "app" / "examples" / "v1" / "indicadores.json").read_text(encoding="utf-8"))


def erro_http(codigo):
    corpo = json.dumps({"codigo": "FICTICIO", "mensagem": "Resposta fictícia."}).encode()
    return HTTPError(URL_API, codigo, "erro", Message(), io.BytesIO(corpo))


def versao_exemplo(numero):
    """QA-IND-01 (11-12/12) com uma versao diferente a cada consulta, como se a base mudasse entre reruns."""
    dados = deepcopy(EXEMPLO)
    dados["versao_dados"] = f"API09-FICTICIA/{numero}"
    return dados


class APIFicticia:
    """Responde como a API09 e registra cada pedido; `resposta(n)` devolve dict ou excecao."""

    def __init__(self, resposta):
        self.resposta = resposta
        self.pedidos = []

    def abrir(self, pedido, timeout):
        self.pedidos.append(pedido)
        resultado = self.resposta(len(self.pedidos))
        if isinstance(resultado, BaseException):
            raise resultado
        return io.BytesIO(json.dumps(resultado).encode())

    def cliente(self, base_url, timeout):
        return ClienteAPI(base_url, timeout, self.abrir)

    def fonte(self):
        return dsh.IndicadoresAPI(self.cliente(URL_API, 1), SessaoAPI(TOKEN, URL_API, GESTOR_API.id))


def estado_api(usuario=GESTOR_API, base_url=URL_API, usuario_id=None):
    return {"usuario": usuario, CHAVE_SESSAO_API: SessaoAPI(TOKEN, base_url, usuario_id or usuario.id)}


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

    def test_rejeita_inicio_fim_ou_corte_com_horario_diferente_no_mesmo_dia(self):
        geral = consultar(GERAL)
        for limite in ("inicio", "fim", "corte"):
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
            "corte": geral.recorte.corte.astimezone(UTC),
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
        # Gestor real sem sessao e perfil ficticio fora da demo local nao caem na simulacao.
        real = Usuario("G-1", "Gestor", Perfil.GESTOR, "api")
        self.assertIsInstance(dsh.criar_fonte(local, real, {}), dsh.SemSessaoAPI)
        self.assertIsInstance(dsh.criar_fonte(UISettings(app_env="homologacao"), GESTOR, {}), dsh.SemSessaoAPI)
        self.assertIsInstance(dsh.criar_fonte(local, GESTOR, estado_api(GESTOR)), dsh.SimulacaoIndicadores)
        with self.assertRaisesRegex(dsh.IndicadoresIndisponiveis, "sessão válida"):
            dsh.SemSessaoAPI().consultar(GERAL)

    def test_parametros_do_recorte_em_cuiaba_com_corte_igual_ao_fim_exclusivo(self):
        self.assertEqual(GERAL.parametros(), {"inicio": "2026-12-11T00:00:00-04:00",
                                              "fim": "2026-12-13T00:00:00-04:00",
                                              "corte": "2026-12-13T00:00:00-04:00"})
        self.assertEqual(RECORTE["QA-RECORTE-03"].parametros()["categoria"], "SED04")
        self.assertEqual(RECORTE["QA-RECORTE-03"].parametros()["situacao"], "respondida")
        self.assertEqual(dsh.periodo_recente(date(2026, 12, 16)), (date(2026, 12, 10), date(2026, 12, 16)))


class ConsultaAPI09Tests(unittest.TestCase):
    def test_gestor_autenticado_consulta_um_recorte_com_o_token_da_sessao(self):
        api = APIFicticia(lambda _: cenarios()["QA-RECORTE-02"].indicadores.model_dump(mode="json"))
        with mock.patch.object(dsh, "ClienteAPI", api.cliente):
            fonte = dsh.criar_fonte(UISettings(api_url=URL_API), GESTOR_API, estado_api())
        self.assertIsInstance(fonte, dsh.IndicadoresAPI)
        ind = dsh.consultar(fonte, RECORTE["QA-RECORTE-02"])
        self.assertEqual(ind.protocolos_distintos, 1)
        pedido, = api.pedidos
        partes = urlsplit(pedido.full_url)
        self.assertEqual(partes.path, "/api/v1/indicadores")
        self.assertEqual(pedido.get_header("Authorization"), "Bearer " + TOKEN.get_secret_value())
        self.assertEqual(parse_qs(partes.query), {
            "inicio": ["2026-12-11T00:00:00-04:00"], "fim": ["2026-12-13T00:00:00-04:00"],
            "corte": ["2026-12-13T00:00:00-04:00"], "categoria": ["SED10"], "situacao": ["respondida"],
        })

    def test_sem_sessao_do_mesmo_gestor_na_mesma_api_nada_e_consultado(self):
        cidadao = Usuario("A-1", "Cidadão fictício", Perfil.CIDADAO, "api", (Perfil.CIDADAO,))
        casos = {
            "sem sessão": (GESTOR_API, {"usuario": GESTOR_API}),
            "sessão de outro usuário": (GESTOR_API, estado_api(usuario_id="G-2")),
            "sessão de outra API": (GESTOR_API, estado_api(base_url="http://127.0.0.1:8")),
            "perfil não gestor": (cidadao, estado_api(cidadao)),
        }
        api = APIFicticia(versao_exemplo)
        with mock.patch.object(dsh, "ClienteAPI", api.cliente):
            for nome, (usuario, estado) in casos.items():
                with self.subTest(caso=nome):
                    fonte = dsh.criar_fonte(UISettings(api_url=URL_API), usuario, estado)
                    self.assertIsInstance(fonte, dsh.SemSessaoAPI)
                    with self.assertRaises(dsh.IndicadoresIndisponiveis):
                        dsh.consultar(fonte, GERAL)
        self.assertEqual(api.pedidos, [])

    def test_falhas_http_e_409_viram_estados_sem_valores(self):
        casos = ((401, FalhaConexao, "não autorizado"), (403, FalhaConexao, "não autorizado"),
                 (422, FalhaConexao, "validação"), (409, dsh.ProcessamentoPendente, "não consegue calcular"),
                 (503, FalhaConexao, "falha interna"))
        for codigo, erro, trecho in casos:
            with self.subTest(codigo=codigo):
                with self.assertRaisesRegex(erro, trecho):
                    dsh.consultar(APIFicticia(lambda _, c=codigo: erro_http(c)).fonte(), GERAL)

    def test_retorno_fora_do_contrato_ou_de_outro_recorte_e_falha(self):
        invalido = deepcopy(EXEMPLO)
        invalido["protocolos_distintos"] = 5
        with self.assertRaisesRegex(dsh.FalhaCarga, "contrato"):
            dsh.consultar(APIFicticia(lambda _: invalido).fonte(), GERAL)
        outro_corte = deepcopy(EXEMPLO)
        outro_corte["recorte"]["corte"] = "2026-12-12T12:00:00-04:00"
        with self.assertRaisesRegex(dsh.FalhaCarga, "outro recorte"):
            dsh.consultar(APIFicticia(lambda _: outro_corte).fonte(), GERAL)
        with self.assertRaisesRegex(dsh.FalhaCarga, "outro recorte"):  # filtros pedidos x geral devolvido
            dsh.consultar(APIFicticia(versao_exemplo).fonte(), RECORTE["QA-RECORTE-01"])

    def test_aceita_recorte_da_api_em_utc(self):
        em_utc = deepcopy(EXEMPLO)
        em_utc["recorte"].update(inicio="2026-12-11T04:00:00Z", fim="2026-12-13T04:00:00Z",
                                 corte="2026-12-13T04:00:00Z")
        self.assertEqual(dsh.consultar(APIFicticia(lambda _: em_utc).fonte(), GERAL).protocolos_distintos, 4)

    def test_previa_da_api_registra_origem_e_envio_pendente(self):
        estado = {}
        ind = dsh.consultar(APIFicticia(versao_exemplo).fonte(), GERAL)
        previa = dsh.solicitar_minuta(estado, GESTOR_API.id, GERAL, ind, simulacao=False)
        self.assertFalse(previa.simulacao)
        self.assertEqual(previa.versao_dados, "API09-FICTICIA/1")
        self.assertEqual(previa.indicadores, ind.model_dump(mode="json"))
        self.assertIn("API09", previa.origem)
        self.assertIn("Confira os dados antes de enviar", previa.situacao_envio)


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
        for issue in ("não enviada", "#28"):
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

    def test_gestor_real_sem_sessao_nao_consulta_nem_simula(self):
        real = Usuario("G-1", "Gestor", Perfil.GESTOR, "api")
        api = APIFicticia(versao_exemplo)
        with mock.patch.object(dsh, "ClienteAPI", api.cliente):
            app = self.abrir(usuario=real)
        self.assertFalse(app.exception)
        self.assertIn("sessão válida de gestor", " ".join(item.value for item in app.warning))
        self.assertNotIn("Simulação local", self.texto(app))
        self.assertEqual(len(app.dataframe), 0)
        self.assertEqual(len(app.metric), 0)
        self.assertTrue(self.botao_minuta(app).disabled)
        self.assertEqual(api.pedidos, [])

    # --- Gestor autenticado na API09 (payloads ficticios) ---------------------------------------

    def abrir_api(self):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_function(roteiro_dashboard, default_timeout=30)
        app.session_state["usuario"] = GESTOR_API
        app.session_state[CHAVE_SESSAO_API] = SessaoAPI(TOKEN, URL_API, GESTOR_API.id)
        app.session_state["_config"] = UISettings(app_env="local", api_url=URL_API, api_timeout=1)
        return app.run()

    def test_api09_alimenta_painel_e_previa_congela_o_que_estava_na_tela(self):
        from ui.tela_dashboard import CHAVE_PERIODO

        api = APIFicticia(versao_exemplo)
        with mock.patch.object(dsh, "ClienteAPI", api.cliente):
            app = self.abrir_api()
            self.assertFalse(app.exception)
            # Periodo padrao recente (Cuiaba); a resposta ficticia de 11-12/12 e de outro recorte.
            primeiro, ultimo = app.date_input(key=CHAVE_PERIODO).value
            self.assertEqual((ultimo - primeiro).days, 6)
            self.assertEqual(parse_qs(urlsplit(api.pedidos[0].full_url).query)["inicio"],
                             [datetime.combine(primeiro, time.min, dsh.FUSO_CUIABA).isoformat()])
            self.assertIn("outro recorte", self.texto(app))
            self.assertEqual(len(app.metric), 0)
            self.assertTrue(self.botao_minuta(app).disabled)

            app = self.filtrar(app, periodo=(date(2026, 12, 11), date(2026, 12, 12)))
            self.assertEqual(len(api.pedidos), 2)  # uma consulta por execucao, inclusive para os graficos
            texto = self.texto(app)
            for trecho in ("Origem dos dados: API09", "Versão dos dados: API09-FICTICIA/2",
                           "Unidade: minutos (mediana)", "Corte: 13/12/2026 00:00 (exclusivo)"):
                self.assertIn(trecho, texto)
            self.assertNotIn("Simulação local", texto)
            self.assertEqual([item.value for item in app.metric], ["4", "2", "50%", "66,67%"])
            self.assertEqual((len(self.graficos(app)), len(app.dataframe)), (5, 5))
            self.assertFalse(self.botao_minuta(app).disabled)

            # O rerun do clique consulta de novo e a API responde outra versao; a previa guarda a exibida.
            self.botao_minuta(app).click().run()
            self.assertEqual(len(api.pedidos), 3)
            previa, = app.session_state[dsh.CHAVE_SOLICITACOES]
            self.assertEqual(previa.versao_dados, "API09-FICTICIA/2")
            self.assertEqual(previa.indicadores,
                             IndicadoresV1.model_validate(versao_exemplo(2)).model_dump(mode="json"))
            self.assertEqual(previa.filtros, GERAL.como_dict())
            self.assertFalse(previa.simulacao)
            texto = self.texto(app)
            for trecho in ("Versão dos dados: API09-FICTICIA/3", "Prévia nº 1 · DADOS DA API09",
                           "Origem dos dados: API09 (GET /api/v1/indicadores)", "Confira os dados antes de enviar"):
                self.assertIn(trecho, texto)

            app = self.filtrar(app, "SED10")  # recorte divergente: painel bloqueado, previa preservada
            self.assertIn("outro recorte", self.texto(app))
            self.assertTrue(self.botao_minuta(app).disabled)
            self.assertEqual(app.session_state[dsh.CHAVE_SOLICITACOES], [previa])
            self.assertEqual(parse_qs(urlsplit(api.pedidos[-1].full_url).query)["categoria"], ["SED10"])

    def test_envio_usa_previa_da_api09_e_confirma_o_evento(self):
        api = APIFicticia(versao_exemplo)
        carregar = api.abrir
        enviados = []

        def abrir(pedido, timeout):
            if pedido.get_method() == "POST":
                self.assertEqual(urlsplit(pedido.full_url).path, "/api/v1/workflows/gerencial/solicitacoes")
                self.assertEqual(pedido.get_header("Authorization"), f"Bearer {TOKEN.get_secret_value()}")
                enviados.append(json.loads(pedido.data))
                resposta = io.BytesIO(b'{"evento_id": 123, "relatorio_id": "REL-WF-123", "repetida": false}')
                resposta.status = 202
                return resposta
            return carregar(pedido, timeout)

        with mock.patch.object(api, "abrir", abrir), mock.patch.object(dsh, "ClienteAPI", api.cliente):
            app = self.filtrar(self.abrir_api(), periodo=(date(2026, 12, 11), date(2026, 12, 12)))
            self.botao_minuta(app).click().run()
            previa, = app.session_state[dsh.CHAVE_SOLICITACOES]
            app = self.filtrar(app, "SED10")
            app.button(key="edu-enviar-1").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(enviados, [{
                "recorte": previa.indicadores["recorte"],
                "versao_dados": previa.versao_dados,
                "chave_idempotencia": previa.chave_envio,
            }])
            self.assertIn("REL-WF-123", self.texto(app))
            self.assertEqual(app.session_state[dsh.CHAVE_SOLICITACOES], [previa])

    def test_409_da_api09_informa_processamento_sem_valores(self):
        api = APIFicticia(lambda _: erro_http(409))
        with mock.patch.object(dsh, "ClienteAPI", api.cliente):
            app = self.abrir_api()
        self.assertFalse(app.exception)
        self.assertIn("não consegue calcular", " ".join(item.value for item in app.warning))
        self.assertEqual((len(app.metric), len(app.dataframe), len(self.graficos(app))), (0, 0, 0))
        self.assertTrue(self.botao_minuta(app).disabled)

    def test_falha_http_ou_retorno_invalido_da_api09_bloqueia_minuta(self):
        invalido = deepcopy(EXEMPLO)
        invalido["protocolos_distintos"] = 5
        for nome, resposta, trecho in (("403", erro_http(403), "não autorizado"),
                                       ("inválido", invalido, "contrato")):
            with self.subTest(caso=nome):
                api = APIFicticia(lambda _, r=resposta: r)
                with mock.patch.object(dsh, "ClienteAPI", api.cliente):
                    app = self.abrir_api()
                self.assertFalse(app.exception)
                self.assertIn(trecho, " ".join(item.value for item in app.error))
                self.assertEqual(len(app.metric), 0)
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
        self.assertIn("Origem dos dados: fictícia (QA-IND-01", texto)
        self.assertIn("Simulação local · não enviada", texto)
        self.assertFalse(any(item.label == "Enviar para gerar minuta" for item in app.button))
        self.assertTrue(primeira.simulacao and segunda.simulacao)  # UI07 em demo continua recebendo as previas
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
