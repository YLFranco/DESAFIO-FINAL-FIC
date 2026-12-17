"""Minuta sob demanda e revisão gerencial com banco e API reais, sem modelo externo."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from sqlalchemy import func, select

from app.contracts.v1.enums import Perfil
from app.core.config import Settings
from app.indicators.engine import calcular_painel
from app.indicators.minuta import SolicitarMinuta, gerar_minuta, redigir_minuta
from app.indicators.sqlite import ler_painel
from app.main import create_app
from app.operational.auth import Actor, provisionar
from app.operational.review import ServicoRevisao, fingerprint
from app.persistence.models import EntregaIndividual, Evento, VersaoGerencial
from app.persistence.repository import ConflitoPersistencia, PermissaoPersistencia, RepositorioOperacional
from tests.test_api09 import AGORA, base_qa, preparar_banco, recorte
from tests.test_audit_http import servir


class TestMinutaGerencial(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pasta = Path(tmp.name)
        self.db, self.pedido = preparar_banco(self.pasta / "operacional.db")
        self.addCleanup(self.db.close)
        self.repositorio = RepositorioOperacional(self.db)
        self.gestor = Actor(id="G", nome="Gestor fictício", perfis=frozenset({Perfil.GESTOR}))

    def comando(self, filtro=None, chave="geracao-1"):
        recorte_ = filtro or recorte()
        indicadores = ler_painel(self.db, self.gestor, recorte_, gerados_em=AGORA).indicadores()
        return SolicitarMinuta(recorte=recorte_, versao_dados=indicadores.versao_dados, chave_idempotencia=chave)

    def test_persiste_recorte_e_revisa_sem_alterar_solicitacao_individual(self):
        entrada = self.comando(recorte(categoria="SED10", situacao="recebida"))
        recibo = gerar_minuta(self.db, self.gestor, entrada)
        relatorio = self.repositorio.obter_relatorio(recibo.id, recibo.versao)
        self.assertEqual("aguardando_revisao", relatorio.situacao)
        self.assertEqual(entrada.versao_dados, relatorio.indicadores.versao_dados)
        self.assertEqual(entrada.recorte, relatorio.indicadores.recorte)
        self.assertIn("SED10, situação recebida", relatorio.texto)
        self.assertIn("1 protocolos distintos", relatorio.texto)
        self.assertNotIn(self.pedido.protocolo, relatorio.texto)
        self.assertNotIn(self.pedido.mensagem, relatorio.texto)
        revisao = ServicoRevisao(self.db, self.gestor)
        revisao.revisar(recibo.id, recibo.versao, "aprovada", "Conferência fictícia.",
                        fingerprint(relatorio), "revisao-gerencial", gerencial=True)
        revisao.liberar(recibo.id, recibo.versao, fingerprint(relatorio), "publicacao-gerencial", gerencial=True)
        self.assertEqual(self.pedido, self.repositorio.obter_solicitacao(self.pedido.protocolo))
        self.assertTrue(gerar_minuta(self.db, self.gestor, entrada).repetida)
        with self.db.session() as session:
            self.assertEqual(0, session.scalar(select(func.count()).select_from(EntregaIndividual)))

    def test_reenvio_concorrente_grava_um_relatorio(self):
        entrada = self.comando()
        with ThreadPoolExecutor(max_workers=2) as tarefas:
            recibos = list(tarefas.map(lambda _: gerar_minuta(self.db, self.gestor, entrada), range(2)))
        self.assertEqual(1, len({r.id for r in recibos}))
        self.assertEqual([False, True], sorted(r.repetida for r in recibos))
        with self.db.session() as session:
            self.assertEqual(1, session.scalar(select(func.count()).select_from(VersaoGerencial)))
            self.assertEqual(1, session.scalar(select(func.count()).select_from(Evento)
                                               .where(Evento.tipo == "relatorio_registrado")))
        with self.assertRaises(ConflitoPersistencia):
            gerar_minuta(self.db, self.gestor, self.comando(recorte(categoria="SED10")))

    def test_versao_divergente_e_gestor_forjado_nao_gravam(self):
        entrada = self.comando()
        with self.assertRaises(ConflitoPersistencia):
            gerar_minuta(self.db, self.gestor, entrada.model_copy(update={"versao_dados": "versao-antiga"}))
        with self.assertRaises(PermissaoPersistencia):
            gerar_minuta(self.db, SimpleNamespace(id="A", perfis=self.gestor.perfis), entrada)
        with self.db.session() as session:
            self.assertEqual(0, session.scalar(select(func.count()).select_from(VersaoGerencial)))

    def test_recorte_vazio_registra_as_limitacoes_sem_estimar_dados(self):
        entrada = self.comando(recorte(categoria="SED02"))
        recibo = gerar_minuta(self.db, self.gestor, entrada)
        relatorio = self.repositorio.obter_relatorio(recibo.id, recibo.versao)
        self.assertIn("0 protocolos distintos", relatorio.texto)
        self.assertIn("sem base para cálculo (0/0 protocolos)", relatorio.texto)
        self.assertIn("sem amostra válida", relatorio.texto)

    def test_texto_qa01_reflete_numeros_do_painel(self):
        dados = calcular_painel(base_qa(), recorte(), gerados_em=AGORA).indicadores()
        texto = redigir_minuta(dados)
        self.assertIn(f"{dados.protocolos_distintos} protocolos distintos", texto)
        self.assertIn(f"{dados.taxa_aprovacao_individual.numerador}/{dados.taxa_aprovacao_individual.denominador}", texto)
        self.assertIn(f"{dados.tempo_total.valor} minutos", texto)
        self.assertIn(dados.versao_dados, texto)

    def test_rota_exige_sessao_real_e_autoriza_apenas_gestor(self):
        senha = "DADO-FICTICIO-ia09-2026"
        for identificador, nome, perfil in (("A", "Cidadão fictício", Perfil.CIDADAO),
                                             ("G", self.gestor.nome, Perfil.GESTOR)):
            provisionar(self.db, identificador, nome, [perfil], senha)
        app = create_app(Settings(database_path=self.db.path, private_path=self.pasta / "privado"))
        self.addCleanup(app.state.operational_database.close)
        url = servir(self, app) + "/api/v1"

        def post(rota, payload, token=None):
            cabecalhos = {"Content-Type": "application/json"}
            if token:
                cabecalhos["Authorization"] = "Bearer " + token
            try:
                resposta = urlopen(Request(url + rota, json.dumps(payload).encode(), headers=cabecalhos), timeout=5)
            except HTTPError as erro:
                resposta = erro
            with resposta:
                return resposta.status, json.load(resposta)

        tokens = {u: post("/auth/login", {"usuario_id": u, "senha": senha})[1]["access_token"] for u in ("A", "G")}
        caminho = "/indicadores/minutas"
        corpo = self.comando().model_dump(mode="json")
        self.assertEqual(401, post(caminho, corpo)[0])
        self.assertEqual(403, post(caminho, corpo, tokens["A"])[0])
        self.assertEqual(422, post(caminho, {**corpo, "texto": "Números não verificados"}, tokens["G"])[0])
        status, data = post(caminho, corpo, tokens["G"])
        self.assertEqual(200, status)
        self.assertFalse(data["repetida"])
        self.assertEqual(data["id"], post(caminho, corpo, tokens["G"])[1]["id"])
