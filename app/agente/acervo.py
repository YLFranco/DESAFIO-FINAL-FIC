"""Liga a ferramenta ``rag`` ao índice autorizado (IA04) e à orientação da IA05 no ponto de entrada da API."""

import logging
from threading import Lock

from app.contracts.v1.enums import ErroCodigo
from app.contracts.v1.models import RespostaRAGV1
from app.core.config import Settings
from app.services.indice.modelos import ErroIndice

from .contratos import PerguntaRAG
from .ferramentas import Recusa

logger = logging.getLogger(__name__)


class ConectorAcervo:
    """Abre o índice na primeira pergunta e repete a tentativa enquanto ele não estiver disponível.

    A API inicia sem índice nem chave do provedor. Nesse caso só a orientação geral responde 503.
    """

    def __init__(self, settings: Settings):
        self._pasta, self._acervo_ficticio = settings.index_path, settings.acervo_ficticio
        self._abertura = Lock()
        self._rag = None

    def responder(self, entrada: PerguntaRAG) -> RespostaRAGV1:
        return self._consultar("responder", entrada)

    def responder_com_prazo(self, entrada: PerguntaRAG, prazo: float) -> RespostaRAGV1:
        return self._consultar("responder_com_prazo", entrada, prazo)

    def fechar(self):
        with self._abertura:
            if self._rag is not None:
                self._rag.indice.fechar()
                self._rag = None

    def _consultar(self, metodo, *args):
        try:
            return getattr(self._orientacao(), metodo)(*args)
        except TimeoutError:
            raise  # É um OSError, mas pertence ao prazo do workflow.
        except (ErroIndice, OSError) as erro:
            raise self._indisponivel(erro) from None

    def _orientacao(self):
        with self._abertura:
            if self._rag is None:
                # Abrir um diretório vazio criaria um índice novo. Isso cabe à indexação, não à consulta.
                if not (self._pasta / "chroma" / "indice_ativo.json").is_file():
                    raise ErroIndice("Índice ainda não construído.")
                try:
                    self._rag = self._abrir()
                except Exception as erro:
                    raise self._indisponivel(erro) from None
            return self._rag

    def _abrir(self):
        # ChromaDB, PDF e o validador da curadoria só são carregados quando há índice para consultar.
        from app.services.indice.embeddings import EmbeddingOpenAI, EmbeddingSimulado
        from app.services.indice.indice import IndiceAcervo
        from app.services.rag import OrientacaoRAG
        from scripts.indexar_acervo import PoliticaIA01

        if self._acervo_ficticio is not None:
            politica, provedor = PoliticaIA01(self._acervo_ficticio, natureza="ficticio"), EmbeddingSimulado()
        else:
            politica, provedor = PoliticaIA01(), EmbeddingOpenAI()
        return OrientacaoRAG(IndiceAcervo(self._pasta, provedor, politica))

    @staticmethod
    def _indisponivel(erro):
        # Só o tipo: a mensagem pode citar caminho do servidor ou o provedor.
        logger.warning("Acervo indisponível para orientação (%s).", type(erro).__name__)
        return Recusa(503, ErroCodigo.FONTE_INDISPONIVEL, "A consulta ao acervo não está disponível.")
