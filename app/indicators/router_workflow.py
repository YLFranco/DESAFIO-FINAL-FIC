"""Minuta gerencial pelo n8n, ligada ao gestor autenticado que fez a solicitação (IA09).

Segue o desenho da IA07: a sessão humana registra o pedido e o workflow recebe só uma referência.
"""

from hashlib import sha256
from hmac import compare_digest
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Security
from fastapi.security import APIKeyHeader
from sqlalchemy import select

from app.contracts.v1.base import HashSHA256, ModeloEstrito
from app.contracts.v1.enums import Perfil
from app.operational.auth import autenticar_em_sessao, autenticar_referencia_em_sessao, referencia_sessao
from app.operational.dependencies import database, token
from app.persistence.models import Idempotencia
from app.persistence.repository import PermissaoPersistencia, RepositorioOperacional
from .minuta import ReciboMinuta, SolicitarMinuta, conferir_versao, gerar_minuta
from .router import recusas_da_minuta

OPERACAO_REGISTRO = "ia09_registrar_workflow"
chave_workflow = APIKeyHeader(name="X-EduOrienta-Workflow-Key", auto_error=False)


class ReferenciaMinuta(ModeloEstrito):
    execucao_id: UUID


class ReciboMinutaWorkflow(ReferenciaMinuta):
    minuta: ReciboMinuta


class RegistroMinuta(ReferenciaMinuta):
    sessao: HashSHA256
    comando: SolicitarMinuta


def _chave_configurada(request: Request) -> str:
    chave = request.app.state.settings.n8n_chave_api
    if chave is None:
        raise HTTPException(503, "Integração da minuta gerencial indisponível.")
    return chave.get_secret_value()


def _conferir_servico(request: Request, chave: str | None = Security(chave_workflow)):
    esperada = _chave_configurada(request)
    if chave is None or len(chave) > 128 or not compare_digest(chave.encode(), esperada.encode()):
        raise HTTPException(403, "Credencial do workflow recusada.")


def build_minuta_workflow_router():
    router = APIRouter(prefix="/api/v1", tags=["Minuta gerencial por workflow"])

    @router.post("/workflows/minutas-gerenciais", status_code=202, response_model=ReferenciaMinuta)
    def registrar(comando: SolicitarMinuta, request: Request, response: Response,
                  credencial: str = Depends(token), db=Depends(database)):
        _chave_configurada(request)
        sessao = referencia_sessao(credencial)
        chave = sha256(f"{sessao}:{comando.chave_idempotencia}".encode()).hexdigest()

        def gestor(session):
            pessoa = autenticar_em_sessao(session, credencial)
            if Perfil.GESTOR not in pessoa.perfis:
                raise PermissaoPersistencia("Perfil gestor necessário para gerar minuta")
            return pessoa

        def registrar_referencia(session):
            conferir_versao(session, gestor(session), comando)
            return RegistroMinuta(execucao_id=uuid4(), sessao=sessao, comando=comando).model_dump(mode="json"), False

        with recusas_da_minuta():
            with db.session() as session:
                pessoa = gestor(session)
            resultado = RepositorioOperacional(db)._idempotente(
                pessoa.id, OPERACAO_REGISTRO, chave, comando.model_dump(mode="json"), registrar_referencia, preparar=gestor)
        response.headers["Cache-Control"] = "no-store"
        return ReferenciaMinuta(execucao_id=resultado.dados["execucao_id"])

    @router.post("/interno/workflows/minutas-gerenciais", response_model=ReciboMinutaWorkflow,
                 dependencies=[Depends(_conferir_servico)])
    def executar(referencia: ReferenciaMinuta, response: Response, db=Depends(database)):
        with db.session() as session:
            linha = session.scalars(select(Idempotencia).where(
                Idempotencia.operacao == OPERACAO_REGISTRO,
                Idempotencia.resultado["execucao_id"].as_string() == str(referencia.execucao_id),
            )).one_or_none()
            if linha is None:
                raise HTTPException(404, "Execução de minuta gerencial inexistente.")
            registro = RegistroMinuta.model_validate(linha.resultado)
            # Logout, expiração ou perda do perfil entre o registro e a execução bloqueiam a geração.
            pessoa = autenticar_referencia_em_sessao(session, registro.sessao)
        with recusas_da_minuta():
            minuta = gerar_minuta(db, pessoa, registro.comando)
        response.headers["Cache-Control"] = "no-store"
        return ReciboMinutaWorkflow(execucao_id=registro.execucao_id, minuta=minuta)

    return router
