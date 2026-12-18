"""IA04 com instância real do ChromaDB. Todas as fontes são fictícias e sem validade."""

import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as aguardar_tarefas
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from shutil import copyfile, copytree
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.contracts.v1.enums import Categoria, EstadoFonte
from app.contracts.v1.models import FonteV1, RespostaRAGV1
from app.services.indice import embeddings
from app.services.indice.chunking import SOBREPOSICAO, TAMANHO, de_extracao, dividir
from app.services.indice.embeddings import EmbeddingOpenAI, EmbeddingSimulado, ErroEmbedding
from app.services.indice.indice import IndiceAcervo
from app.services.indice.modelos import (DocumentoFonte, ErroAutorizacao, ErroIndice, FonteAutorizada,
                                         IndiceDesatualizado, IndiceIndisponivel, PaginaFonte)
from app.services.indice.revogacoes import trava
from scripts import extrair_acervo_pdf as extracao
from scripts import indexar_acervo as cli
from tests.test_ia02_regressoes import CAMPOS, acervo_sintetico, gravar_csv

RAIZ = Path(__file__).resolve().parents[1]
TEXTO = "Art. 1º Para este teste, o marcador QA-COR é ALFA.\nArt. 2º O prazo fictício termina no dia TESTE."
DECISAO = ("Curador sintético", "Somente teste")


def fonte(i="F90", texto=TEXTO, *, versao="v1", ano=2027, servicos=("SED10",), titulo=None):
    return FonteAutorizada(
        id=i, titulo=titulo or f"Fonte {i} — DADO FICTÍCIO", orgao="Órgão fictício", versao=versao,
        sha256=hashlib.sha256(texto.encode()).hexdigest(), servicos=frozenset(map(Categoria, servicos)),
        ano_letivo=ano, url="https://example.org/fonte", data_acesso=date(2026, 12, 11))


def documento(f, texto=TEXTO, **mudancas):
    paginas = [PaginaFonte(numero=n, texto=t) for n, t in enumerate(texto.split("\f"), 1)]
    return DocumentoFonte(**{"fonte_id": f.id, "versao": f.versao, "sha256": f.sha256, "versao_extracao": 3,
                             "paginas": paginas, **mudancas})


class PoliticaFicticia:
    natureza = "ficticio"

    def __init__(self, *fontes):
        self.fontes = {f.id: f for f in fontes}
        self.falha = None

    def vigentes(self):
        if self.falha:
            raise self.falha
        return dict(self.fontes)


class ProvedorContado(EmbeddingSimulado):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.chamadas = 0
        self.falhar_em = None

    def gerar(self, textos, **kwargs):
        self.chamadas += 1
        if self.chamadas == self.falhar_em:
            raise ErroEmbedding("falha simulada")
        return super().gerar(textos, **kwargs)


class BaseIndice(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name) / "indice"
        self.provedor = ProvedorContado()

    def abrir(self, politica, **kw):
        indice = IndiceAcervo(self.pasta, kw.pop("provedor", self.provedor), politica, **kw)
        self.addCleanup(indice.fechar)
        return indice

    @staticmethod
    def registros(indice):
        d = indice._colecao().get(include=["documents", "metadatas"])
        return {i: (t, m) for i, t, m in zip(d["ids"], d["documents"], d["metadatas"])}

    def buscar(self, indice, consulta="marcador QA-COR", servico="SED10", ano=2027, k=20):
        return indice.buscar(consulta, servico=servico, ano_letivo=ano, top_k=k)

    def ids_fontes(self, *args, **kw):
        return {r.fonte.id for r in self.buscar(*args, **kw)}


class TestChunking(unittest.TestCase):
    def trechos(self, texto, **kw):
        return dividir(documento(fonte(texto=texto), texto), **kw)

    def test_artigos_e_paginas_no_localizador(self):
        t = self.trechos("Preâmbulo fictício\nCAPÍTULO I\nDAS REGRAS\nArt. 1º Regra um.\nArt. 2º Regra que\fcontinua aqui."
                         "\nCAPÍTULO II\nDOS PRAZOS\nArt. 3º Regra três.")
        self.assertEqual(["p. 1", "CAPÍTULO I, Art. 1º, p. 1", "CAPÍTULO I, Art. 2º, p. 1–2",
                          "CAPÍTULO II, Art. 3º, p. 2"], [x.localizador for x in t])
        self.assertIn("DAS REGRAS", t[1].texto)
        self.assertEqual("Art. 2º Regra que continua aqui.", t[2].texto)

    def test_citacao_no_inicio_da_linha_nao_vira_secao(self):
        t = self.trechos("Art. 1º Aplica-se o disposto no\nArt. 5º da norma fictícia e no\nart. 6º seguinte.")
        self.assertEqual(["Art. 1º"], [x.secao for x in t])

    def test_tamanho_sobreposicao_e_cobertura(self):
        paragrafos = [f"§ {n} " + " ".join(f"palavra{n}x{i}" for i in range(40)) for n in range(1, 9)]
        longo = "§ 9 " + " ".join(f"longa{i}" for i in range(400))
        texto = "Art. 1º Início fictício.\n" + "\n".join([*paragrafos, longo])
        t = self.trechos(texto)
        self.assertGreater(len(t), 3)
        self.assertTrue(all(len(x.texto) <= TAMANHO for x in t))
        palavras = set(re.findall(r"\w+", texto))
        self.assertEqual(palavras, set(re.findall(r"\w+", "\n".join(x.texto for x in t))))
        for a, b in zip(t, t[1:]):
            primeira = b.texto.split("\n")[0]
            if primeira in a.texto:
                self.assertLessEqual(len(primeira), SOBREPOSICAO)
        self.assertTrue(any(b.texto.split("\n")[0] in a.texto for a, b in zip(t, t[1:])))

    def test_texto_sem_espacos_termina_e_parametros_invalidos(self):
        self.assertEqual("x" * 5000, "".join(x.texto for x in self.trechos("x" * 5000, sobreposicao=0)))
        for tamanho, sobreposicao in ((0, 0), (100, 80), (100, -1)):
            with self.subTest(tamanho=tamanho), self.assertRaises(ValueError):
                self.trechos("a", tamanho=tamanho, sobreposicao=sobreposicao)

    def test_tabela_preserva_linhas_e_incerteza_acompanha_trecho(self):
        f = fonte()
        d = DocumentoFonte(fonte_id=f.id, versao=f.versao, sha256=f.sha256, versao_extracao=3, paginas=[
            PaginaFonte(numero=1, texto="Art. 1º Datas\nEtapa | Dia\nUm | TESTE"),
            PaginaFonte(numero=2, texto="Art. 2º Lido por OCR", requer_confirmacao=True)])
        a, b = dividir(d)
        self.assertIn("Etapa | Dia\nUm | TESTE", a.texto)
        self.assertEqual((False, True), (a.requer_confirmacao, b.requer_confirmacao))


