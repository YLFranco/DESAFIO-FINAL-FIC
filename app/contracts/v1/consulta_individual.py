"""Contratos de leitura da fila individual, reservados ao revisor."""

from typing import Literal

from app.contracts.v1.base import DataHora, HashSHA256, Identificador, ModeloEstrito, Protocolo, Texto, Versao
from app.contracts.v1.enums import Categoria
from app.contracts.v1.models import AnexoV1, ExtracaoV1, MinutaIndividualV1, SolicitacaoV1


class ResumoRevisaoIndividual(ModeloEstrito):
    protocolo: Protocolo
    categoria: Categoria
    artefato_id: Identificador
    versao: Versao
    situacao: Literal["aguardando_revisao", "aprovada", "reprovada", "em_correcao"]
    atualizada_em: DataHora


class ListaRevisaoIndividual(ModeloEstrito):
    itens: list[ResumoRevisaoIndividual]


class LeituraVersaoIndividual(ModeloEstrito):
    artefato: MinutaIndividualV1
    sha256: HashSHA256


class EventoRevisao(ModeloEstrito):
    instante: DataHora
    descricao: Texto
    referencia: Identificador | None = None
    autor_id: Identificador | None = None


class PendenciaRevisao(ModeloEstrito):
    id: Identificador
    descricao: Texto
    situacao: Literal["aberta", "resolvida"]


class ConsultaRevisaoIndividual(ModeloEstrito):
    solicitacao: SolicitacaoV1
    anexos: list[AnexoV1]
    extracoes: list[ExtracaoV1]
    versoes: list[LeituraVersaoIndividual]
    pendencias: list[PendenciaRevisao]
    trilha: list[EventoRevisao]
