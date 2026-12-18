"""Regressões da consulta externa usando HTML e HTTP de teste."""

import asyncio
from datetime import date
from types import SimpleNamespace
import unittest
from unittest import mock

import httpx
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.contracts.v1.enums import Perfil
from app.contracts.v1.portal_seduc import PublicacaoSeduc, URL_EDITAIS_SEDUC
from app.main import create_app
from app.operational.dependencies import actor
from app.services import portal_seduc

PAGINA = """<!doctype html><html><body>
<p>11/11/2026 -&nbsp;<a href="/documents/d/seduc/edital-ceae">Edital 021/2026 – CEAE</a></p>
<p><strong>18/11/2026</strong> - <a href="/documents/d/seduc/retificacao-ceae">
Retificação do <strong>Edital 021/2026</strong> – CEAE</a></p>
<p><a href="https://formularios.example/ceae">Formulário de inscrição</a></p>
<template><p>19/11/2026 - <a href="/documents/d/seduc/modelo">Edital de modelo</a></p></template>
</body></html>"""
PAGINA_COM_SECOES = """<div class="journal-content-article ">
<div><p><strong><span>Processo Seletivo EE Agrícola Jaraguá - 2027</span></strong></p></div>
<hr>
<p>21/07/2026 -&nbsp;<a href="/documents/d/seduc/edital-jaragua">Edital 01-2026 EE Agrícola Jaraguá</a></p>
<p><a href="https://formularios.example/inscricao">Formulário de inscrições</a></p>
<div><p><strong>Processo Seletivo EE Agrícola Terra Nova - 2028</strong></p></div>
<hr>
<p>22/07/2026 -&nbsp;<a href="/documents/d/seduc/edital-terra-nova">Edital 01-2026 EE Agrícola Terra Nova</a></p>
</div>
<div class="journal-content-article">
<p>23/07/2026 -&nbsp;<a href="/documents/d/seduc/edital-matricula">Edital de matrícula</a></p>
</div>"""
ROTA = "/api/v1/assistente/editais"


class LinksEditaisTests(unittest.TestCase):
    def test_restringe_links_ao_repositorio_publico_de_documentos(self):
        for link in (
            "http://www3.seduc.mt.gov.br/documents/d/seduc/edital",
            "https://www3.seduc.mt.gov.br.example/documents/d/seduc/edital",
            "https://publicacoes.example/documents/d/seduc/edital",
            "https://www3.seduc.mt.gov.br/inicio",
            "https://www3.seduc.mt.gov.br/documents/d/seduc/edital?retorno=1",
            "https://usuario@www3.seduc.mt.gov.br/documents/d/seduc/edital",
            "/documents/d/seduc/..",
            "//publicacoes.example/edital",
            "data:text/plain,edital",
        ):
            with self.subTest(link=link), self.assertRaises(ValidationError):
                PublicacaoSeduc(titulo="Edital fictício", link=link)

    def test_extrai_a_data_da_listagem_e_localiza_a_retificacao(self):
        parser = portal_seduc._ListaEditaisHTML()
        parser.feed(PAGINA)
        parser.close()
        hoje = date(2026, 11, 18)
        encontrados = portal_seduc._selecionar(parser.publicacoes, "Saiu edital de CEAE hoje?", hoje)
        self.assertEqual([r.titulo for r in encontrados], ["Retificação do Edital 021/2026 – CEAE"])
        self.assertEqual(encontrados[0].data_listagem, hoje)
        self.assertEqual(portal_seduc._selecionar(parser.publicacoes, "edital agrícola", hoje), [])
        self.assertEqual(len(parser.publicacoes), 2)

    def test_perguntas_genericas_sobre_lancamentos_retornam_as_publicacoes_mais_recentes(self):
        parser = portal_seduc._ListaEditaisHTML()
        parser.feed(PAGINA)
        parser.close()
        hoje = date(2026, 11, 18)
        for pergunta in ("Qual o novo edital lançado?", "Quais editais estão disponíveis?",
                         "Qual foi o edital mais recente?", "Quais editais foram divulgados?"):
            with self.subTest(pergunta=pergunta):
                resultado = portal_seduc._selecionar(parser.publicacoes, pergunta, hoje)
                self.assertEqual([item.data_listagem for item in resultado], [hoje, date(2026, 11, 11)])

    def test_seleciona_pelo_ano_do_processo_e_mantem_a_data_do_edital(self):
        parser = portal_seduc._ListaEditaisHTML()
        parser.feed(PAGINA_COM_SECOES)
        parser.close()
        hoje = date(2026, 7, 21)
        encontrados = portal_seduc._selecionar(
            parser.publicacoes, "Processo Seletivo EE Agrícola Jaraguá - 2027", hoje,
        )
        self.assertEqual(encontrados, [PublicacaoSeduc(
            titulo="Edital 01-2026 EE Agrícola Jaraguá",
            link="/documents/d/seduc/edital-jaragua",
            data_listagem=hoje,
        )])
        self.assertEqual(
            portal_seduc._selecionar(parser.publicacoes, "Processo Seletivo EE Agrícola Jaraguá 2027 hoje", hoje),
            encontrados,
        )
        for pergunta in ("Processo Seletivo EE Agrícola Jaraguá 2027 ontem", "Edital Terra Nova 2027", "Edital matrícula 2028"):
            with self.subTest(pergunta=pergunta):
                self.assertEqual(portal_seduc._selecionar(parser.publicacoes, pergunta, hoje), [])


