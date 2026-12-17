"""Rotas reais em servidor isolado; dependência de identidade simulada no teste."""

from datetime import date, datetime
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fastapi import FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.contracts.v1.enums import Categoria, Perfil, Situacao
from app.core.errors import http_error_handler, request_validation_handler
from app.indicators.router import build_indicators_router
from app.persistence.database import Database
from app.persistence.repository import RepositorioOperacional
from app.contracts.v1.models import SolicitacaoCriarV1
from tests.test_api09 import preparar_banco
import uvicorn


def create_test_app(caminho=None):
    # Exclusivo do processo de teste, nunca importado por app/main.py.
    app = FastAPI()
    db = Database(Path(caminho or os.environ["API09_TEST_DB"]))
    app.state.test_database = db

    def identidade(x_test_actor: str | None = Header(default=None)):
        if x_test_actor not in {"A", "G", "R"}:
            raise HTTPException(401)
        perfil = {"A": Perfil.CIDADAO, "G": Perfil.GESTOR, "R": Perfil.REVISOR_INDIVIDUAL}[x_test_actor]
        return SimpleNamespace(id=x_test_actor, perfis=frozenset({perfil}))

    app.add_exception_handler(StarletteHTTPException, http_error_handler)
    app.add_exception_handler(RequestValidationError, request_validation_handler)
    app.include_router(build_indicators_router(identidade, lambda: db))
    return app


class Api09HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporario = tempfile.TemporaryDirectory()
        caminho = Path(cls.temporario.name) / "api09.sqlite3"
        db, _ = preparar_banco(caminho)
        # Um registro legado fora da coorte principal: não presumir receipt.
        with patch("app.persistence.repository.agora", return_value=datetime.fromisoformat("2025-03-01T08:00:00-04:00")):
            RepositorioOperacional(db).criar_solicitacao(SolicitacaoCriarV1(
                titular_id="A", solicitante_id="A", vinculo="estudante_maior", mensagem="LEGADO FICTÍCIO",
                categoria="SED09", ano_letivo=None, chave_idempotencia="LEGADO"))
        db.close()
        cls.listener = socket.socket()
        cls.listener.bind(("127.0.0.1", 0))
        cls.listener.listen(128)
        porta = cls.listener.getsockname()[1]
        cls.url = f"http://127.0.0.1:{porta}"
        cls.app = create_test_app(caminho)
        cls.servidor = uvicorn.Server(uvicorn.Config(cls.app, log_level="critical", lifespan="off"))
        cls.thread = Thread(target=lambda: cls.servidor.run(sockets=[cls.listener]), daemon=True)
        cls.thread.start()
        for _ in range(150):
            try:
                with urlopen(cls.url + "/openapi.json", timeout=0.2):
                    return
            except (URLError, TimeoutError):
                if not cls.thread.is_alive():
                    break
                time.sleep(0.05)
        cls.servidor.should_exit = True
        cls.thread.join(timeout=5)
        cls.app.state.test_database.close()
        cls.listener.close()
        raise RuntimeError("Servidor HTTP de indicadores nao iniciou.")

    @classmethod
    def tearDownClass(cls):
        cls.servidor.should_exit = True
        cls.thread.join(timeout=5)
        if cls.thread.is_alive():
            raise RuntimeError("Servidor HTTP de teste nao encerrou.")
        cls.app.state.test_database.close()
        cls.listener.close()
        cls.temporario.cleanup()

    def request(self, path="", ator="G", method="GET", **filtros):
        parametros = dict(inicio="2026-12-11T00:00:00-04:00", fim="2026-12-13T00:00:00-04:00",
                          corte="2026-12-13T00:00:00-04:00")
        parametros.update(filtros)
        headers = {"X-Test-Actor": ator} if ator else {}
        req = Request(self.url + "/api/v1/indicadores" + path + "?" + urlencode(parametros), headers=headers, method=method)
        try:
            resposta = urlopen(req, timeout=5)
        except HTTPError as erro:
            resposta = erro
        with resposta:
            return resposta.status, json.loads(resposta.read()), resposta.headers

    def test_apenas_gestor_acessa_ambas_visoes(self):
        for caminho in ("", "/visoes"):
            for ator, esperado in ((None, 401), ("A", 403), ("R", 403), ("G", 200)):
                with self.subTest(caminho=caminho, ator=ator):
                    status, dados, headers = self.request(caminho, ator)
                    self.assertEqual(status, esperado)
                    self.assertNotIn("MENSAGEM PRIVADA", json.dumps(dados))
                    if status == 200:
                        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_rotas_somente_get_e_intervalos_invalidos(self):
        self.assertEqual(self.request(method="POST")[0], 405)
        self.assertEqual(self.request(inicio="2026-12-11T00:00:00")[0], 422)
        self.assertEqual(self.request(fim="2026-12-10T00:00:00-04:00")[0], 422)
        self.assertEqual(self.request(categoria="desconhecida")[0], 422)

    def test_filtros_e_cinco_pares_http_congelados(self):
        status, dados, headers = self.request("/visoes", categoria="SED10", situacao="recebida")
        self.assertEqual(status, 200)
        self.assertEqual(dados["indicadores"]["protocolos_distintos"], 1)
        self.assertEqual(len(dados["visoes"]), 5)
        self.assertEqual(headers["X-Indicadores-Versao"], dados["indicadores"]["versao_dados"])
        for visao in dados["visoes"]:
            self.assertEqual(visao["tabela"], visao["grafico"]["data"]["values"])

    def test_historico_incompleto_tem_diagnostico_sem_numeros_inventados(self):
        status, dados, _ = self.request(inicio="2025-03-01T00:00:00-04:00", fim="2025-03-02T00:00:00-04:00",
                                       corte="2025-03-02T00:00:00-04:00", categoria="SED09")
        self.assertEqual(status, 409)
        self.assertEqual(dados["codigo"], "EXTRACAO_INCOMPLETA")
        self.assertIn("recebimentos_nao_instrumentados", dados["mensagem"])
        self.assertNotIn("protocolos_distintos", dados)


