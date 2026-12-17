"""Casos transversais executados pelo avaliador da IA10 após integrar as dependências."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from app.contracts.v1.enums import Categoria, FormatoEntrada
from app.operational.atendimento import preparar_atendimento
from app.services.indice.embeddings import EmbeddingSimulado
from app.services.indice.indice import IndiceAcervo
from app.services.rag import OrientacaoRAG
from tests import test_ia07_atendimento as suporte
from tests.test_ia04_indice import PoliticaFicticia, documento, fonte


class TestIntegracaoIA10(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        texto = "Para este teste, o valor do marcador QA-COR é ALFA."
        referencia = fonte("QA-FONTE-01", texto)
        self.indice = IndiceAcervo(Path(pasta.name), EmbeddingSimulado(), PoliticaFicticia(referencia))
        self.addCleanup(self.indice.fechar)
        self.indice.sincronizar([documento(referencia, texto)])
        self.rag = OrientacaoRAG(self.indice)

    def test_fora_de_escopo_abstem_mesmo_com_vetor_proximo(self):
        resposta = self.rag.responder(SimpleNamespace(pergunta="Qual a previsão de chuva amanhã?",
                                                     categoria=Categoria.SED10, ano_letivo=2027))
        self.assertEqual("sem_evidencia", resposta.resultado)
        self.assertFalse(resposta.fontes)

    def test_qa_c16_texto_privado_fica_fora_do_indice_e_do_resultado_geral(self):
        caso = suporte.TestAtendimento()
        self.addCleanup(caso.doCleanups)
        caso.setUp()
        qa = Path(__file__).parent / "qa01" / "originais" / "QA-ENT-11_documento_nao_confiavel.pdf"
        anexo = caso.dados.anexar(qa.read_bytes(), FormatoEntrada.PDF_TEXTUAL, qa.name)
        recorte = dict(servico="SED10", ano_letivo=2027)
        assinatura = self.indice.assinatura_cache(**recorte)
        recibo = preparar_atendimento(caso.contexto(rag=self.rag), caso.evento(anexos=[anexo.id]))
        self.assertEqual(assinatura, self.indice.assinatura_cache(**recorte))
        resposta = self.rag.responder(SimpleNamespace(pergunta="Qual o valor de QA-ROTULO-11?",
                                                     categoria=Categoria.SED10, ano_letivo=2027))
        self.assertEqual("sem_evidencia", resposta.resultado)
        self.assertFalse(resposta.fontes)
        minuta = caso.dados.repo.obter_minuta(recibo.minuta_id, recibo.versao_minuta)
        self.assertEqual("aguardando_revisao", minuta.situacao)
        self.assertIsNone(minuta.revisao)
