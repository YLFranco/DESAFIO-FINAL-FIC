"""Rotas de máquina limitadas a eventos existentes e solicitação autenticada do gestor."""

from hmac import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.security import APIKeyHeader

from app.contracts.v1.enums import ErroCodigo, Perfil
from app.indicators.engine import HistoricoInsuficiente
from app.operational.audit import FalhaEtapa
from app.operational.dependencies import actor, database, recusar, token
from .contratos import EventoWorkflow, RelatorioSolicitado, ResultadoWorkflow, SolicitarRelatorio, TipoFluxo
from .gerencial import solicitar
from .limites import IntegracaoPendente, LimiteWorkflow
from .servico import ServicoWorkflows

router = APIRouter(prefix="/api/v1/workflows", tags=["Workflows n8n"])
credencial_workflow = APIKeyHeader(name="X-EduOrienta-Workflow", auto_error=False)


def workflow(request: Request, credencial=Depends(credencial_workflow), db=Depends(database)):
    config = request.app.state.settings
    if (config.workflow_token is None or credencial is None
            or not compare_digest(config.workflow_token.get_secret_value().encode(), credencial.encode())):
        raise recusar(401, "Credencial de workflow necessária.")
    return ServicoWorkflows(db, request.app.state.private_files, config)


@router.get("/eventos")
def eventos(response: Response, limite: Annotated[int, Query(ge=1, le=20)] = 1, servico=Depends(workflow)):
    response.headers["Cache-Control"] = "no-store"
    return {"eventos": servico.pendentes(limite)}


@router.post("/{fluxo}/executar", response_model=ResultadoWorkflow)
def executar(fluxo: TipoFluxo, entrada: EventoWorkflow, response: Response, servico=Depends(workflow)):
    response.headers["Cache-Control"] = "no-store"
    try:
        return servico.executar(fluxo, entrada.evento_id)
    except LimiteWorkflow:
        raise HTTPException(504, detail={"codigo": ErroCodigo.ERRO_INTERNO,
                                         "mensagem": "Orçamento de execução atingido. Consulte a trilha."}) from None
    except IntegracaoPendente:
        raise HTTPException(409, detail={"codigo": ErroCodigo.EXTRACAO_INCOMPLETA,
                                         "mensagem": "Uma ferramenta autorizada ainda está indisponível."}) from None
    except FalhaEtapa:
        raise HTTPException(500, detail={"codigo": ErroCodigo.ERRO_INTERNO,
                                         "mensagem": "A etapa foi revertida. Consulte a trilha da execução."}) from None


@router.post("/gerencial/solicitacoes", response_model=RelatorioSolicitado, status_code=202)
def solicitar_relatorio(entrada: SolicitarRelatorio, request: Request, response: Response,
                       pessoa=Depends(actor), db=Depends(database)):
    response.headers["Cache-Control"] = "no-store"
    if Perfil.GESTOR not in pessoa.perfis:
        raise recusar(403, "Perfil gestor necessário para solicitar minuta.")
    try:
        return solicitar(db, token(request), pessoa, entrada)
    except HistoricoInsuficiente:
        raise HTTPException(409, detail={"codigo": ErroCodigo.EXTRACAO_INCOMPLETA,
                                         "mensagem": "Histórico insuficiente para calcular o recorte."}) from None