class ConsultaPortalTests(unittest.IsolatedAsyncioTestCase):
    def simular_http(self, responder):
        cliente_original = httpx.AsyncClient
        transporte = httpx.MockTransport(responder)
        return mock.patch.object(httpx, "AsyncClient", side_effect=lambda **kwargs: cliente_original(
            transport=transporte, **kwargs,
        ))

    async def test_faz_um_get_fixo_sem_pergunta_ou_credenciais(self):
        requisicoes = []

        def responder(request):
            requisicoes.append(request)
            return httpx.Response(200, headers={"Content-Type": "text/html"},
                                  stream=httpx.ByteStream(PAGINA.encode()))

        portal = portal_seduc.PortalSeduc()
        with self.simular_http(responder):
            primeira, segunda = await asyncio.gather(
                portal.consultar("Edital 21/2026"), portal.consultar("Edital agrícola"),
            )

        self.assertEqual(len(primeira.publicacoes), 2)
        self.assertEqual(segunda.publicacoes, [])
        self.assertEqual(primeira.consultado_em, segunda.consultado_em)
        self.assertEqual(primeira.fonte, URL_EDITAIS_SEDUC)
        self.assertEqual(len(requisicoes), 1)
        request = requisicoes[0]
        self.assertEqual((request.method, str(request.url), request.content), ("GET", URL_EDITAIS_SEDUC, b""))
        for header in ("Authorization", "X-EduOrienta-Evento", "Cookie", "X-EduOrienta-Workflow-Key"):
            self.assertNotIn(header, request.headers)

    async def test_falhas_de_transporte_nao_retornam_publicacoes_nem_seguem_redirecionamento(self):
        for resposta in (
            httpx.Response(302, headers={"Location": "https://publicacoes.example/"}),
            httpx.Response(503),
            httpx.Response(200, headers={"Content-Type": "application/pdf"}, content=b"Edital"),
            httpx.Response(200, headers={"Content-Type": "text/html", "Content-Encoding": "gzip"}, content=b""),
            httpx.Response(200, headers={"Content-Type": "text/html"},
                           stream=httpx.ByteStream(b"x" * (portal_seduc.LIMITE_HTML_BYTES + 1))),
        ):
            with self.subTest(status=resposta.status_code, headers=resposta.headers):
                responder = mock.Mock(return_value=resposta)
                portal = portal_seduc.PortalSeduc()
                with self.simular_http(responder):
                    consulta = await portal.consultar("Edital")
                    await portal.consultar("Novos editais")
                self.assertIsNone(consulta.consultado_em)
                self.assertEqual(consulta.publicacoes, [])
                responder.assert_called_once()


class AutorizacaoPortalTests(unittest.TestCase):
    def test_exige_cidadao_e_recusa_perguntas_individuais_e_campos_extras(self):
        app = create_app()
        pergunta = {"pergunta": "Saiu algum edital novo?"}
        with TestClient(app) as client, mock.patch.object(portal_seduc, "_ler_listagem") as carregar:
            self.assertEqual(client.post(ROTA, json=pergunta).status_code, 401)
            app.dependency_overrides[actor] = lambda: SimpleNamespace(perfis=[Perfil.GESTOR])
            self.assertEqual(client.post(ROTA, json=pergunta).status_code, 403)
            app.dependency_overrides[actor] = lambda: SimpleNamespace(perfis=[Perfil.CIDADAO])
            self.assertEqual(client.post(ROTA, json={"pergunta": "Qual meu protocolo LAB-EDU-0001?"}).status_code, 422)
            self.assertEqual(client.post(ROTA, json={**pergunta, "url": "https://publicacoes.example"}).status_code, 422)
            carregar.assert_not_called()

    def test_endpoint_devolve_fonte_e_publicacao_separadas_do_acervo(self):
        app = create_app()
        app.dependency_overrides[actor] = lambda: SimpleNamespace(perfis=[Perfil.CIDADAO])
        publicacao = PublicacaoSeduc(titulo="Edital de matrícula", link="/documents/d/seduc/edital-matricula")
        with TestClient(app) as client, mock.patch.object(
            portal_seduc, "_ler_listagem", return_value=[portal_seduc._EditalListado(publicacao, "Seção interna")],
        ):
            resposta = client.post(ROTA, json={"pergunta": "Qual o último edital?"})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.json()["fonte"], URL_EDITAIS_SEDUC)
        self.assertEqual(resposta.json()["publicacoes"][0]["link"], publicacao.link)
        self.assertIsNotNone(resposta.json()["consultado_em"])
        self.assertNotIn("fontes", resposta.json())
        self.assertNotIn("secao", resposta.json()["publicacoes"][0])