class TestIndiceReal(BaseIndice):
    def test_metadados_e_fonte_v1(self):
        f = fonte(servicos=("SED01", "SED10"))
        indice = self.abrir(PoliticaFicticia(f))
        self.assertEqual("indexada", indice.sincronizar([documento(f)])[0]["acao"])
        registros = self.registros(indice)
        self.assertEqual(2, len(registros))
        for i, (_, m) in registros.items():
            self.assertRegex(i, r"^F90-p001-t000[12]-[0-9a-f]{16}$")
            self.assertEqual((f.id, f.versao, f.sha256, 2027, 1, True, True, False),
                             (m["fonte_id"], m["versao"], m["sha256"], m["ano_letivo"], m["pagina"],
                              m["servico_SED01"], m["servico_SED10"], m["servico_SED02"]))
            self.assertEqual((TAMANHO, SOBREPOSICAO, "simulado-hashing-v1", 256),
                             (m["chunk_tamanho"], m["chunk_sobreposicao"], m["modelo_embedding"], m["dimensao"]))
        r = self.buscar(indice, k=1)[0]
        self.assertIn("ALFA", r.texto)
        self.assertEqual("Art. 1º, p. 1", r.fonte.localizador)
        self.assertEqual(EstadoFonte.APROVADO, r.fonte.estado)
        # O contrato público aceita o resultado sem alteração.
        RespostaRAGV1(resultado="fundamentada", texto="Teste", ano_letivo=2027,
                      fontes=[FonteV1.model_validate_json(r.fonte.model_dump_json())], requer_revisao=False)

    def test_reindexacao_identica_nao_duplica_nem_chama_provedor(self):
        f = fonte()
        indice = self.abrir(PoliticaFicticia(f))
        indice.sincronizar([documento(f)])
        antes, chamadas, versao = self.registros(indice), self.provedor.chamadas, indice.estado()["configuracao"]
        for _ in range(3):
            self.assertEqual("inalterada", indice.sincronizar([documento(f)])[0]["acao"])
        self.assertEqual(antes, self.registros(indice))
        self.assertEqual(chamadas, self.provedor.chamadas)
        self.assertEqual(versao, indice.estado()["configuracao"])

    def test_ids_iguais_em_outro_diretorio(self):
        f = fonte()
        a = self.abrir(PoliticaFicticia(f))
        a.sincronizar([documento(f)])
        ids = set(self.registros(a))
        self.pasta = self.pasta.with_name("outro")
        b = self.abrir(PoliticaFicticia(f))
        b.sincronizar([documento(f)])
        self.assertEqual(ids, set(self.registros(b)))

    def test_textos_iguais_preservam_as_duas_origens(self):
        a, b = fonte("F90"), fonte("F91")
        self.assertEqual(a.sha256, b.sha256)
        indice = self.abrir(PoliticaFicticia(a, b))
        indice.sincronizar([documento(a), documento(b)])
        self.assertEqual(4, len(self.registros(indice)))
        self.assertEqual({"F90", "F91"}, self.ids_fontes(indice))

    def test_trecho_repetido_na_mesma_fonte_mantem_posicoes(self):
        texto = "Art. 1º Igual.\fArt. 1º Igual."
        f = fonte(texto=texto)
        indice = self.abrir(PoliticaFicticia(f))
        indice.sincronizar([documento(f, texto)])
        self.assertEqual({1, 2}, {m["pagina"] for _, m in self.registros(indice).values()})

    def test_nova_versao_substitui_a_anterior(self):
        f = fonte()
        politica = PoliticaFicticia(f)
        indice = self.abrir(politica)
        indice.sincronizar([documento(f)])
        novo = "Art. 1º Para este teste, o marcador QA-COR é BETA."
        g = fonte(texto=novo, versao="v2")
        politica.fontes = {g.id: g}
        # A edição antiga some da busca antes mesmo da sincronização.
        self.assertEqual([], self.buscar(indice))
        with self.assertRaises(ErroAutorizacao):
            indice.sincronizar([documento(f)])
        indice.sincronizar([documento(g, novo)])
        self.assertEqual({"v2"}, {m["versao"] for _, m in self.registros(indice).values()})
        self.assertIn("BETA", self.buscar(indice)[0].texto)

    def test_mudanca_so_de_metadado_atualiza_sem_duplicar(self):
        f = fonte()
        politica = PoliticaFicticia(f)
        indice = self.abrir(politica)
        indice.sincronizar([documento(f)])
        ids = set(self.registros(indice))
        g = fonte(servicos=("SED01", "SED10"))
        politica.fontes = {g.id: g}
        self.assertEqual("atualizada", indice.sincronizar([documento(g)])[0]["acao"])
        self.assertEqual(ids, set(self.registros(indice)))
        self.assertEqual({"F90"}, self.ids_fontes(indice, servico="SED01"))

    def test_filtros_de_servico_e_ciclo(self):
        fontes = [fonte("F90"), fonte("F91", ano=2026), fonte("F92", servicos=("SED01",)), fonte("F93", ano=None)]
        indice = self.abrir(PoliticaFicticia(*fontes))
        indice.sincronizar([documento(f) for f in fontes])
        for servico, ano, esperado in (("SED10", 2027, {"F90", "F93"}), ("SED10", 2026, {"F91", "F93"}),
                                       ("SED01", 2027, {"F92"}), ("SED10", None, {"F93"}), ("SED02", 2027, set()),
                                       ("SED10", 2028, {"F93"})):
            with self.subTest(servico=servico, ano=ano):
                self.assertEqual(esperado, self.ids_fontes(indice, servico=servico, ano=ano))
        self.assertIsNone(next(r for r in self.buscar(indice) if r.fonte.id == "F93").fonte.ano_letivo)
        for args in ({"servico": "NAO_CLASSIFICADA"}, {"servico": "SED99"}, {"ano": 0}, {"ano": True},
                     {"consulta": "  "}, {"k": 0}, {"k": 51}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.buscar(indice, **args)

    def test_configuracao_diferente_exige_reconstrucao(self):
        f = fonte()
        politica = PoliticaFicticia(f)
        self.abrir(politica).sincronizar([documento(f)])
        for kw in ({"provedor": EmbeddingSimulado(dimensao=64)}, {"tamanho": 400, "sobreposicao": 80}):
            with self.subTest(kw=kw):
                outro = self.abrir(politica, **kw)
                with self.assertRaises(IndiceDesatualizado):
                    self.buscar(outro)
                with self.assertRaises(IndiceDesatualizado):
                    outro.sincronizar([documento(f)])
        outro.reconstruir([documento(f)])
        self.assertEqual({"F90"}, self.ids_fontes(outro))

    def test_falha_no_provedor_e_na_gravacao_preservam_versao_anterior(self):
        f = fonte()
        politica = PoliticaFicticia(f)
        indice = self.abrir(politica)
        indice.sincronizar([documento(f)])
        antes = self.registros(indice)
        g = fonte(titulo="Outro título fictício")
        politica.fontes = {g.id: g}
        self.provedor.falhar_em = self.provedor.chamadas + 1
        with self.assertRaises(ErroEmbedding):
            indice.sincronizar([documento(g)])
        self.assertEqual(antes, self.registros(indice))

        novo = TEXTO + "\nArt. 3º Artigo novo."
        with patch.object(type(indice._colecao()), "upsert", side_effect=OSError("disco")):
            with self.assertRaises(OSError):
                indice.sincronizar([documento(g, novo)])
        self.assertEqual(antes, self.registros(indice))
        self.assertEqual(1, len(indice._nomes()))
        indice.sincronizar([documento(g)])
        self.assertEqual(set(antes), set(self.registros(indice)))

    def test_escritas_concorrentes_sao_recusadas(self):
        f = fonte()
        indice = self.abrir(PoliticaFicticia(f))
        with trava(self.pasta / "escrita.lock", aguardar=False), self.assertRaises(ErroIndice):
            indice.sincronizar([documento(f)])
        indice.sincronizar([documento(f)])

    def test_busca_sem_indice_nao_parece_ausencia_de_evidencia(self):
        with self.assertRaises(IndiceIndisponivel):
            self.buscar(self.abrir(PoliticaFicticia(fonte())))


class TestAutorizacao(BaseIndice):
    def preparar(self):
        self.a, self.b = fonte("F90"), fonte("F91")
        self.politica = PoliticaFicticia(self.a, self.b)
        indice = self.abrir(self.politica)
        indice.sincronizar([documento(self.a), documento(self.b)])
        return indice

    def test_fonte_sem_autorizacao_recusa_lote_antes_de_gravar(self):
        a = fonte("F90")
        indice = self.abrir(PoliticaFicticia(a))
        for d in (documento(fonte("F91")), documento(a, sha256="0" * 64), documento(a, versao="v9")):
            with self.subTest(d=d.chave), self.assertRaises(ErroAutorizacao):
                indice.sincronizar([documento(a), d] if d.fonte_id != a.id else [d])
        with self.assertRaises(ErroIndice):
            indice.sincronizar([documento(a), documento(a)])
        self.assertEqual(0, self.provedor.chamadas)
        self.assertFalse(indice.estado()["construido"])

    def test_retirada_na_politica_vale_na_busca_seguinte(self):
        indice = self.preparar()
        historico = self.buscar(indice)[0].fonte.model_dump_json()
        del self.politica.fontes["F90"]
        self.assertEqual({"F91"}, self.ids_fontes(indice))
        self.assertEqual(["F90"], indice.estado()["a_expurgar"])
        self.assertEqual([{"fonte_id": "F90", "acao": "removida", "trechos": 2}], indice.expurgar())
        self.assertEqual({"F91"}, {m["fonte_id"] for _, m in self.registros(indice).values()})
        # O snapshot já entregue em resposta anterior não depende do índice.
        self.assertTrue(FonteV1.model_validate_json(historico).titulo)

    def test_reducao_de_alcance_vale_antes_da_reindexacao(self):
        indice = self.preparar()
        for mudanca in ({"servicos": ("SED01",)}, {"ano": 2026}):
            with self.subTest(mudanca=mudanca):
                self.politica.fontes["F90"] = fonte("F90", **mudanca)
                self.assertEqual({"F91"}, self.ids_fontes(indice))

    def test_revogacao_local_bloqueia_busca_cache_e_reindexacao(self):
        indice = self.preparar()
        escopo = {"servico": "SED10", "ano_letivo": 2027}
        cache = {indice.assinatura_cache(**escopo): "resposta"}
        self.assertIn(indice.assinatura_cache(**escopo), cache)
        self.assertTrue(indice.revogar("F90", *DECISAO))
        self.assertFalse(indice.revogar("F90", *DECISAO))
        self.assertNotIn(indice.assinatura_cache(**escopo), cache)
        self.assertEqual({"F91"}, self.ids_fontes(indice))
        for operacao in (indice.sincronizar, indice.reconstruir):
            with self.assertRaises(ErroAutorizacao):
                operacao([documento(self.a)])
        indice.reconstruir([documento(self.b)])
        self.assertEqual({"F91"}, self.ids_fontes(indice))
        self.assertTrue(indice.restaurar("F90", *DECISAO))
        self.assertEqual({"F91"}, self.ids_fontes(indice))
        indice.sincronizar([documento(self.a), documento(self.b)])
        self.assertEqual({"F90", "F91"}, self.ids_fontes(indice))
        self.assertEqual(["revogada", "restaurada"], [e.acao for e in indice.revogacoes.eventos()])

    def test_edicao_de_metadados_invalida_cache_sem_reindexacao(self):
        indice = self.preparar()
        escopo = {"servico": "SED10", "ano_letivo": 2027}
        anterior = indice.assinatura_cache(**escopo)
        colecao = indice._colecao().id

        self.politica.fontes = dict(reversed(tuple(self.politica.fontes.items())))
        self.assertEqual(anterior, indice.assinatura_cache(**escopo))

        editada = fonte("F90", titulo="Título corrigido — DADO FICTÍCIO")
        self.assertEqual(self.a.chave, editada.chave)
        self.politica.fontes[editada.id] = editada
        self.assertNotEqual(anterior, indice.assinatura_cache(**escopo))
        self.assertEqual(colecao, indice._colecao().id)
        resultado = next(t for t in self.buscar(indice) if t.fonte.id == editada.id)
        self.assertEqual(editada.titulo, resultado.fonte.titulo)

    def test_restaurar_nao_autoriza_fonte_fora_da_politica(self):
        indice = self.preparar()
        indice.revogar("F90", *DECISAO)
        del self.politica.fontes["F90"]
        indice.restaurar("F90", *DECISAO)
        self.assertEqual({"F91"}, self.ids_fontes(indice))

    def test_duvida_na_autorizacao_bloqueia_sem_apagar(self):
        indice = self.preparar()
        antes = self.registros(indice)
        self.politica.falha = ErroAutorizacao("catálogo inconsistente")
        for operacao in (lambda: self.buscar(indice), lambda: indice.sincronizar([]), indice.expurgar,
                         lambda: indice.reconstruir([])):
            with self.assertRaises(ErroAutorizacao):
                operacao()
        self.politica.falha = None
        registro = indice.revogacoes.caminho.read_bytes()
        indice.revogacoes.caminho.write_text("{corrompido", encoding="utf-8")
        with self.assertRaises(ErroAutorizacao):
            self.buscar(indice)
        indice.revogacoes.caminho.write_bytes(registro)
        self.assertEqual(antes, self.registros(indice))

    def test_naturezas_nao_dividem_diretorio_nem_embedding_simulado(self):
        self.preparar()
        operacional = cli.PoliticaIA01()
        with self.assertRaises(ErroIndice):
            self.abrir(operacional)
        with self.assertRaises(ErroIndice):
            self.abrir(operacional, provedor=EmbeddingOpenAI())
        self.pasta = self.pasta.with_name("operacional")
        self.abrir(operacional, provedor=EmbeddingOpenAI()).sincronizar([])
        with self.assertRaises(ErroIndice):
            self.abrir(self.politica)
        with tempfile.TemporaryDirectory() as outro, self.assertRaises(ErroAutorizacao):
            cli.PoliticaIA01(outro)
        with self.assertRaises(ErroAutorizacao):
            cli.PoliticaIA01(natureza="ficticio")

    def test_acervo_real_libera_f03_no_recorte_de_matricula(self):
        """Estado atual da curadoria. Atualizar junto com as decisões da IA01."""
        vigentes = cli.PoliticaIA01().vigentes()
        self.assertEqual({"F03"}, set(vigentes))
        self.assertEqual({"SED10"}, vigentes["F03"].servicos)
        self.assertEqual(2027, vigentes["F03"].ano_letivo)


class TestReconstrucao(BaseIndice):
    def test_equivale_ao_original_e_falha_preserva_indice(self):
        f, g = fonte("F90"), fonte("F91")
        indice = self.abrir(PoliticaFicticia(f, g))
        indice.sincronizar([documento(f), documento(g)])
        antes = self.registros(indice)
        versao = indice.estado()["configuracao"]["versao_indice"]
        self.provedor.falhar_em = self.provedor.chamadas + 2
        with self.assertRaises(ErroEmbedding):
            indice.reconstruir([documento(f), documento(g)])
        self.assertEqual(antes, self.registros(indice))
        indice.reconstruir([documento(f), documento(g)])
        self.assertEqual(antes, self.registros(indice))
        self.assertGreater(indice.estado()["configuracao"]["versao_indice"], versao)
        self.assertEqual({indice._colecao().name}, indice._nomes())

    def test_recupera_perda_total_do_chroma(self):
        f = fonte()
        a = self.abrir(PoliticaFicticia(f))
        a.sincronizar([documento(f)])
        antes = self.registros(a)
        self.pasta = self.pasta.with_name("recuperado")
        b = self.abrir(PoliticaFicticia(f))
        b.reconstruir([documento(f)])
        self.assertEqual(antes, self.registros(b))


PROCESSO = """
import json, os, sys
from tests.test_ia04_indice import *
f, g = fonte("F90"), fonte("F91")
i = IndiceAcervo(sys.argv[1], EmbeddingSimulado(), PoliticaFicticia(f, g))
acao = sys.argv[2]
if acao == "indexar": i.sincronizar([documento(f), documento(g)])
if acao == "revogar": i.revogar("F90", "Curador", "Teste"); i.expurgar()
if acao == "reconstruir": i.reconstruir([documento(g)])
r = i.buscar("marcador QA-COR", servico="SED10", ano_letivo=2027, top_k=20)
print(json.dumps(sorted(x.trecho_id for x in r)), flush=True)
os._exit(0)  # encerramento abrupto, sem fechar o cliente
"""


class TestPersistencia(BaseIndice):
    def processo(self, acao):
        r = subprocess.run([sys.executable, "-c", PROCESSO, str(self.pasta), acao], cwd=RAIZ, text=True,
                           capture_output=True, timeout=120)
        self.assertEqual(0, r.returncode, r.stderr)
        return json.loads(r.stdout.splitlines()[-1])

    def test_sobrevive_a_reinicio_abrupto(self):
        ids = self.processo("indexar")
        self.assertEqual(4, len(ids))
        self.assertEqual(ids, self.processo("ler"))
        self.assertEqual(ids, self.processo("indexar"))
        self.assertEqual(0o700, stat.S_IMODE(self.pasta.stat().st_mode))

    def test_leitor_aberto_percebe_escritas_de_outro_processo(self):
        self.processo("indexar")
        leitor = self.abrir(PoliticaFicticia(fonte("F90"), fonte("F91")))
        self.assertEqual({"F90", "F91"}, self.ids_fontes(leitor))
        self.processo("revogar")
        self.assertEqual({"F91"}, self.ids_fontes(leitor))
        self.processo("reconstruir")
        self.assertEqual({"F91"}, self.ids_fontes(leitor))


# Cada fase roda em um processo próprio. "cair" morre por SIGKILL logo após a operação indicada do ChromaDB,
# sem depender de como o índice organiza a escrita.
QUEDA = r"""
import json, os, signal, sys
from pathlib import Path
from chromadb import Collection
from chromadb.api.client import Client
from tests.test_ia04_indice import *
from app.services.indice import indice as modulo

pasta, acao, ponto = sys.argv[1:]
a = fonte("F90", texto=TEXTO)
b = fonte("F91", titulo="Título antigo" if acao == "preparar" or ponto == "reautorizada" else "Título novo")
retirada = (ponto, acao) in {("expurgo", "cair"), ("expurgo", "recuperar"), ("reautorizada", "cair")}
politica = PoliticaFicticia(a) if retirada else PoliticaFicticia(a, b)
lote = [documento(f) for f in politica.fontes.values()]
indice = IndiceAcervo(pasta, EmbeddingSimulado(), politica)
morrer = lambda: os.kill(os.getpid(), signal.SIGKILL)

def apos(classe, nome, quando=lambda kw: True):
    original = getattr(classe, nome)
    def envolvida(self, *args, **kw):
        resultado = original(self, *args, **kw)
        if quando(kw):
            morrer()
        return resultado
    setattr(classe, nome, envolvida)

def retrato():
    trechos = indice.buscar("marcador QA-COR", servico="SED10", ano_letivo=2027, top_k=50)
    return {"assinatura": indice.assinatura_cache(servico="SED10", ano_letivo=2027),
            "trechos": sorted([t.trecho_id, t.fonte.id, t.fonte.versao] for t in trechos),
            "titulos": sorted(m["titulo"] for m in indice._colecao().get()["metadatas"] if m["fonte_id"] == "F91"),
            "fisicos": sorted(indice._colecao().get()["ids"]), "colecoes": len(indice._nomes())}

if acao == "preparar":
    indice.sincronizar(lote)
    print(json.dumps(retrato()))
elif acao == "cair":
    com_titulo_novo = lambda kw: any(m["titulo"] == "Título novo" for m in kw.get("metadatas") or ())
    if ponto in ("lote", "gravacao"):
        modulo.LOTE = 1 if ponto == "lote" else modulo.LOTE
        apos(Collection, "upsert", com_titulo_novo)
    elif ponto == "publicacao":
        trocar = Path.replace
        def replace(origem, destino):
            trocar(origem, destino)
            if Path(destino).name == "indice_ativo.json":
                morrer()
        Path.replace = replace
    else:
        apos(Collection, "delete")
        apos(Client, "delete_collection")
    indice.expurgar() if retirada else indice.sincronizar(lote)
else:
    aberto = retrato()
    acoes = [[r["acao"] for r in indice.sincronizar(lote)]]
    reparado = retrato()
    acoes.append([r["acao"] for r in indice.sincronizar(lote)])
    print(json.dumps({"aberto": aberto, "acoes": acoes, "reparado": reparado, "repetido": retrato()}))
"""


class TestQuedaDuranteSincronizacao(BaseIndice):
    """ChromaDB real em disco. A queda é um SIGKILL, e a conferência ocorre em outro processo."""

    def processo(self, acao, ponto, codigo=0):
        r = subprocess.run([sys.executable, "-c", QUEDA, str(self.pasta), acao, ponto], cwd=RAIZ, text=True,
                           capture_output=True, timeout=120)
        self.assertEqual(codigo, r.returncode, r.stderr)
        return json.loads(r.stdout.splitlines()[-1]) if codigo == 0 else None

    def cair_e_reabrir(self, ponto):
        self.pasta = self.pasta.with_name(ponto)
        antes = self.processo("preparar", ponto)
        self.processo("cair", ponto, -signal.SIGKILL)
        return antes, self.processo("recuperar", ponto)

    def test_queda_entre_gravacao_e_versao_mantem_geracao_consistente(self):
        for ponto in ("lote", "gravacao", "publicacao"):
            with self.subTest(ponto=ponto):
                antes, r = self.cair_e_reabrir(ponto)
                aberto, reparado = r["aberto"], r["reparado"]
                self.assertEqual(["Título antigo"] * 2, antes["titulos"])
                # A política já mudou nos dois processos. Só a troca da coleção publica os vetores novos.
                publicado = ponto == "publicacao"
                self.assertEqual(["Título novo" if publicado else "Título antigo"] * 2, aberto["titulos"])
                self.assertEqual(publicado, aberto["assinatura"] == reparado["assinatura"])
                self.assertEqual(antes["fisicos"], aberto["fisicos"])
                # Repetir a sincronização repara sem duplicar e sem voltar à assinatura antiga.
                self.assertEqual(["Título novo"] * 2, reparado["titulos"])
                self.assertEqual(antes["fisicos"], reparado["fisicos"])
                self.assertEqual(antes["trechos"], reparado["trechos"])
                self.assertNotEqual(antes["assinatura"], reparado["assinatura"])
                self.assertEqual(1, reparado["colecoes"])
                self.assertEqual(["inalterada"] * 2, r["acoes"][1])
                self.assertEqual(reparado, r["repetido"])

    def test_queda_durante_o_expurgo_conclui_na_sincronizacao_seguinte(self):
        antes, r = self.cair_e_reabrir("expurgo")
        esperados = [i for i in antes["fisicos"] if i.startswith("F90")]
        self.assertEqual({"F90"}, {t[1] for t in r["aberto"]["trechos"]})
        self.assertNotEqual(antes["assinatura"], r["aberto"]["assinatura"])
        self.assertEqual((esperados, 1), (r["reparado"]["fisicos"], r["reparado"]["colecoes"]))
        self.assertEqual(r["reparado"], r["repetido"])

    def test_fonte_autorizada_de_novo_apos_queda_no_expurgo_nao_reutiliza_assinatura(self):
        antes, r = self.cair_e_reabrir("reautorizada")
        aberto, reparado = r["aberto"], r["reparado"]
        self.assertEqual({"F90"}, {t[1] for t in aberto["trechos"]})
        self.assertNotEqual(antes["assinatura"], aberto["assinatura"])
        self.assertEqual((antes["trechos"], 1), (reparado["trechos"], reparado["colecoes"]))
        self.assertNotIn(reparado["assinatura"], (antes["assinatura"], aberto["assinatura"]))
        self.assertEqual(reparado, r["repetido"])


class TestFluxoIA01IA02(BaseIndice):
    """ZIP e PDF fictícios percorrem validador, extração, comprovante, índice e CLI."""

    def cli(self, politica, *args):
        saida, erro = StringIO(), StringIO()
        with redirect_stdout(saida), redirect_stderr(erro):
            codigo = cli.main(["--indice", str(self.pasta), *map(str, args)], politica=politica, provedor=self.provedor)
        return codigo, json.loads(saida.getvalue() or erro.getvalue())

    def test_ponta_a_ponta(self):
        with acervo_sintetico() as (pacote, _, linha):
            acervo = pacote.parent / "acervo"
            politica = cli.PoliticaIA01(acervo, natureza="ficticio")
            codigo, r = self.cli(politica, "sincronizar", pacote)
            self.assertEqual((0, "indexada"), (codigo, r["fontes"][0]["acao"]))
            self.assertEqual("inalterada", self.cli(politica, "sincronizar", pacote)[1]["fontes"][0]["acao"])
            self.assertEqual(0, self.cli(politica, "reconstruir", pacote)[0])
            indice = self.abrir(politica)
            achado, = self.buscar(indice, "fonte institucional de teste")
            self.assertEqual(("F99", "v1", "p. 1", date(2020, 12, 1)), (
                achado.fonte.id, achado.fonte.versao, achado.fonte.localizador, achado.fonte.data_acesso))

            codigo, r = self.cli(politica, "revogar", "F98", "--responsavel", "Curador", "--justificativa", "Teste")
            self.assertEqual(1, codigo)
            codigo, r = self.cli(politica, "revogar", "F99", "--responsavel", "Curador", "--justificativa", "Teste")
            self.assertEqual((0, 1), (codigo, r["removidas"][0]["trechos"]))
            self.assertEqual([], self.cli(politica, "sincronizar", pacote)[1]["fontes"])
            self.assertEqual([], self.buscar(indice, "fonte"))
            self.cli(politica, "restaurar", "F99", "--responsavel", "Curador", "--justificativa", "Teste")
            self.cli(politica, "sincronizar", pacote)
            self.assertEqual(1, len(self.buscar(indice, "fonte")))

            for mudanca in ({"status_autorizacao": "RESTRITO", "responsavel_autorizacao": "",
                             "data_autorizacao": "", "justificativa_autorizacao": ""},
                            {"versao": "PENDENTE"}):
                with self.subTest(mudanca=mudanca):
                    gravar_csv(acervo, "inventario_fontes", CAMPOS, [{**linha, **mudanca}])
                    if "versao" in mudanca:
                        with self.assertRaises(ErroAutorizacao):
                            self.buscar(indice, "fonte")
                    else:
                        self.assertEqual([], self.buscar(indice, "fonte"))

    def test_recuperacao_rejeita_backup_anterior_a_retirada_da_fonte(self):
        with acervo_sintetico() as (pacote, _, _):
            politica = cli.PoliticaIA01(pacote.parent / "acervo", natureza="ficticio")
            self.assertEqual(0, self.cli(politica, "sincronizar", pacote)[0])
            original = self.pasta
            registro = "revogacoes.json"
            comprovante = original.with_name("marco-atual.json")
            codigo, marco = self.cli(politica, "marco-revogacoes")
            self.assertEqual((0, 0), (codigo, marco["total"]))
            comprovante.write_text(json.dumps(marco), encoding="utf-8")
            recuperar = ("recuperar", pacote, "--marco-revogacoes", comprovante)
            self.pasta = original.with_name("copia-anterior")
            self.pasta.mkdir()
            copyfile(original / registro, self.pasta / registro)
            self.assertEqual(0, self.cli(politica, *recuperar)[0])
            achado, = self.buscar(self.abrir(politica), "fonte institucional de teste")
            self.assertEqual(("F99", "v1", "p. 1"), (
                achado.fonte.id, achado.fonte.versao, achado.fonte.localizador))

            self.pasta = original.with_name("backup-antigo")
            copytree(original, self.pasta)

            backup_antigo = self.pasta
            self.pasta = original
            self.assertEqual(0, self.cli(
                politica, "revogar", "F99", "--responsavel", "Curador", "--justificativa", "Teste")[0])
            codigo, marco = self.cli(politica, "marco-revogacoes")
            self.assertEqual((0, 1), (codigo, marco["total"]))
            comprovante.write_text(json.dumps(marco), encoding="utf-8")

            self.pasta = backup_antigo
            chamadas = self.provedor.chamadas
            codigo, erro = self.cli(politica, *recuperar)
            self.assertEqual(1, codigo)
            self.assertIn("diverge do marco externo", erro["erro"])
            self.assertEqual(chamadas, self.provedor.chamadas)

            self.pasta = original.with_name("recuperado")
            self.pasta.mkdir()
            codigo, _ = self.cli(politica, *recuperar)
            self.assertEqual(1, codigo)
            self.assertFalse((self.pasta / "chroma").exists())
            copyfile(original / registro, self.pasta / registro)
            invalido = comprovante.with_suffix(".zip")
            invalido.write_bytes(b"Copia alterada")
            self.assertEqual(1, self.cli(
                politica, "recuperar", invalido, "--marco-revogacoes", comprovante)[0])
            codigo, resultado = self.cli(politica, *recuperar)
            self.assertEqual((0, []), (codigo, resultado["fontes"]))
            self.assertEqual([], self.buscar(self.abrir(politica), "fonte institucional de teste"))
            self.assertEqual(chamadas, self.provedor.chamadas)

    def test_extracao_nao_liberada_ou_de_anexo_e_recusada(self):
        with acervo_sintetico() as (pacote, _, _):
            doc, = extracao.extrair_acervo(pacote)
            inspecao, = extracao.extrair_acervo(pacote, inspecao=True)
            de_extracao(doc)
            for invalido in (inspecao, doc.model_copy(update={"origem": "anexo_particular"}),
                             doc.model_copy(update={"autorizado_ia01": None})):
                with self.assertRaises(ErroAutorizacao):
                    de_extracao(invalido)
            for mudanca in ({"estado": "falha"}, {"hash_preservado": False}, {"versao_extracao": 1}):
                with self.subTest(mudanca=mudanca), self.assertRaises(ErroIndice):
                    de_extracao(doc.model_copy(update=mudanca))
            politica = cli.PoliticaIA01(pacote.parent / "acervo", natureza="ficticio")
            doc._comprovante_ia01 = b"forjado"
            with patch.object(extracao, "extrair_acervo", return_value=[doc]), self.assertRaises(ErroAutorizacao):
                list(cli.documentos_autorizados(pacote, politica.vigentes().values()))


class TestBloqueiosAuditoria(BaseIndice):
    def test_falha_na_publicacao_preserva_colecao_ativa_apos_reabrir(self):
        f = fonte()
        politica = PoliticaFicticia(f)
        indice = self.abrir(politica)
        indice.sincronizar([documento(f)])
        antes = self.registros(indice)
        versao = indice.estado()["configuracao"]["versao_indice"]

        substituir = Path.replace

        def falhar_na_publicacao(origem, destino):
            if Path(destino).name == "indice_ativo.json":
                raise OSError("falha simulada de publicação")
            return substituir(origem, destino)

        with patch.object(Path, "replace", falhar_na_publicacao):
            with self.assertRaisesRegex(OSError, "falha simulada de publicação"):
                indice.reconstruir([documento(f)])
        indice.fechar()

        reaberto = self.abrir(politica)
        self.assertEqual({f.id}, self.ids_fontes(reaberto))
        self.assertEqual(antes, self.registros(reaberto))
        self.assertEqual(versao, reaberto.estado()["configuracao"]["versao_indice"])

    def test_falha_apos_troca_da_referencia_preserva_as_duas_colecoes(self):
        f = fonte()
        politica = PoliticaFicticia(f)
        indice = self.abrir(politica)
        indice.sincronizar([documento(f)])
        anterior = indice._colecao().name
        sincronizar_disco = os.fsync

        def falhar_no_diretorio(descritor):
            if stat.S_ISDIR(os.fstat(descritor).st_mode):
                raise OSError("falha simulada após a troca")
            return sincronizar_disco(descritor)

        with patch.object(os, "fsync", falhar_no_diretorio):
            with self.assertRaisesRegex(OSError, "falha simulada após a troca"):
                indice.reconstruir([documento(f)])
        indice.fechar()

        reaberto = self.abrir(politica)
        self.assertIn(anterior, reaberto._nomes())
        self.assertEqual(2, len(reaberto._nomes()))
        self.assertEqual({f.id}, self.ids_fontes(reaberto))

    def test_candidata_incompleta_nao_e_publicada(self):
        f = fonte()
        indice = self.abrir(PoliticaFicticia(f))
        indice.sincronizar([documento(f)])
        antes = self.registros(indice)
        versao = indice.estado()["configuracao"]["versao_indice"]

        with patch.object(type(indice._colecao()), "upsert", return_value=None):
            with self.assertRaisesRegex(ErroIndice, "candidata está incompleta"):
                indice.reconstruir([documento(f)])
            g = fonte("F91")
            indice.politica.fontes[g.id] = g
            with self.assertRaisesRegex(ErroIndice, "candidata está incompleta"):
                indice.sincronizar([documento(g)])
        self.assertEqual(antes, self.registros(indice))
        self.assertEqual(versao, indice.estado()["configuracao"]["versao_indice"])

    def test_revogacao_entre_fontes_impede_novo_envio(self):
        a, b = fonte("F90"), fonte("F91")
        indice = self.abrir(PoliticaFicticia(a, b))
        gerar = self.provedor.gerar

        def revogar_apos_primeira_chamada(textos, **kwargs):
            vetores = gerar(textos, **kwargs)
            if self.provedor.chamadas == 1:
                indice.revogar(b.id, *DECISAO)
            return vetores

        with patch.object(self.provedor, "gerar", side_effect=revogar_apos_primeira_chamada):
            with self.assertRaises(ErroAutorizacao):
                indice.sincronizar([documento(a), documento(b)])
        self.assertEqual(1, self.provedor.chamadas)
        self.assertEqual({a.id}, {m["fonte_id"] for _, m in self.registros(indice).values()})

    def test_revogacao_entre_tentativas_impede_nova_requisicao(self):
        f = fonte()
        chamadas = []

        def responder(requisicao):
            chamadas.append(requisicao)
            if len(chamadas) == 1:
                return httpx.Response(429)
            return httpx.Response(200, json={"data": [{"index": i, "embedding": [1, 0]}
                                                      for i, _ in enumerate(json.loads(requisicao.content)["input"])]})

        provedor = EmbeddingOpenAI(dimensao=2, transporte=httpx.MockTransport(responder))
        indice = self.abrir(PoliticaFicticia(f), provedor=provedor)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "chave-ficticia"}), patch.object(
                embeddings.time, "sleep", side_effect=lambda _: indice.revogar(f.id, *DECISAO)):
            with self.assertRaises(ErroAutorizacao):
                indice.sincronizar([documento(f)])
        self.assertEqual(1, len(chamadas))
        self.assertEqual(0, indice.estado()["trechos"])

    def test_revogacao_depois_do_embedding_impede_gravacao(self):
        a, b = fonte("F90"), fonte("F91")
        indice = self.abrir(PoliticaFicticia(a, b))
        indice.sincronizar([documento(a)])
        gerar = self.provedor.gerar

        def revogar_apos_embedding(textos, **kwargs):
            vetores = gerar(textos, **kwargs)
            indice.revogar(b.id, *DECISAO)
            return vetores

        with patch.object(self.provedor, "gerar", side_effect=revogar_apos_embedding):
            with self.assertRaises(ErroAutorizacao):
                indice.sincronizar([documento(b)])
        self.assertEqual({a.id}, {m["fonte_id"] for _, m in self.registros(indice).values()})

    def test_restaurar_fonte_nao_reaproveita_embedding_iniciado_antes_da_revogacao(self):
        f = fonte()
        indice = self.abrir(PoliticaFicticia(f))
        gerar = self.provedor.gerar

        def revogar_e_restaurar(textos, **kwargs):
            vetores = gerar(textos, **kwargs)
            indice.revogar(f.id, *DECISAO)
            indice.restaurar(f.id, *DECISAO)
            return vetores

        with patch.object(self.provedor, "gerar", side_effect=revogar_e_restaurar):
            with self.assertRaises(ErroAutorizacao):
                indice.sincronizar([documento(f)])
        self.assertEqual(0, indice.estado()["trechos"])
        self.assertEqual("indexada", indice.sincronizar([documento(f)])[0]["acao"])

    def test_revogacao_apos_gravar_candidata_impede_publicacao(self):
        a, b = fonte("F90"), fonte("F91")
        indice = self.abrir(PoliticaFicticia(a, b))
        indice.sincronizar([documento(a)])
        antes = self.registros(indice)
        versao = indice.estado()["configuracao"]["versao_indice"]
        gravar = indice._gravar

        def revogar_apos_gravacao(colecao, doc, f, **kwargs):
            resultado = gravar(colecao, doc, f, **kwargs)
            if f.id == b.id:
                indice.revogar(b.id, *DECISAO)
            return resultado

        with patch.object(indice, "_gravar", side_effect=revogar_apos_gravacao):
            with self.assertRaises(ErroAutorizacao):
                indice.reconstruir([documento(a), documento(b)])
        self.assertEqual(antes, self.registros(indice))
        self.assertEqual(versao, indice.estado()["configuracao"]["versao_indice"])

    def test_expurgo_com_copia_incompleta_preserva_a_colecao_ativa(self):
        a, b = fonte("F90"), fonte("F91")
        politica = PoliticaFicticia(a, b)
        indice = self.abrir(politica)
        indice.sincronizar([documento(a), documento(b)])
        antes = self.registros(indice)
        politica.fontes = {a.id: a}
        with patch.object(type(indice._colecao()), "upsert", return_value=None):
            with self.assertRaisesRegex(ErroIndice, "candidata está incompleta"):
                indice.expurgar()
        self.assertEqual(antes, self.registros(indice))
        self.assertEqual({a.id}, self.ids_fontes(indice))

    def test_revogacao_antes_de_publicar_a_sincronizacao_descarta_a_candidata(self):
        a, b = fonte("F90"), fonte("F91")
        indice = self.abrir(PoliticaFicticia(a, b))
        indice.sincronizar([documento(a)])
        antes, validar = self.registros(indice), indice._validar_candidata

        def revogar_apos_validar(*args):
            validar(*args)
            indice.revogar(b.id, *DECISAO)

        with patch.object(indice, "_validar_candidata", side_effect=revogar_apos_validar):
            with self.assertRaises(ErroAutorizacao):
                indice.sincronizar([documento(b)])
        self.assertEqual(antes, self.registros(indice))
        self.assertEqual(1, len(indice._nomes()))

    def test_limpeza_nao_apaga_pasta_uuid_estranha_ao_indice(self):
        f = fonte()
        indice = self.abrir(PoliticaFicticia(f))
        indice.sincronizar([documento(f)])
        alheia = self.pasta / "chroma" / str(uuid4())
        alheia.mkdir()
        arquivo = alheia / "marcador"
        arquivo.write_bytes(b"fora do indice")
        indice.sincronizar([documento(f)])
        indice.reconstruir([documento(f)])
        indice.expurgar()
        self.assertEqual(b"fora do indice", arquivo.read_bytes())

    def test_descarte_interrompido_remove_apenas_segmentos_da_geracao_anterior(self):
        f = fonte()
        indice = self.abrir(PoliticaFicticia(f))
        indice.sincronizar([documento(f)])
        pasta = self.pasta / "chroma"
        anteriores = {p for p in pasta.iterdir() if p.is_dir()}
        self.assertTrue(anteriores)
        with patch("app.services.indice.indice.shutil.rmtree", side_effect=OSError("ocupado")):
            indice.reconstruir([documento(f)])
        self.assertTrue((pasta / "descarte_pendente.json").is_file())
        alheia = pasta / str(uuid4())
        alheia.mkdir()
        indice.expurgar()
        self.assertTrue(alheia.is_dir())
        self.assertFalse((pasta / "descarte_pendente.json").exists())
        self.assertFalse(any(p.exists() for p in anteriores))
        self.assertEqual({f.id}, self.ids_fontes(indice))

    def test_geracoes_substituidas_nao_deixam_vetores_no_disco(self):
        f = fonte()
        politica = PoliticaFicticia(f)
        indice = self.abrir(politica)
        pastas = lambda: {p.name for p in (self.pasta / "chroma").iterdir() if p.is_dir()}
        indice.sincronizar([documento(f)])
        alheia = self.pasta / "chroma" / "outra-pasta"
        alheia.mkdir()
        vistas = []
        for n in range(3):
            politica.fontes = {f.id: fonte(titulo=f"Título fictício {n}")}
            indice.sincronizar([documento(f)])
            self.assertEqual({f.id}, self.ids_fontes(indice))
            vistas.append(pastas())
        self.assertTrue(all(len(v) == 2 and alheia.name in v for v in vistas), vistas)
        self.assertNotEqual(vistas[0], vistas[-1])
        politica.fontes = {}
        indice.expurgar()
        self.assertFalse(vistas[-1] - {alheia.name} & pastas())

    def test_restaurar_so_chroma_bloqueia_busca_e_cache(self):
        f = fonte()
        politica = PoliticaFicticia(f)
        escopo = {"servico": "SED10", "ano_letivo": 2027}
        indice = self.abrir(politica)
        indice.sincronizar([documento(f)])
        assinatura = indice.assinatura_cache(**escopo)
        indice.revogar(f.id, *DECISAO)
        self.assertEqual([], self.buscar(indice))
        self.assertNotEqual(assinatura, indice.assinatura_cache(**escopo))
        indice.fechar()

        restaurado = self.pasta.with_name("restaurado")
        copytree(self.pasta / "chroma", restaurado / "chroma")
        self.pasta = restaurado
        recuperado = self.abrir(politica)
        for acao in (lambda: self.buscar(recuperado), lambda: recuperado.assinatura_cache(**escopo)):
            with self.subTest(acao=acao), self.assertRaises(ErroAutorizacao):
                acao()

    def test_registro_de_outro_indice_bloqueia_busca_e_cache(self):
        f = fonte()
        politica = PoliticaFicticia(f)
        indice = self.abrir(politica)
        indice.sincronizar([documento(f)])
        original = indice.revogacoes.caminho
        self.pasta = self.pasta.with_name("outro")
        outro = self.abrir(politica)
        outro.revogar("F91", *DECISAO)
        original.write_bytes(outro.revogacoes.caminho.read_bytes())
        for acao in (lambda: self.buscar(indice),
                     lambda: indice.assinatura_cache(servico="SED10", ano_letivo=2027)):
            with self.subTest(acao=acao), self.assertRaises(ErroAutorizacao):
                acao()

    def test_restaurar_registro_antigo_do_mesmo_indice_bloqueia_busca_e_cache(self):
        f = fonte()
        indice = self.abrir(PoliticaFicticia(f))
        indice.sincronizar([documento(f)])
        anterior = indice.revogacoes.caminho.read_bytes()
        indice.revogar(f.id, *DECISAO)

        indice.revogacoes.caminho.write_bytes(anterior)
        for acao in (lambda: self.buscar(indice),
                     lambda: indice.assinatura_cache(servico="SED10", ano_letivo=2027)):
            with self.subTest(acao=acao), self.assertRaises(ErroAutorizacao):
                acao()

    def test_busca_sem_vetores_no_recorte_nao_chama_provedor(self):
        a = fonte("F90")
        b = fonte("F91", servicos=("SED01",))
        c = fonte("F92", ano=2026)
        indice = self.abrir(PoliticaFicticia(a, b, c))
        indice.sincronizar([documento(a)])
        antes = self.provedor.chamadas
        self.assertEqual([], self.buscar(indice, servico="SED01"))
        self.assertEqual([], self.buscar(indice, ano=2026))
        self.assertEqual(antes, self.provedor.chamadas)

    def test_catalogo_usa_a_edicao_validada(self):
        with acervo_sintetico() as (pacote, _, linha):
            acervo = pacote.parent / "acervo"
            politica = cli.PoliticaIA01(acervo, natureza="ficticio")
            validar = cli.validar

            def atualizar_depois_de_validar(*args, **kwargs):
                resultado = validar(*args, **kwargs)
                gravar_csv(acervo, "inventario_fontes", CAMPOS, [{
                    **linha, "justificativa_autorizacao": "", "titulo": "Edição sem validação"}])
                return resultado

            with patch.object(cli, "validar", side_effect=atualizar_depois_de_validar):
                self.assertEqual(linha["titulo"], politica.vigentes()["F99"].titulo)
            with self.assertRaises(ErroAutorizacao):
                politica.vigentes()


