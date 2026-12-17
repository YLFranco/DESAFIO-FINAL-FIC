"""Recebe a referência de uma execução autorizada pela sessão que registrou o evento."""

from hashlib import sha256
from hmac import compare_digest
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, Security
from fastapi.security import APIKeyHeader
from pydantic import Field
from sqlalchemy import select

from app.agente import AtendimentoEncaminhado, AtendimentoRegistrado, Contexto, executar as executar_ferramenta
from app.contracts.v1.base import HashSHA256, ModeloEstrito
from app.operational.auth import referencia_sessao
from app.operational.dependencies import database, token
from app.persistence.models import Idempotencia
from app.persistence.repository import RepositorioOperacional
from .atendimento import _conferir_pedido, preparar_atendimento
from .limites_workflow import LimitesWorkflow
from .permissions import autorizar_solicitacao
from .retomada import ReciboRetomada, decisoes_pendentes, retomar


OPERACAO_REGISTRO = "ia07_registrar_workflow"
chave_workflow = APIKeyHeader(name="X-EduOrienta-Workflow-Key", auto_error=False)


class ReferenciaWorkflow(ModeloEstrito):
    execucao_id: UUID


class ReciboWorkflow(ReferenciaWorkflow):
    encaminhamento: AtendimentoEncaminhado


class RegistroWorkflow(ReferenciaWorkflow):
    sessao: HashSHA256
    evento: AtendimentoRegistrado


class ReferenciaDecisao(ModeloEstrito):
    evento_id: Annotated[int, Field(strict=True, ge=1)]


class DecisoesPendentes(ModeloEstrito):
    eventos: list[ReferenciaDecisao]


def _configurada(request):
    chave = request.app.state.settings.n8n_chave_api
    if chave is None:
        raise HTTPException(503, "Integração de atendimento indisponível.")
    return chave.get_secret_value()


def conferir_servico(request: Request, chave: str | None = Security(chave_workflow)):
    esperada = _configurada(request)
    if chave is None or len(chave) > 128 or not compare_digest(chave.encode(), esperada.encode()):
        raise HTTPException(403, "Credencial do workflow recusada.")


def build_workflow_router(conector_rag=None):
    router = APIRouter(prefix="/api/v1", tags=["Atendimento por workflow"])

    @router.post("/workflows/atendimentos", status_code=202, response_model=ReferenciaWorkflow)
    def registrar(evento: AtendimentoRegistrado, request: Request, response: Response,
                  credencial: str = Depends(token), db=Depends(database)):
        _configurada(request)
        contexto = Contexto(db, request.app.state.private_files, credencial)
        pessoa = contexto.autenticar()
        sessao = referencia_sessao(credencial)
        chave = sha256(f"{sessao}:{evento.chave_idempotencia}".encode()).hexdigest()
        repo = RepositorioOperacional(db)

        def autorizar(session):
            return autorizar_solicitacao(session, contexto.autenticar_em(session), evento.protocolo)

        def registrar_referencia(session):
            _conferir_pedido(session, autorizar(session), evento)
            registro = RegistroWorkflow(execucao_id=uuid4(), sessao=sessao, evento=evento)
            return registro.model_dump(mode="json"), False

        resultado = repo._idempotente(pessoa.id, OPERACAO_REGISTRO, chave, evento.model_dump(mode="json"),
                                     registrar_referencia, preparar=autorizar)
        response.headers["Cache-Control"] = "no-store"
        return ReferenciaWorkflow(execucao_id=resultado.dados["execucao_id"])

    @router.post("/interno/workflows/atendimentos", response_model=ReciboWorkflow,
                 dependencies=[Depends(conferir_servico)])
    def executar(referencia: ReferenciaWorkflow, request: Request, response: Response, db=Depends(database)):
        with db.session() as session:
            row = session.scalars(select(Idempotencia).where(
                Idempotencia.operacao == OPERACAO_REGISTRO,
                Idempotencia.resultado["execucao_id"].as_string() == str(referencia.execucao_id),
            )).one_or_none()
            if row is None:
                raise HTTPException(404, "Execução de atendimento inexistente.")
            registro = RegistroWorkflow.model_validate(row.resultado)
        contexto = Contexto(db, request.app.state.private_files, None, rag=conector_rag,
                            correlacao_id=registro.execucao_id, encaminhar=preparar_atendimento,
                            referencia_sessao=registro.sessao)
        resposta = executar_ferramenta("encaminhamento", registro.evento.model_dump(), contexto)
        if resposta.erro is not None:
            raise HTTPException(resposta.status, detail={"codigo": resposta.erro.codigo, "mensagem": resposta.erro.mensagem})
        response.headers["Cache-Control"] = "no-store"
        return ReciboWorkflow(execucao_id=registro.execucao_id, encaminhamento=resposta.dados)

    @router.get("/interno/workflows/retomadas", response_model=DecisoesPendentes,
                dependencies=[Depends(conferir_servico)])
    def listar_retomadas(response: Response, limite: Annotated[int, Query(ge=1, le=20)] = 10, db=Depends(database)):
        ids = decisoes_pendentes(db, tentativas=LimitesWorkflow.do_ambiente().tentativas, limite=limite)
        response.headers["Cache-Control"] = "no-store"
        return DecisoesPendentes(eventos=[ReferenciaDecisao(evento_id=i) for i in ids])

    @router.post("/interno/workflows/retomadas", response_model=ReciboRetomada,
                 dependencies=[Depends(conferir_servico)])
    def executar_retomada(referencia: ReferenciaDecisao, response: Response, db=Depends(database)):
        recibo = retomar(db, referencia.evento_id)
        response.headers["Cache-Control"] = "no-store"
        return recibo

    return router