class Api09SessaoRealTests(unittest.TestCase):
    def test_login_real_receipts_e_eventos_api07_alimentam_indicadores_montados(self):
        from threading import Thread
        import uvicorn

        from app.core.config import Settings
        from app.main import create_app
        from app.operational.auth import Actor, provisionar
        from app.operational.review import ServicoProcessamento, ServicoRevisao, fingerprint
        from tests import test_repository as support

        c = support.RepositorioTests()
        c.setUp()
        self.addCleanup(c.tearDown)
        senha = "DADO-FICTICIO-indicadores-2026"
        for usuario, perfil in (("A", "cidadao"), ("R", "revisor_individual"), ("G", "gestor")):
            provisionar(c.db, usuario, "Pessoa ficticia " + usuario, [perfil], senha)
        c.repo = RepositorioOperacional(c.db, registrar_recebimentos=True)
        worker = ServicoProcessamento(c.db)
        revisor = ServicoRevisao(c.db, Actor("R", "Pessoa ficticia R", frozenset({Perfil.REVISOR_INDIVIDUAL})))

        def no_instante(hora, funcao, *args, **kwargs):
            instante = datetime.fromisoformat("2026-12-11T" + hora + "-04:00")
            with patch("app.persistence.repository.agora", return_value=instante), patch("app.operational.review.agora", return_value=instante):
                return funcao(*args, **kwargs)

        a = no_instante("08:00:00", c.pedido, "pedido-a", "A")
        no_instante("08:08:00", c.pedido, "pedido-a", "A")
        b = no_instante("08:30:00", c.pedido, "pedido-b", "B")
        d_c = no_instante("09:30:00", c.pedido, "pedido-c", "A", categoria="SED04")
        d = no_instante("10:30:00", c.pedido, "pedido-d", "B", categoria="SED07")

        def transicionar(hora, pedido, destino):
            atual = c.repo.obter_solicitacao(pedido.protocolo)
            return no_instante(hora, worker.transicionar, pedido.protocolo, atual.versao, destino)

        def minuta(hora, pedido, identificador):
            instante = datetime.fromisoformat("2026-12-11T" + hora + "-04:00")
            entrada = c.minuta(pedido, identifier=identificador, criada_em=instante)
            return no_instante(hora, worker.salvar_minuta, entrada)

        def decidir(hora, entrada, decisao):
            return no_instante(hora, revisor.revisar, entrada.id, entrada.versao, decisao,
                               "Conferencia humana ficticia", fingerprint(entrada), "decidir-" + entrada.id,
                               protocolo=entrada.protocolo)

        def entregar(hora, entrada):
            return no_instante(hora, revisor.liberar, entrada.id, entrada.versao,
                               fingerprint(entrada), "entregar-" + entrada.id, protocolo=entrada.protocolo)

        transicionar("08:05:00", a, "em_processamento")
        transicionar("08:15:00", a, "aguardando_complementacao")
        transicionar("08:40:00", b, "em_processamento")
        transicionar("08:45:00", b, "aguardando_complementacao")
        transicionar("09:05:00", a, "em_processamento")
        minuta_a = minuta("09:25:00", a, "MIN-A")
        transicionar("09:35:00", d_c, "em_processamento")
        minuta_c = minuta("09:40:00", d_c, "MIN-C")
        decidir("10:00:00", minuta_c, "reprovada")
        transicionar("10:35:00", d, "em_processamento")
        minuta_d = minuta("10:50:00", d, "MIN-D")
        decidir("11:50:00", minuta_a, "aprovada")
        entregar("12:00:00", minuta_a)
        decidir("12:25:00", minuta_d, "aprovada")
        entregar("12:30:00", minuta_d)

        app = create_app(Settings(database_path=c.db.path, private_path=Path(c.directory.name) / "privado"))
        self.addCleanup(app.state.operational_database.close)
        self.assertIn("/api/v1/indicadores", app.openapi()["paths"])
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        servidor = uvicorn.Server(uvicorn.Config(app, log_level="critical", lifespan="off"))
        thread = Thread(target=lambda: servidor.run(sockets=[listener]), daemon=True)
        thread.start()

        def parar():
            servidor.should_exit = True
            thread.join(timeout=5)
            listener.close()

        self.addCleanup(parar)
        for _ in range(150):
            if servidor.started:
                break
            time.sleep(0.02)
        self.assertTrue(servidor.started)
        base = f"http://127.0.0.1:{listener.getsockname()[1]}/api/v1"

        def chamada(rota, token=None, dados=None):
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = "Bearer " + token
            corpo = json.dumps(dados).encode() if dados is not None else None
            try:
                resposta = urlopen(Request(base + rota, headers=headers, data=corpo), timeout=5)
            except HTTPError as erro:
                resposta = erro
            with resposta:
                return resposta.status, json.loads(resposta.read()), resposta.headers

        tokens = {}
        for usuario in ("A", "R", "G"):
            status, login, _ = chamada("/auth/login", dados={"usuario_id": usuario, "senha": senha})
            self.assertEqual(status, 200)
            tokens[usuario] = login["access_token"]
        filtros = urlencode(dict(inicio="2026-12-11T00:00:00-04:00", fim="2026-12-13T00:00:00-04:00",
                                 corte="2026-12-13T00:00:00-04:00"))
        rota = "/indicadores?" + filtros
        self.assertEqual(chamada(rota)[0], 401)
        for usuario in ("A", "R"):
            self.assertEqual(chamada(rota, tokens[usuario])[0], 403)
            self.assertEqual(chamada("/indicadores/visoes?" + filtros, tokens[usuario])[0], 403)
        status, dados, headers = chamada(rota, tokens["G"])
        self.assertEqual(status, 200)
        self.assertEqual(dados["protocolos_distintos"], 4)
        self.assertEqual(dados["recebimentos_incluindo_reenvio"], 5)
        self.assertEqual(dados["reenvios_idempotentes"], 1)
        self.assertEqual(dados["taxa_pendencia_documental_sed10"]["valor"], 0.5)
        self.assertEqual(dados["taxa_aprovacao_individual"]["valor"], 2 / 3)
        self.assertEqual(dados["tempo_total"]["valor"], 180)
        self.assertEqual(dados["tempo_ativo"]["valor"], 22.5)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["X-Indicadores-Versao"], dados["versao_dados"])
        status, visoes, h_visoes = chamada("/indicadores/visoes?" + filtros, tokens["G"])
        self.assertEqual(status, 200)
        self.assertEqual(len(visoes["visoes"]), 5)
        self.assertEqual(h_visoes["X-Indicadores-Versao"], dados["versao_dados"])
        for campo in dados:
            if campo != "gerados_em":
                self.assertEqual(dados[campo], visoes["indicadores"][campo])
        for visao in visoes["visoes"]:
            self.assertEqual(visao["tabela"], visao["grafico"]["data"]["values"])

        from ui import dashboard
        from ui.conexao import ClienteAPI
        from ui.config import UISettings
        from ui.sessao import entrar_api

        config = UISettings(api_url=base.removesuffix("/api/v1"))
        cliente = ClienteAPI(config.api_url, config.api_timeout)
        estado = {}
        gestor = entrar_api(estado, cliente, "G", senha)
        fonte = dashboard.criar_fonte(config, gestor, estado)
        inicio, ultimo = date(2026, 12, 11), date(2026, 12, 12)
        exibido = dashboard.consultar(fonte, dashboard.Filtros.por_dias(inicio, ultimo))
        self.assertEqual(exibido.model_dump(mode="json", exclude={"gerados_em"}),
                         {campo: valor for campo, valor in dados.items() if campo != "gerados_em"})
        filtrado = dashboard.consultar(
            fonte, dashboard.Filtros.por_dias(inicio, ultimo, Categoria.SED10, Situacao.RESPONDIDA),
        )
        self.assertEqual(filtrado.protocolos_distintos, 1)
        self.assertEqual(filtrado.tempo_total.valor, 240)
        transicao = date(2018, 11, 4)  # meia-noite na transição do horário de verão em Cuiabá
        historico = dashboard.consultar(fonte, dashboard.Filtros.por_dias(transicao, transicao))
        self.assertEqual(historico.recorte.inicio, datetime.fromisoformat("2018-11-04T04:00:00+00:00"))
        self.assertEqual(historico.protocolos_distintos, 0)


if __name__ == "__main__":
    unittest.main()