class ProvedorBloqueado:
    """HTTP simulado: registra a entrada de cada chamada e segura as respostas até liberar o grupo."""

    LIMITE_S = 5  # Só impede que uma falha prenda o teste.

    def __init__(self):
        self.liberar = {"busca": threading.Event(), "indexacao": threading.Event()}
        self.status_indexacao = 200
        self._mudou = threading.Condition()
        self._entradas = []
        self._vetores = EmbeddingSimulado(dimensao=16)
        self.embedding = EmbeddingOpenAI(dimensao=16, espera_s=0, transporte=httpx.MockTransport(self._responder))

    def _responder(self, requisicao):
        textos = json.loads(requisicao.content)["input"]
        grupo = "busca" if textos[0].startswith("consulta") else "indexacao"
        with self._mudou:
            self._entradas.append(grupo)
            self._mudou.notify_all()
        self.liberar[grupo].wait(4 * self.LIMITE_S)
        if grupo == "indexacao" and self.status_indexacao != 200:
            return httpx.Response(self.status_indexacao)
        return httpx.Response(200, json={"data": [
            {"index": i, "embedding": v} for i, v in enumerate(self._vetores.gerar(textos))]})

    def total(self, grupo=None):
        with self._mudou:
            return len(self._entradas) if grupo is None else self._entradas.count(grupo)

    def chegaram(self, grupo, total):
        with self._mudou:
            return self._mudou.wait_for(lambda: self._entradas.count(grupo) >= total, self.LIMITE_S)

    def segurar(self):
        for evento in self.liberar.values():
            evento.clear()

    def soltar(self):
        for evento in self.liberar.values():
            evento.set()


