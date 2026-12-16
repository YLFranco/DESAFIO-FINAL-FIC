"""Contratos internos da integração n8n. Identidade e dados vêm da API."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from app.contracts.v1.base import Identificador, ModeloEstrito, Versao
from app.contracts.v1.models import RecorteV1

TipoFluxo = Literal["atendimento", "retomada", "gerencial"]


class EventoWorkflow(ModeloEstrito):
    evento_id: Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]


class SolicitarRelatorio(ModeloEstrito):
    recorte: RecorteV1
    versao_dados: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128)]
    chave_idempotencia: Identificador


class RelatorioSolicitado(ModeloEstrito):
    evento_id: int
    relatorio_id: Identificador
    repetida: bool


class ResultadoWorkflow(ModeloEstrito):
    execucao_id: str
    etapa: Literal["aguardando_revisao", "aguardando_complementacao", "decisao_conferida", "superado"]
    artefato_id: Identificador | None = None
    versao: Versao | None = None
    repetida: bool = False
