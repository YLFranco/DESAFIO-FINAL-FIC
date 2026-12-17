"""API08 com IA07–09 e UI02. A execução explícita exige a composição das jornadas."""

from functools import partial
import json
import os
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from sqlalchemy import func, select

from app.contracts.v1.enums import Perfil
from app.operational.auth import provisionar
from app.operational.review import ServicoProcessamento
from app.persistence.database import DatabaseBusy
from app.persistence.models import EntregaGerencial, EntregaIndividual, Extracao, VersaoGerencial, VersaoIndividual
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