class TestConcorrenciaComProvedorLento(BaseIndice):
    def setUp(self):
        super().setUp()
        ambiente = patch.dict(os.environ, {"OPENAI_API_KEY": "chave-ficticia"})
        ambiente.start()
        self.addCleanup(ambiente.stop)
        self.http = ProvedorBloqueado()
        self.http.soltar()

    def test_quatro_buscas_aguardam_o_provedor_ao_mesmo_tempo(self):
        f = fonte()
        politica = PoliticaFicticia(f)
        # Uma instância por busca reproduz processos distintos que dividem o mesmo diretório.
        indices = [self.abrir(politica, provedor=self.http.embedding) for _ in range(4)]
        indices[0].sincronizar([documento(f)])
        self.http.segurar()
        with ThreadPoolExecutor(4) as tarefas:
            try:
                buscas = [tarefas.submit(self.ids_fontes, i, "consulta QA-COR") for i in indices]
                chegaram = self.http.chegaram("busca", 4)
                simultaneas = self.http.total("busca")
                concluidas = sum(b.done() for b in buscas)
            finally:
                self.http.soltar()
        self.assertEqual((True, 4, 0), (chegaram, simultaneas, concluidas),
                         "(chegaram, chamadas simultâneas, buscas concluídas) antes de liberar as respostas")
        self.assertEqual([{f.id}] * 4, [b.result() for b in buscas])

    def test_revogacao_sob_carga_nao_espera_respostas_antigas(self):
        for operacao in ("sincronizar", "reconstruir"):
            for status in (429, 200):
                with self.subTest(operacao=operacao, status=status):
                    self.pasta = self.pasta.with_name(f"{operacao}-{status}")
                    self.http = ProvedorBloqueado()
                    self.http.soltar()
                    self.revogar_sob_carga(operacao, status)

    def revogar_sob_carga(self, operacao, status):
        a, b = fonte("F90"), fonte("F91", servicos=("SED01", "SED10"))
        politica = PoliticaFicticia(a, b)
        indice = self.abrir(politica, provedor=self.http.embedding)
        indice.sincronizar([documento(a), documento(b)])
        # Sem a revogação, o recorte que só tem F91 chama o provedor: o zero conferido adiante não é trivial.
        antes = self.http.total()
        self.assertEqual({b.id}, self.ids_fontes(indice, "consulta QA-COR", servico="SED01"))
        self.assertEqual(antes + 1, self.http.total())

        nova = fonte("F91", servicos=("SED01", "SED10"), titulo="Título pendente — DADO FICTÍCIO")
        politica.fontes[b.id] = nova
        registros, colecao = self.registros(indice), indice._colecao().id
        buscas_antes, indexacoes_antes = self.http.total("busca"), self.http.total("indexacao")
        self.http.status_indexacao = status
        self.http.segurar()
        with ThreadPoolExecutor(5) as tarefas:
            try:
                indexacao = tarefas.submit(getattr(indice, operacao), [documento(nova)])
                em_voo = self.http.chegaram("indexacao", indexacoes_antes + 1)
                buscas = [tarefas.submit(self.ids_fontes, indice, "consulta QA-COR") for _ in range(3)]
                em_voo = self.http.chegaram("busca", buscas_antes + 3) and em_voo
                revogacao = tarefas.submit(indice.revogar, b.id, *DECISAO)
                confirmada = bool(aguardar_tarefas([revogacao], ProvedorBloqueado.LIMITE_S).done)
                pendentes = sum(not t.done() for t in (indexacao, *buscas))
                self.assertEqual((True, True, 4), (em_voo, confirmada, pendentes),
                                 "(chamadas em voo, revogação confirmada, operações pendentes)")
                self.assertTrue(revogacao.result())

                antes = self.http.total()
                self.assertEqual(set(), self.ids_fontes(indice, "consulta QA-COR", servico="SED01"))
                self.assertEqual(antes, self.http.total())

                self.http.liberar["indexacao"].set()
                with self.assertRaises(ErroAutorizacao):
                    indexacao.result(ProvedorBloqueado.LIMITE_S)
                self.assertEqual(indexacoes_antes + 1, self.http.total("indexacao"))
            finally:
                self.http.soltar()
        # As buscas enviadas antes da retirada também perdem F91 na conferência final.
        self.assertEqual([{a.id}] * 3, [t.result() for t in buscas])
        self.assertEqual((registros, colecao), (self.registros(indice), indice._colecao().id))

        with self.assertRaises(ErroAutorizacao):
            getattr(indice, operacao)([documento(nova)])
        self.assertEqual(indexacoes_antes + 1, self.http.total("indexacao"))
        self.assertEqual({a.id}, self.ids_fontes(indice, "consulta QA-COR"))
        self.assertEqual(set(), self.ids_fontes(indice, "consulta QA-COR", servico="SED01"))

    def test_revogacao_espera_o_envio_do_corpo_e_nao_a_resposta(self):
        f = fonte()
        eventos = []

        class Transporte(httpx.BaseTransport):
            def handle_request(self, requisicao):
                eventos.append("conexão aberta")
                corpo = iter(requisicao.stream)
                next(corpo)
                tarefa = tarefas.submit(indice.revogar, f.id, *DECISAO)
                eventos.append(("durante o envio", bool(aguardar_tarefas([tarefa], 0.3).done)))
                next(corpo, None)
                eventos.append(("antes da resposta", bool(
                    aguardar_tarefas([tarefa], ProvedorBloqueado.LIMITE_S).done)))
                return httpx.Response(429)

        indice = self.abrir(PoliticaFicticia(f), provedor=EmbeddingOpenAI(
            dimensao=16, espera_s=0, transporte=Transporte()))
        with ThreadPoolExecutor(1) as tarefas, self.assertRaises(ErroAutorizacao):
            indice.sincronizar([documento(f)])
        # Uma só conexão: a nova tentativa após o HTTP 429 é recusada antes de chegar ao provedor.
        self.assertEqual(["conexão aberta", ("durante o envio", False), ("antes da resposta", True)], eventos)

    def test_revogacao_durante_a_conexao_impede_o_envio_do_corpo(self):
        f = fonte()
        enviados = []

        class Transporte(httpx.BaseTransport):
            def handle_request(self, requisicao):
                tarefa = tarefas.submit(indice.revogar, f.id, *DECISAO)
                aguardar_tarefas([tarefa], ProvedorBloqueado.LIMITE_S)
                enviados.extend(requisicao.stream)
                return httpx.Response(429)

        indice = self.abrir(PoliticaFicticia(f), provedor=EmbeddingOpenAI(
            dimensao=16, espera_s=0, transporte=Transporte()))
        with ThreadPoolExecutor(1) as tarefas, self.assertRaises(ErroAutorizacao):
            indice.sincronizar([documento(f)])
        self.assertEqual([], enviados)

    def test_falha_no_envio_libera_a_trava(self):
        f = fonte()

        class Transporte(httpx.BaseTransport):
            def handle_request(self, requisicao):
                corpo = iter(requisicao.stream)  # A variável mantém a escrita interrompida viva no traceback.
                next(corpo)
                raise httpx.WriteTimeout("envio simulado sem progresso")

        indice = self.abrir(PoliticaFicticia(f), provedor=EmbeddingOpenAI(
            dimensao=16, espera_s=0, transporte=Transporte()))
        # assertRaises limparia os quadros da exceção, que são o que pode reter o envio interrompido.
        try:
            indice.sincronizar([documento(f)])
            self.fail("O envio interrompido deveria falhar.")
        except ErroEmbedding as erro:
            retida = erro
        self.assertIsNotNone(retida.__traceback__)
        with trava(indice.revogacoes.caminho.with_suffix(".lock"), aguardar=False):
            pass


