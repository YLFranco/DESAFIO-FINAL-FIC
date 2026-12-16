"""Recebe a referência de uma execução autorizada pela sessão que registrou o evento."""

from hashlib import sha256
from hmac import compare_digest
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Security
from fastapi.security import APIKeyHeader
from sqlalchemy import select

from app.agente import Contexto
from app.contracts.v1.base import HashSHA256, ModeloEstrito
from app.operational.auth import referencia_sessao
from app.operational.dependencies import database, token
from app.persistence.models import Idempotencia
from app.persistence.repository import RepositorioOperacional
from .atendimento import (AtendimentoEncaminhado, AtendimentoRegistrado, FalhaFerramenta, _conferir_pedido,
                          preparar_atendimento)
from .permissions import autorizar_solicitacao


OPERACAO_REGISTRO = "ia07_registrar_workflow"
chave_workflow = APIKeyHeader(name="X-EduOrienta-Workflow-Key", auto_error=False)


class ReferenciaWorkflow(ModeloEstrito):
    execucao_id: UUID


class ReciboWorkflow(ReferenciaWorkflow):
    encaminhamento: AtendimentoEncaminhado


class RegistroWorkflow(ReferenciaWorkflow):
    sessao: HashSHA256
    evento: AtendimentoRegistrado


def _configurada(request):
    chave = request.app.state.settings.n8n_chave_api
    if chave is None:
        raise HTTPException(503, "Integração de atendimento indisponível.")
    return chave.get_secret_value()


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

    @router.post("/interno/workflows/atendimentos", response_model=ReciboWorkflow)
    def executar(referencia: ReferenciaWorkflow, request: Request, response: Response,
                 chave: str | None = Security(chave_workflow), db=Depends(database)):
        esperada = _configurada(request)
        if chave is None or len(chave) > 128 or not compare_digest(chave.encode(), esperada.encode()):
            raise HTTPException(403, "Credencial do workflow recusada.")
        with db.session() as session:
            row = session.scalars(select(Idempotencia).where(
                Idempotencia.operacao == OPERACAO_REGISTRO,
                Idempotencia.resultado["execucao_id"].as_string() == str(referencia.execucao_id),
            )).one_or_none()
            if row is None:
                raise HTTPException(404, "Execução de atendimento inexistente.")
            registro = RegistroWorkflow.model_validate(row.resultado)
        contexto = Contexto(db, request.app.state.private_files, None, rag=conector_rag,
                            correlacao_id=registro.execucao_id, referencia_sessao=registro.sessao)
        try:
            encaminhamento = preparar_atendimento(contexto, registro.evento)
        except FalhaFerramenta as erro:
            raise HTTPException(erro.status, detail={"codigo": erro.codigo,
                                                     "mensagem": "O atendimento não foi concluído pela ferramenta."}) from None
        response.headers["Cache-Control"] = "no-store"
        return ReciboWorkflow(execucao_id=registro.execucao_id, encaminhamento=encaminhamento)

    return router
