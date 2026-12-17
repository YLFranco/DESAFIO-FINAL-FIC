"""Retomada após decisão humana, em execução nova e com o estado persistido."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from sqlalchemy import func, select

from app.contracts.v1.enums import Perfil
from app.operational.audit import TIPO_EVENTO
from app.operational.auth import Actor, autenticar, provisionar
from app.operational.retomada import decisoes_pendentes, retomar
from app.operational.review import ServicoRevisao, fingerprint
from app.persistence.models import EntregaIndividual, Evento, VersaoIndividual
from app.persistence.repository import ConflitoPersistencia, RegistroNaoEncontrado
from tests import test_ia07_workflow_http as http
from tests import test_repository as repositorio

RETOMADAS = "/api/v1/interno/workflows/retomadas"


class TestRetomada(unittest.TestCase):
    def setUp(self):
        self.http = http.TestWorkflowHTTP()
        self.addCleanup(self.http.doCleanups)
        self.http.setUp()
        self.http.iniciar()
        self.dados, self.db = self.http.dados, self.http.dados.db
        evento = self.http.caso.evento(anexos=[self.http.caso.anexar().id]).model_dump(mode="json")
        _, referencia = self.http.postar(http.REGISTRO, evento, pessoa="A")
        status, recibo = self.http.postar(http.EXECUCAO, referencia, chave=http.CHAVE_FICTICIA)
        self.assertEqual(200, status)
        self.minuta = self.dados.repo.obter_minuta(recibo["encaminhamento"]["minuta_id"], 1)

    def revisor(self):
        return ServicoRevisao(self.db, autenticar(self.db, self.dados.tokens["R"]))

    def decidir(self, decisao="solicitar_correcao", minuta=None):
        minuta = minuta or self.minuta
        self.revisor().revisar(minuta.id, minuta.versao, decisao, "JUSTIFICATIVA FICTICIA", fingerprint(minuta),
                               f"decisao-{minuta.versao}", protocolo=minuta.protocolo)

    def buscar(self, chave=http.CHAVE_FICTICIA):
        with urlopen(Request(self.http.base + RETOMADAS, headers={"X-EduOrienta-Workflow-Key": chave}), timeout=5) as r:
            return [e["evento_id"] for e in json.load(r)["eventos"]]

    def contar(self, classe, *filtros):
        with self.db.session() as session:
            return session.scalar(select(func.count()).select_from(classe).where(*filtros))

    def test_decisao_persistida_inicia_execucao_nova_e_confere_a_versao(self):
        self.assertEqual([], self.buscar())
        self.decidir()
        evento_id, = self.buscar()
        antes = self.dados.repo.obter_solicitacao(self.minuta.protocolo)
        status, recibo = self.http.postar(RETOMADAS, {"evento_id": evento_id}, chave=http.CHAVE_FICTICIA)
        self.assertEqual(200, status)
        self.assertEqual({
            "execucao_id": f"RETOMADA-{evento_id}", "evento_id": evento_id, "protocolo": self.minuta.protocolo,
            "artefato_id": self.minuta.id, "versao": 1, "decisao": "solicitar_correcao", "situacao": "em_correcao",
            "versao_vigente": True, "repetida": False}, recibo)
        self.assertEqual([], self.buscar())
        status, repetido = self.http.postar(RETOMADAS, {"evento_id": evento_id}, chave=http.CHAVE_FICTICIA)
        self.assertEqual((200, {**recibo, "repetida": True}), (status, repetido))
        # A retomada confere e registra. Ela não muda o pedido, não cria versão e não entrega.
        self.assertEqual(antes, self.dados.repo.obter_solicitacao(self.minuta.protocolo))
        self.assertEqual((1, 0), (self.contar(VersaoIndividual), self.contar(EntregaIndividual)))
        self.assertEqual(1, self.contar(Evento, Evento.tipo == TIPO_EVENTO))

    def test_decisao_de_versao_ja_substituida_e_sinalizada(self):
        self.decidir()
        self.revisor().editar(self.minuta.id, 1, "TEXTO FICTICIO CORRIGIDO", fingerprint(self.minuta), "edicao",
                              protocolo=self.minuta.protocolo)
        evento_id, = self.buscar()
        recibo = retomar(self.db, evento_id)
        self.assertFalse(recibo.versao_vigente)
        self.assertEqual((1, "aguardando_revisao"), (recibo.versao, recibo.situacao))

    def test_conteudo_divergente_nao_conclui_e_sai_do_disparo_automatico(self):
        self.decidir()
        evento_id, = self.buscar()
        with self.db.transaction() as session:
            linha = session.get(VersaoIndividual, (self.minuta.id, 1))
            original = linha.payload
            linha.payload = {**original, "texto": "ALTERADO FORA DA REVISAO"}
        with patch.dict("os.environ", {"EDUORIENTA_WORKFLOW_TENTATIVAS": "2"}):
            for restantes in ([evento_id], []):
                status, erro = self.http.postar(RETOMADAS, {"evento_id": evento_id}, chave=http.CHAVE_FICTICIA)
                self.assertEqual((409, "VERSAO_DIVERGENTE"), (status, erro["codigo"]))
                self.assertEqual(restantes, self.buscar())
        # Depois de tratar a causa, o mesmo evento pode ser reenviado.
        with self.db.transaction() as session:
            session.get(VersaoIndividual, (self.minuta.id, 1)).payload = original
        self.assertFalse(retomar(self.db, evento_id).repetida)

    def test_credencial_de_servico_e_tipo_de_evento_sao_exigidos(self):
        self.decidir()
        evento_id, = decisoes_pendentes(self.db, tentativas=2, limite=10)
        for credencial in ({"pessoa": "R"}, {"chave": http.CHAVE_FICTICIA + "-outra"}, {}):
            with self.subTest(credencial=credencial):
                self.assertEqual(403, self.http.postar(RETOMADAS, {"evento_id": evento_id}, **credencial)[0])
        self.assertEqual(422, self.http.postar(RETOMADAS, {"evento_id": evento_id, "decisao": "aprovada"},
                                               chave=http.CHAVE_FICTICIA)[0])
        with self.db.session() as session:
            outro = session.scalar(select(Evento.id).where(Evento.tipo != "decisao_humana_individual").limit(1))
        for inexistente in (outro, 999_999):
            self.assertEqual(404, self.http.postar(RETOMADAS, {"evento_id": inexistente}, chave=http.CHAVE_FICTICIA)[0])
            with self.assertRaises(RegistroNaoEncontrado):
                retomar(self.db, inexistente)
        self.assertEqual([evento_id], self.buscar())

    def test_decisao_gerencial_usa_a_serie_do_relatorio(self):
        caso = repositorio.RepositorioTests()
        caso.setUp()
        self.addCleanup(caso.tearDown)
        relatorio = caso.relatorio()
        caso.repo.salvar_relatorio(relatorio)
        provisionar(caso.db, "G", "Pessoa ficticia G", ["gestor"], "DADO-FICTICIO-retomada-2026")
        gestor = Actor("G", "Pessoa ficticia G", frozenset({Perfil.GESTOR}))
        revisao = ServicoRevisao(caso.db, gestor)
        revisao.revisar(relatorio.id, 1, "aprovada", "JUSTIFICATIVA FICTICIA", fingerprint(relatorio), "g1", gerencial=True)
        evento_id, = decisoes_pendentes(caso.db, tentativas=2, limite=10)
        recibo = retomar(caso.db, evento_id)
        self.assertEqual((None, relatorio.id, 1, "aprovada", "aprovada", True),
                         (recibo.protocolo, recibo.artefato_id, recibo.versao, recibo.decisao, recibo.situacao,
                          recibo.versao_vigente))
        # O reenvio relê o banco e mostra a publicação feita depois pela rota humana.
        revisao.liberar(relatorio.id, 1, fingerprint(relatorio), "g2", gerencial=True)
        repetido = retomar(caso.db, evento_id)
        self.assertEqual(("publicada", True), (repetido.situacao, repetido.repetida))

    def test_revisao_de_outra_pessoa_no_evento_e_recusada(self):
        self.decidir()
        evento_id, = self.buscar()
        with self.db.transaction() as session:
            session.get(Evento, evento_id).ator_id = "A"
        with self.assertRaises(ConflitoPersistencia):
            retomar(self.db, evento_id)

    def test_export_inicia_por_agenda_e_transmite_so_a_referencia(self):
        caminho = Path(__file__).resolve().parents[1] / "workflows/n8n/ia08_retomada.json"
        export = json.loads(caminho.read_text(encoding="utf-8"))
        agenda, busca, separa, retoma = export["nodes"]
        self.assertFalse(export["active"])
        self.assertTrue(agenda["type"].endswith("scheduleTrigger"))
        self.assertEqual("eventos", separa["parameters"]["fieldToSplitOut"])
        self.assertTrue(busca["parameters"]["url"].endswith(RETOMADAS))
        self.assertEqual(busca["parameters"]["url"], retoma["parameters"]["url"])
        self.assertEqual([{"name": "evento_id", "value": "={{ $json.evento_id }}"}],
                         retoma["parameters"]["bodyParameters"]["parameters"])
        self.assertFalse(any("wait" in no["type"].lower() for no in export["nodes"]))


if __name__ == "__main__":
    unittest.main()