class TestEmbeddingOpenAI(unittest.TestCase):
    """Transporte simulado: nenhuma chamada real ao provedor."""

    def provedor(self, *respostas):
        self.pedidos = []
        fila = list(respostas)

        def responder(pedido):
            self.pedidos.append(json.loads(pedido.content))
            r = fila.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        return EmbeddingOpenAI(dimensao=2, lote=2, espera_s=0, transporte=httpx.MockTransport(responder))

    @staticmethod
    def ok(*vetores):
        return httpx.Response(200, json={"usage": {"total_tokens": 3}, "data": [
            {"index": i, "embedding": v} for i, v in reversed(list(enumerate(vetores)))]})

    def gerar(self, provedor, textos=("a",)):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "chave-ficticia"}):
            return provedor.gerar(list(textos))

    def test_lotes_ordem_e_normalizacao(self):
        p = self.provedor(self.ok([3.0, 4.0], [0.0, 2.0]), self.ok([1.0, 0.0]))
        with embeddings.observar_embeddings() as uso:
            self.assertEqual([[0.6, 0.8], [0.0, 1.0], [1.0, 0.0]], self.gerar(p, "abc"))
        self.assertEqual((p.modelo, 6), (uso.modelo, uso.tokens))
        self.assertEqual(6, p.tokens_usados)
        self.assertEqual(["a", "b"], self.pedidos[0]["input"])

    def test_resposta_sem_medicao_preserva_modelo_e_tokens_indisponiveis(self):
        resposta = httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 0.0]}]})
        provedor = self.provedor(self.ok([1.0, 0.0]), resposta)
        with embeddings.observar_embeddings() as anterior:
            self.gerar(provedor)
        with embeddings.observar_embeddings() as uso:
            self.assertEqual([[1.0, 0.0]], self.gerar(provedor))
        self.assertEqual(3, anterior.tokens)
        self.assertEqual(provedor.modelo, uso.modelo)
        self.assertIsNone(uso.tokens)

    def test_uma_nova_tentativa_so_em_falha_transitoria(self):
        self.assertEqual([[1.0, 0.0]], self.gerar(self.provedor(httpx.Response(429), self.ok([1.0, 0.0]))))
        for respostas, total in (((httpx.Response(500),) * 2, 2), ((httpx.Response(401),), 1),
                                 ((httpx.ReadTimeout("x"),) * 2, 2), ((httpx.ConnectError("x"),), 1)):
            with self.subTest(total=total), self.assertRaises(ErroEmbedding) as erro:
                self.gerar(self.provedor(*respostas))
            self.assertEqual(total, len(self.pedidos))
            self.assertNotIn("chave-ficticia", str(erro.exception))

    def test_http_usa_o_tempo_restante_e_nao_agenda_retry_fora_do_prazo(self):
        limites = []

        def responder(pedido):
            limites.append(pedido.extensions["timeout"])
            return httpx.Response(429)

        provedor = EmbeddingOpenAI(dimensao=2, espera_s=2.0, transporte=httpx.MockTransport(responder))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "chave-ficticia"}), patch.object(
            embeddings.time, "monotonic", return_value=10.0
        ), patch.object(embeddings.time, "sleep") as dormir:
            with self.assertRaises(TimeoutError):
                provedor.gerar(["pergunta fictícia"], prazo=10.5)
            dormir.assert_not_called()
        self.assertEqual([{"connect": 0.5, "read": 0.5, "write": 0.5, "pool": 0.5}], limites)

    def test_resposta_invalida_e_falta_de_chave(self):
        for r in (self.ok([1.0, 0.0], [1.0, 0.0]), self.ok([1.0]), httpx.Response(200, text="x"),
                  httpx.Response(200, json=[])):
            with self.subTest(r=r), self.assertRaises(ErroEmbedding):
                self.gerar(self.provedor(r))
        with patch.dict(os.environ, {"OPENAI_API_KEY": " "}), self.assertRaises(ErroEmbedding):
            embeddings.EmbeddingOpenAI().gerar(["a"])


if __name__ == "__main__":
    unittest.main()
