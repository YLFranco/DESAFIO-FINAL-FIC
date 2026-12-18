"""API08 com IA07–09 e UI02. A execução explícita exige a composição das jornadas."""

from datetime import datetime
from functools import partial
import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from sqlalchemy import func, select

from app.contracts.v1.enums import Perfil
from app.operational.auth import provisionar
from app.operational.review import ServicoProcessamento
from app.persistence.database import DatabaseBusy
from app.persistence.models import EntregaGerencial, EntregaIndividual, Extracao, VersaoGerencial, VersaoIndividual
from app.persistence.repository import RepositorioOperacional
from app.services.indice.embeddings import EmbeddingSimulado
from app.services.indice.indice import IndiceAcervo
from app.services.rag import OrientacaoRAG
from tests import test_compat_workflows as suporte
from tests.test_ia04_indice import PoliticaFicticia, documento, fonte


JUSTIFICATIVA = "Parecer restrito fictício da revisão API08"
TEXTO = "DADO FICTÍCIO. Quais documentos para matrícula? Conferir o marcador fictício QA-MATRICULA."
N8N = os.environ.get("EDUORIENTA_TESTE_N8N") == "isolado"


class AceiteAPI08(suporte.AmbienteWorkflows, unittest.TestCase):
    def iniciar_api(self):
        origem = fonte("QA-FONTE-01", TEXTO)
        indice = IndiceAcervo(self.pasta / "indice-qa", EmbeddingSimulado(), PoliticaFicticia(origem))
        self.addCleanup(indice.fechar)
        indice.sincronizar([documento(origem, TEXTO)])
        config = {}
        if N8N:
            # Somente a rede de loopback compartilhada pelos dois contêineres de teste.
            self.chave_api = os.environ["EDUORIENTA_TESTE_SERVICO"]
            config["n8n_chave_evento"] = os.environ["EDUORIENTA_TESTE_ENTRADA"]
            config["n8n_orientacao_url"] = "http://127.0.0.1:5678/webhook/eduorienta/orientacoes"
        servidor = partial(suporte.servir, porta=8000 if N8N else 0)
        with patch.object(suporte, "servir", servidor):
            super().iniciar_api(conector_rag=OrientacaoRAG(indice), **config)

    def test_chat_cita_somente_a_fonte_ficticia_e_se_abstem_sem_evidencia(self):
        entrada = dict(pergunta="Quais documentos para matrícula?", categoria="SED10", ano_letivo=2027)
        rota = "/assistente/orientacoes" if N8N else "/interno/workflows/orientacoes"
        credencial = {"ator": "A"} if N8N else {"interno": True}
        self.assertEqual(403, self.api(rota, entrada, ator="G")[0])
        status, dados = self.api(rota, entrada, **credencial)
        self.assertEqual(200, status)
        self.assertEqual("fundamentada", dados["resultado"])
        self.assertEqual([("QA-FONTE-01", "p. 1")], [(f["id"], f["localizador"]) for f in dados["fontes"]])
        entrada["pergunta"] = "Qual é o valor do marcador QA-SEM-FONTE em 2027?"
        status, recusa = self.api(rota, entrada, **credencial)
        self.assertEqual(200, status)
        self.assertEqual(("sem_evidencia", []), (recusa["resultado"], recusa["fontes"]))

    def contar(self, *classes):
        with self.db.session() as session:
            return tuple(session.scalar(select(func.count()).select_from(c)) for c in classes)

    def executar(self, evento):
        if not N8N:
            return self.despachar(evento)
        url = "http://127.0.0.1:5678/webhook/eduorienta/" + evento["fluxo"]
        headers = {"Content-Type": "application/json", "X-EduOrienta-Evento": os.environ["EDUORIENTA_TESTE_ENTRADA"]}
        dados = json.dumps({"execucao_id": evento["execucao_id"]}).encode()
        with urlopen(Request(url, dados, headers=headers), timeout=25) as resposta:
            self.assertEqual(200, resposta.status)
            return json.load(resposta)

    def aprovar_e_retomar(self, rota, ator, artefato_id):
        status, consulta = self.api(rota, ator=ator)
        self.assertEqual(200, status)
        liberar = dict(esperado_sha256=consulta["sha256"], chave_idempotencia="entrega-api08")
        self.assertEqual(409, self.api(rota + "/liberacao", liberar, ator=ator)[0])
        decisao = dict(liberar, chave_idempotencia="decisao-api08", decisao="aprovada", justificativa=JUSTIFICATIVA)
        self.assertEqual(403, self.api(rota + "/decisao", decisao, ator="A")[0])
        self.assertEqual(200, self.api(rota + "/decisao", decisao, ator=ator)[0])
        evento, = self.pendentes()
        self.assertEqual("retomadas", evento["fluxo"])
        recibo = self.despachar(evento)
        execucao = f"RETOMADA-{evento['evento_id']}"
        self.assertEqual((execucao, artefato_id, 1, "aprovada", False),
                         (recibo["execucao_id"], recibo["artefato_id"], recibo["versao"],
                          recibo["decisao"], recibo["repetida"]))
        self.assertEqual({**recibo, "repetida": True}, self.despachar(evento))
        self.assertEqual([], self.pendentes())
        return execucao, liberar, consulta["artefato"]

    def liberar_duas_vezes(self, rota, liberar, ator):
        for repetida in (False, True):
            status, recibo = self.api(rota + "/liberacao", liberar, ator=ator)
            self.assertEqual(200, status)
            self.assertEqual(repetida, recibo["repetida"])

    def conferir_auditoria(self, rota, ator, retomada, texto):
        self.assertEqual(403, self.api(rota, ator="A")[0])
        self.assertEqual(405, self.api(rota, {}, ator=ator)[0])
        status, historico = self.api(rota, ator=ator)
        self.assertEqual(200, status)
        detalhes = [e["detalhes"] for e in historico["eventos"]]
        etapas = [d for d in detalhes if d["execucao_id"] == retomada]
        self.assertEqual([("conferir-decisao", "concluida")], [(d["etapa"], d["resultado"]) for d in etapas])
        for privado in (self.chave_api, *self.tokens.values(), JUSTIFICATIVA, texto, "Conteúdo particular fictício"):
            self.assertFalse(privado in json.dumps(historico, ensure_ascii=False), "Conteúdo privado na auditoria")
        return detalhes

    def test_falha_antes_do_commit_reenvio_fonte_decisao_e_entrega_unica(self):
        protocolo = self.solicitar()
        self.assertEqual(protocolo, self.solicitar())
        self.assertEqual(self.anexar(protocolo), self.anexar(protocolo))
        evento, = self.pendentes()
        self.assertEqual("atendimentos", evento["fluxo"])
        situacao = self.situacao_pedido(protocolo)
        salvar = ServicoProcessamento.salvar_minuta_na_sessao

        def interromper(*args):
            salvar(*args)
            raise DatabaseBusy("Falha fictícia antes do commit")

        classes = (Extracao, VersaoIndividual, EntregaIndividual)
        with patch.object(ServicoProcessamento, "salvar_minuta_na_sessao", side_effect=interromper,
                          autospec=True) as gravacao:
            self.assertEqual(503, self.api(suporte.FILA, evento, interno=True)[0])
            gravacao.assert_called_once()
        self.assertEqual((0, 0, 0), self.contar(*classes))
        self.assertEqual(situacao, self.situacao_pedido(protocolo))
        self.assertEqual([evento], self.pendentes())

        recibo = self.executar(evento)
        self.assertEqual(evento["execucao_id"], recibo["execucao_id"])
        minuta = recibo["encaminhamento"]
        self.assertEqual((1, False), (minuta["versao_minuta"], minuta["repetida"]))
        with patch("app.operational.atendimento.executar", side_effect=AssertionError("nova extração")):
            copia = self.executar(evento)
        self.assertEqual({**minuta, "repetida": True}, copia["encaminhamento"])
        self.assertEqual((1, 1, 0), self.contar(*classes))

        rota = f"/revisoes/individual/{protocolo}/{minuta['minuta_id']}/1"
        resposta = f"/solicitacoes/{protocolo}/resposta"
        self.assertEqual(404, self.api(resposta, ator="A")[0])
        retomada, liberar, artefato = self.aprovar_e_retomar(rota, "R", minuta["minuta_id"])
        self.assertEqual(["QA-FONTE-01"], [f["id"] for f in artefato["fontes"]])
        self.assertEqual(404, self.api(resposta, ator="A")[0])
        self.assertEqual((1, 1, 0), self.contar(*classes))
        self.liberar_duas_vezes(rota, liberar, "R")
        self.assertEqual((1, 1, 1), self.contar(*classes))
        self.assertEqual(404, self.api(resposta, ator="B")[0])
        status, entrega = self.api(resposta, ator="A")
        self.assertEqual(200, status)
        self.assertEqual(artefato["texto"], entrega["texto"])
        detalhes = self.conferir_auditoria(f"/auditoria/solicitacoes/{protocolo}", "R", retomada, entrega["texto"])
        tentativas = [d for d in detalhes if d["execucao_id"] == evento["execucao_id"]]
        self.assertEqual(["extracao", "rag"] * 2, [d["ferramenta"] for d in tentativas])
        self.assertEqual(["QA-FONTE-01"], tentativas[-1]["fontes_ids"])
        for d in tentativas:
            self.assertTrue({"duracao_ms", "erro", "resultado", "fontes_ids", "modelo", "versao_prompt"} <= d.keys())

    def test_indicadores_geram_uma_minuta_e_uma_retomada_sem_entrega_automatica(self):
        referencia, indicadores = self.aceitar_minuta()
        evento, = self.pendentes()
        self.assertEqual({"fluxo": "minutas-gerenciais", **referencia}, evento)
        execucao = referencia["execucao_id"]
        trilha = f"/auditoria/relatorios/{execucao}/1"
        salvar = ServicoProcessamento.salvar_relatorio_na_sessao

        def interromper(*args):
            salvar(*args)
            raise DatabaseBusy("Detalhe privado fictício da falha gerencial")

        with patch.object(ServicoProcessamento, "salvar_relatorio_na_sessao", side_effect=interromper, autospec=True):
            self.assertEqual(503, self.api(suporte.FILA, evento, interno=True)[0])
        self.assertEqual((0, 0), self.contar(VersaoGerencial, EntregaGerencial))
        self.assertEqual([evento], self.pendentes())
        status, historico = self.api(trilha, ator="G")
        self.assertEqual(200, status)
        falha, = [e["detalhes"] for e in historico["eventos"]]
        self.assertEqual(
            (execucao, "gerar-minuta", "geracao_minuta", "falha", "FALHA_ETAPA"),
            tuple(falha[campo] for campo in ("execucao_id", "etapa", "ferramenta", "resultado", "erro_codigo")),
        )
        self.assertNotIn("Detalhe privado fictício", json.dumps(historico, ensure_ascii=False))

        recibo = self.executar(evento)
        self.assertEqual(execucao, recibo["execucao_id"])
        minuta = recibo["minuta"]
        self.assertEqual(execucao, minuta["id"])
        self.assertEqual({**minuta, "repetida": True}, self.executar(evento)["minuta"])
        self.conferir_revisao_gerencial(minuta, indicadores)
        rota = f"/revisoes/gerencial/{minuta['id']}/1"
        retomada, liberar, artefato = self.aprovar_e_retomar(rota, "G", minuta["id"])
        self.assertEqual((1, 0), self.contar(VersaoGerencial, EntregaGerencial))
        detalhes = self.conferir_auditoria(trilha, "G", retomada, artefato["texto"])
        geracoes = [d for d in detalhes if d["execucao_id"] == execucao]
        self.assertEqual([("falha", "FALHA_ETAPA"), ("concluida", None)],
                         [(d["resultado"], d["erro_codigo"]) for d in geracoes])
        self.assertEqual(falha["entrada_sha256"], geracoes[-1]["entrada_sha256"])
        self.liberar_duas_vezes(rota, liberar, "G")
        self.assertEqual((1, 1), self.contar(VersaoGerencial, EntregaGerencial))

    def test_auditoria_da_minuta_reune_falha_e_conclusao_apos_novo_login(self):
        comando, _ = self.comando_minuta()
        recorte_alterado = {**comando["recorte"], "categoria": "SED02"}
        status, painel = self.api("/indicadores?" + urlencode(recorte_alterado), ator="G")
        self.assertEqual(200, status)
        alterado = {**comando, "recorte": painel["recorte"], "versao_dados": painel["versao_dados"]}
        status, primeira = self.api(suporte.MINUTA, comando, ator="G")
        self.assertEqual(202, status)
        self.assertEqual((202, primeira), self.api(suporte.MINUTA, comando, ator="G"))
        original, = self.pendentes()
        self.assertEqual({"fluxo": "minutas-gerenciais", **primeira}, original)
        checkpoint = RepositorioOperacional._checkpoint
        detalhe_privado = "Detalhe privado fictício da falha depois do checkpoint"

        def interromper(repositorio, session, nome):
            checkpoint(repositorio, session, nome)
            if nome == "apos_idempotencia":
                # Neste ponto a minuta, a conclusão e seu recibo já foram preparados.
                raise DatabaseBusy(detalhe_privado)

        with patch.object(RepositorioOperacional, "_checkpoint", side_effect=interromper, autospec=True):
            status, erro = self.api(suporte.FILA, original, interno=True)
        self.assertEqual(503, status)
        self.assertNotIn(detalhe_privado, json.dumps(erro, ensure_ascii=False))
        self.assertEqual((0, 0), self.contar(VersaoGerencial, EntregaGerencial))
        status, historico = self.api(f"/auditoria/relatorios/{primeira['execucao_id']}/1", ator="G")
        self.assertEqual(200, status)
        falha, = [e["detalhes"] for e in historico["eventos"]]
        self.assertEqual(("falha", "FALHA_ETAPA"), (falha["resultado"], falha["erro_codigo"]))

        def entrar_de_novo():
            anterior = self.tokens["G"]
            with urlopen(Request(
                self.base + "/api/v1/auth/logout", method="POST",
                headers={"Authorization": "Bearer " + anterior},
            ), timeout=10) as resposta:
                self.assertEqual(204, resposta.status)
            self.assertEqual(401, self.api(suporte.MINUTA, comando, ator="G")[0])
            status, login = self.api("/auth/login", {"usuario_id": "G", "senha": suporte.SENHA_FICTICIA})
            self.assertEqual(200, status)
            self.tokens["G"] = login["access_token"]
            self.assertNotEqual(anterior, self.tokens["G"])

        entrar_de_novo()
        self.assertEqual(403, self.api(suporte.MINUTA, comando, ator="R")[0])
        self.assertEqual(409, self.api(suporte.MINUTA, alterado, ator="G")[0])
        status, segunda = self.api(suporte.MINUTA, comando, ator="G")
        self.assertEqual(202, status)
        self.assertNotEqual(primeira, segunda)
        self.assertEqual((202, segunda), self.api(suporte.MINUTA, comando, ator="G"))
        self.assertEqual(401, self.api(suporte.FILA, original, interno=True)[0])
        evento, = self.pendentes()
        self.assertEqual({"fluxo": "minutas-gerenciais", **segunda}, evento)

        minuta = self.executar(evento)["minuta"]
        self.assertEqual({**minuta, "repetida": True}, self.executar(evento)["minuta"])
        self.assertEqual((1, 0), self.contar(VersaoGerencial, EntregaGerencial))
        for referencia in (primeira, segunda):
            andamento = self.andamento(referencia)
            self.assertEqual("aguardando_revisao", andamento["estado"])
            self.assertEqual(minuta["id"], andamento["minuta"]["id"])

        trilha = f"/auditoria/relatorios/{minuta['id']}/1"
        self.assertEqual(401, self.api(trilha)[0])
        self.assertEqual(403, self.api(trilha, ator="R")[0])
        status, historico = self.api(trilha, ator="G")
        self.assertEqual(200, status)
        self.assertNotIn(detalhe_privado, json.dumps(historico, ensure_ascii=False))
        geracoes = [e["detalhes"] for e in historico["eventos"]]
        self.assertEqual(
            [(primeira["execucao_id"], "falha"), (segunda["execucao_id"], "concluida")],
            [(d["execucao_id"], d["resultado"]) for d in geracoes],
        )
        self.assertEqual({falha["entrada_sha256"]}, {d["entrada_sha256"] for d in geracoes})

        entrar_de_novo()
        self.assertEqual(409, self.api(suporte.MINUTA, alterado, ator="G")[0])
        status, terceira = self.api(suporte.MINUTA, comando, ator="G")
        self.assertEqual(202, status)
        self.assertEqual("aguardando_revisao", self.andamento(terceira)["estado"])
        self.assertEqual(minuta["id"], self.andamento(terceira)["minuta"]["id"])
        self.assertEqual([], self.pendentes())
        self.assertEqual((1, 0), self.contar(VersaoGerencial, EntregaGerencial))

    def test_reenvio_apos_novo_login_recupera_recibo_quando_os_indicadores_mudam(self):
        comando, indicadores = self.comando_minuta()
        status, primeira = self.api(suporte.MINUTA, comando, ator="G")
        self.assertEqual(202, status)
        evento, = self.pendentes()
        minuta = self.executar(evento)["minuta"]
        self.conferir_revisao_gerencial(minuta, indicadores)

        sem_recibo = {**comando, "chave_idempotencia": "QA-PREVIA-SEM-RECIBO"}
        self.assertEqual(202, self.api(suporte.MINUTA, sem_recibo, ator="G")[0])
        # Simula a importação de um pedido histórico dentro do mesmo recorte.
        with patch("app.persistence.repository.agora", return_value=datetime.fromisoformat("2026-12-12T12:00:00-04:00")):
            self.solicitar("QA-PEDIDO-HISTORICO")
        atualizado, _ = self.comando_minuta()
        self.assertEqual(comando["recorte"], atualizado["recorte"])
        self.assertNotEqual(comando["versao_dados"], atualizado["versao_dados"])

        anterior = self.tokens["G"]
        with urlopen(Request(self.base + "/api/v1/auth/logout", method="POST",
                             headers={"Authorization": "Bearer " + anterior}), timeout=10) as resposta:
            self.assertEqual(204, resposta.status)
        status, login = self.api("/auth/login", {"usuario_id": "G", "senha": suporte.SENHA_FICTICIA})
        self.assertEqual(200, status)
        self.tokens["G"] = login["access_token"]
        self.assertNotEqual(anterior, self.tokens["G"])

        self.assertEqual(409, self.api(suporte.MINUTA, atualizado, ator="G")[0])
        self.assertEqual(409, self.api(suporte.MINUTA, sem_recibo, ator="G")[0])
        status, nova = self.api(suporte.MINUTA, comando, ator="G")
        self.assertEqual(202, status)
        self.assertNotEqual(primeira, nova)
        self.assertEqual((202, nova), self.api(suporte.MINUTA, comando, ator="G"))
        andamento = self.andamento(nova)
        self.assertEqual("aguardando_revisao", andamento["estado"])
        self.assertEqual(minuta, andamento["minuta"])
        self.assertNotIn(nova["execucao_id"], {ref["execucao_id"] for ref in self.pendentes()})
        self.conferir_revisao_gerencial(minuta, indicadores)

    def test_auditoria_preserva_gestor_com_id_operacional_fora_do_formato_tecnico(self):
        ator = "Gestor fictício legado"
        provisionar(self.db, ator, ator, [Perfil.GESTOR], suporte.SENHA_FICTICIA)
        status, login = self.api("/auth/login", {"usuario_id": ator, "senha": suporte.SENHA_FICTICIA})
        self.assertEqual(200, status)
        self.tokens[ator] = login["access_token"]
        comando, _ = self.comando_minuta()
        status, referencia = self.api(suporte.MINUTA, comando, ator=ator)
        self.assertEqual(202, status)
        evento, = self.pendentes()
        self.assertEqual(referencia["execucao_id"], evento["execucao_id"])
        recibo = self.executar(evento)["minuta"]
        status, historico = self.api(f"/auditoria/relatorios/{recibo['id']}/1", ator=ator)
        self.assertEqual(200, status)
        geracao, = historico["eventos"]
        self.assertIsNone(geracao["ator_id"])
        self.assertEqual("concluida", geracao["detalhes"]["resultado"])
