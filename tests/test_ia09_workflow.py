"""Minuta gerencial pelo workflow, com sessão real do gestor e a fila de revisão da API07."""

from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from sqlalchemy import func, select

from app.contracts.v1.enums import Perfil
from app.contracts.v1.models import SolicitacaoCriarV1
from app.core.config import Settings
from app.main import create_app
from app.operational.auth import provisionar, sair
from app.persistence.models import VersaoGerencial
from app.persistence.repository import RepositorioOperacional
from tests.test_api09 import preparar_banco, recorte
from tests.test_audit_http import servir

CHAVE_FICTICIA = "chave-local-exclusiva-da-fixture-workflow"
REGISTRO = "/workflows/minutas-gerenciais"
EXECUCAO = "/interno/workflows/minutas-gerenciais"
SENHA = "DADO-FICTICIO-ia09-workflow-2026"


class TestMinutaPeloWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pasta = Path(tmp.name)
        self.db, self.pedido = preparar_banco(self.pasta / "operacional.db")
        self.addCleanup(self.db.close)
        for pessoa, nome, perfil in (("A", "Cidadão fictício", Perfil.CIDADAO), ("G", "Gestor fictício", Perfil.GESTOR)):
            provisionar(self.db, pessoa, nome, [perfil], SENHA)
        self.iniciar()
        self.tokens = {p: self.chamar("/auth/login", {"usuario_id": p, "senha": SENHA})[1]["access_token"] for p in "AG"}

    def iniciar(self, chave=CHAVE_FICTICIA):
        app = create_app(Settings(database_path=self.db.path, private_path=self.pasta / "privado", n8n_chave_api=chave))
        self.addCleanup(app.state.operational_database.close)
        self.url = servir(self, app) + "/api/v1"

    def chamar(self, rota, dados=None, *, pessoa=None, chave=None):
        cabecalhos = {"Content-Type": "application/json"}
        if pessoa is not None:
            cabecalhos["Authorization"] = "Bearer " + self.tokens[pessoa]
        if chave is not None:
            cabecalhos["X-EduOrienta-Workflow-Key"] = chave
        corpo = None if dados is None else json.dumps(dados).encode()
        try:
            resposta = urlopen(Request(self.url + rota, corpo, headers=cabecalhos), timeout=10)
        except HTTPError as erro:
            resposta = erro
        with resposta:
            return resposta.status, json.load(resposta)

    def comando(self, chave="painel-1", **filtro):
        """O mesmo caminho da tela: a versão vem do painel consultado pela sessão do gestor."""
        corpo = recorte(**filtro).model_dump(mode="json")
        consulta = "&".join(f"{k}={str(corpo[k]).replace('+', '%2B')}" for k in ("inicio", "fim", "corte", "fuso"))
        status, painel = self.chamar("/indicadores?" + consulta, pessoa="G")
        self.assertEqual(200, status)
        return {"recorte": corpo, "versao_dados": painel["versao_dados"], "chave_idempotencia": chave}

    def relatorios(self):
        with self.db.session() as session:
            return session.scalar(select(func.count()).select_from(VersaoGerencial))

    def test_solicitacao_do_gestor_chega_a_fila_com_a_versao_do_painel(self):
        comando = self.comando()
        status, referencia = self.chamar(REGISTRO, comando, pessoa="G")
        self.assertEqual((202, {"execucao_id"}), (status, set(referencia)))
        self.assertEqual((202, referencia), self.chamar(REGISTRO, comando, pessoa="G"))
        self.assertEqual(0, self.relatorios())
        status, recibo = self.chamar(EXECUCAO, referencia, chave=CHAVE_FICTICIA)
        self.assertEqual((200, referencia["execucao_id"]), (status, recibo["execucao_id"]))
        minuta = recibo["minuta"]
        self.assertEqual((1, comando["versao_dados"], False),
                         (minuta["versao"], minuta["versao_dados"], minuta["repetida"]))
        status, fila = self.chamar(f"/revisoes/gerencial/{minuta['id']}/{minuta['versao']}", pessoa="G")
        self.assertEqual(200, status)
        artefato = fila["artefato"]
        self.assertEqual(("aguardando_revisao", None), (artefato["situacao"], artefato["revisao"]))
        self.assertEqual(comando["versao_dados"], artefato["indicadores"]["versao_dados"])
        self.assertEqual(recorte(), type(recorte()).model_validate(artefato["indicadores"]["recorte"]))
        self.assertIn(comando["versao_dados"], artefato["texto"])
        status, repetido = self.chamar(EXECUCAO, referencia, chave=CHAVE_FICTICIA)
        self.assertEqual((200, {**minuta, "repetida": True}), (status, repetido["minuta"]))
        self.assertEqual(1, self.relatorios())
        self.assertEqual(self.pedido, RepositorioOperacional(self.db).obter_solicitacao(self.pedido.protocolo))

    def test_registro_exige_gestor_e_execucao_exige_credencial_de_servico(self):
        comando = self.comando()
        self.assertEqual(401, self.chamar(REGISTRO, comando)[0])
        self.assertEqual(401, self.chamar(REGISTRO, comando, chave=CHAVE_FICTICIA)[0])
        self.assertEqual(403, self.chamar(REGISTRO, comando, pessoa="A")[0])
        self.assertEqual(422, self.chamar(REGISTRO, {**comando, "texto": "Número não verificado"}, pessoa="G")[0])
        _, referencia = self.chamar(REGISTRO, comando, pessoa="G")
        self.assertEqual(403, self.chamar(EXECUCAO, referencia, pessoa="G")[0])
        self.assertEqual(403, self.chamar(EXECUCAO, referencia, chave=CHAVE_FICTICIA + "-outra")[0])
        self.assertEqual(422, self.chamar(EXECUCAO, {**referencia, "ator_id": "G"}, chave=CHAVE_FICTICIA)[0])
        inexistente = {"execucao_id": "00000000-0000-4000-8000-000000000000"}
        self.assertEqual(404, self.chamar(EXECUCAO, inexistente, chave=CHAVE_FICTICIA)[0])
        self.assertEqual(0, self.relatorios())

    def test_logout_antes_da_execucao_bloqueia_a_geracao(self):
        _, referencia = self.chamar(REGISTRO, self.comando(), pessoa="G")
        sair(self.db, self.tokens["G"])
        self.assertEqual(401, self.chamar(EXECUCAO, referencia, chave=CHAVE_FICTICIA)[0])
        self.assertEqual(0, self.relatorios())

    def test_versao_do_painel_e_conferida_no_registro_e_na_execucao(self):
        comando = self.comando()
        status, erro = self.chamar(REGISTRO, {**comando, "versao_dados": "versao-antiga"}, pessoa="G")
        self.assertEqual((409, "VERSAO_DIVERGENTE"), (status, erro["codigo"]))
        _, referencia = self.chamar(REGISTRO, comando, pessoa="G")
        with patch("app.persistence.repository.agora", return_value=datetime.fromisoformat("2026-12-12T20:00:00-04:00")):
            RepositorioOperacional(self.db, registrar_recebimentos=True).criar_solicitacao(SolicitacaoCriarV1(
                titular_id="A", solicitante_id="A", vinculo="estudante_maior", mensagem="MENSAGEM FICTÍCIA",
                categoria="SED10", ano_letivo=2027, chave_idempotencia="K2"))
        status, erro = self.chamar(EXECUCAO, referencia, chave=CHAVE_FICTICIA)
        self.assertEqual((409, "VERSAO_DIVERGENTE"), (status, erro["codigo"]))
        self.assertEqual(0, self.relatorios())

    def test_chave_de_servico_ausente_desabilita_so_o_workflow(self):
        comando = self.comando()
        self.iniciar(chave=None)
        self.assertEqual(503, self.chamar(REGISTRO, comando, pessoa="G")[0])
        self.assertEqual(200, self.chamar("/indicadores/minutas", comando, pessoa="G")[0])

    def test_export_transmite_apenas_a_referencia_com_credenciais_distintas(self):
        caminho = Path(__file__).resolve().parents[1] / "workflows/n8n/ia09_minuta_gerencial.json"
        export = json.loads(caminho.read_text(encoding="utf-8"))
        entrada, geracao = export["nodes"]
        self.assertFalse(export["active"])
        self.assertEqual("headerAuth", entrada["parameters"]["authentication"])
        self.assertNotEqual(entrada["credentials"], geracao["credentials"])
        self.assertTrue(geracao["parameters"]["url"].endswith("/api/v1" + EXECUCAO))
        self.assertEqual([{"name": "execucao_id", "value": "={{ $json.body.execucao_id }}"}],
                         geracao["parameters"]["bodyParameters"]["parameters"])


if __name__ == "__main__":
    unittest.main()
