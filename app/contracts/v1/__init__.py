"""Catálogo de contratos v1; mudanças incompatíveis exigem nova versão."""

from .base import CONTRACT_VERSION
from .models import (
    AnexoV1, ErroV1, ExtracaoV1, FonteV1, IndicadoresV1, MinutaIndividualV1,
    RelatorioGerencialV1, RespostaPublicaV1, RespostaRAGV1,
    RevisaoGerencialV1, RevisaoIndividualV1, SolicitacaoCriarV1, SolicitacaoV1,
)

CONTRACTS = {
    "solicitacao_criar": SolicitacaoCriarV1,
    "solicitacao": SolicitacaoV1,
    "anexo": AnexoV1,
    "extracao": ExtracaoV1,
    "fonte": FonteV1,
    "resposta_rag": RespostaRAGV1,
    "minuta_individual": MinutaIndividualV1,
    "revisao_individual": RevisaoIndividualV1,
    "revisao_gerencial": RevisaoGerencialV1,
    "resposta_publica": RespostaPublicaV1,
    "indicadores": IndicadoresV1,
    "relatorio_gerencial": RelatorioGerencialV1,
    "erro": ErroV1,
}

__all__ = ["CONTRACT_VERSION", "CONTRACTS", *[model.__name__ for model in CONTRACTS.values()]]
