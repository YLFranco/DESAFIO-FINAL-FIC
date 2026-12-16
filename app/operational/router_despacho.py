"""Única fila do despachante n8n, com referências aos executores da IA07–IA09."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field

from app.contracts.v1.base import ModeloEstrito
from app.indicators.router_workflow import ReciboMinutaWorkflow, executar_minuta
from app.persistence.models import Evento
from .dependencies import database
from .fila_workflows import referencias_pendentes
from .limites_workflow import LimitesWorkflow
from .retomada import ReciboRetomada, decisoes_pendentes, retomar
from .router_workflow import (
    ReciboWorkflow, ReferenciaDecisao, ReferenciaWorkflow, conferir_servico, executar_atendimento,
)


class DespachoAtendimento(ReferenciaWorkflow):
    fluxo: Literal["atendimentos"]


class DespachoMinuta(ReferenciaWorkflow):
    fluxo: Literal["minutas-gerenciais"]


class DespachoRetomada(ReferenciaDecisao):
    fluxo: Literal["retomadas"]


ReferenciaDespacho = Annotated[DespachoAtendimento | DespachoMinuta | DespachoRetomada, Field(discriminator="fluxo")]


class FilaDespachos(ModeloEstrito):
    eventos: list[ReferenciaDespacho]


def build_despacho_router(conector_rag):
    router = APIRouter(prefix="/api/v1/interno/workflows/despachos", tags=["Despachante n8n"],
                       dependencies=[Depends(conferir_servico)])

    @router.get("", response_model=FilaDespachos)
    def listar(response: Response, limite: Annotated[int, Query(ge=1, le=20)] = 1, db=Depends(database)):
        limites = LimitesWorkflow.do_ambiente()
        candidatos = [
            (instante, {"fluxo": fluxo, "execucao_id": execucao_id})
            for instante, fluxo, execucao_id in referencias_pendentes(db, limite=limite, limites=limites)
        ]
        retomadas = decisoes_pendentes(db, limite=limite)
        with db.session() as session:
            candidatos.extend((session.get(Evento, i).instante, {"fluxo": "retomadas", "evento_id": i}) for i in retomadas)
        response.headers["Cache-Control"] = "no-store"
        return FilaDespachos(eventos=[ref for _, ref in sorted(candidatos, key=lambda item: item[0])[:limite]])

    @router.post("", response_model=ReciboWorkflow | ReciboMinutaWorkflow | ReciboRetomada)
    def executar(referencia: ReferenciaDespacho, request: Request, response: Response, db=Depends(database)):
        response.headers["Cache-Control"] = "no-store"
        if isinstance(referencia, DespachoRetomada):
            return retomar(db, referencia.evento_id)
        if isinstance(referencia, DespachoMinuta):
            return executar_minuta(db, referencia.execucao_id, automatico=True)
        return executar_atendimento(
            db, request.app.state.private_files, referencia.execucao_id, conector_rag, automatico=True,
        )

    return router
