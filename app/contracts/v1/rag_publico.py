"""Validação de uma resposta do acervo antes de expor texto ou fontes ao cidadão."""

from .enums import EstadoFonte
from .models import RespostaRAGV1


class FonteNaoAutorizada(ValueError):
    pass


def validar_rag(resposta: object) -> RespostaRAGV1:
    dados = resposta.model_dump() if isinstance(resposta, RespostaRAGV1) else resposta
    rag = RespostaRAGV1.model_validate(dados)
    if any(fonte.estado != EstadoFonte.APROVADO for fonte in rag.fontes):
        raise FonteNaoAutorizada("A resposta contem fonte nao autorizada para exibicao ao cidadao.")
    return rag
