"""Aplicacao minima da API01: health check e contratos v1."""

from contextlib import asynccontextmanager
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel
from pydantic.json_schema import models_json_schema
from starlette.exceptions import HTTPException

from app.agente.acervo import ConectorAcervo
from app.api.v1.contracts import router
from app.contracts.v1 import CONTRACTS, CONTRACT_VERSION
from app.core.config import Settings, read_settings
from app.core.errors import http_error_handler, request_validation_handler, unexpected_error_handler
from app.core.errors import error_response
from app.contracts.v1.enums import ErroCodigo
from app.persistence import Database, DatabaseError
from app.persistence.repository import ConflitoPersistencia, PermissaoPersistencia, RegistroNaoEncontrado, VinculoInvalido
from app.operational.auth import AcessoRecusado
from app.operational.files import ArquivoInvalido, ArquivosPrivados
from app.operational.limites_workflow import FalhaTransitoria, LimiteWorkflow
from app.operational.router import router as operational_router
from app.operational.router_review import build_review_router
from app.operational.dependencies import actor, database
from app.indicators.router import build_indicators_router
from app.indicators.router_workflow import build_minuta_workflow_router
from app.operational.router_audit import build_audit_router
from app.operational.router_despacho import build_despacho_router
from app.operational.router_orientacao import build_orientacao_router
from app.operational.router_workflow import build_workflow_router


class HealthCheck(BaseModel):
    status: Literal["ok"] = "ok"
    servico: str
    versao_api: str
    versao_contratos: str
    ambiente: str
    commit: str


def create_app(settings: Settings | None = None, *, conector_rag=None) -> FastAPI:
    config = settings or read_settings()
    operational_database = Database(config.database_path)
    acervo = ConectorAcervo(config)

    @asynccontextmanager
    async def lifespan(instance):
        try:
            yield
        finally:
            acervo.fechar()
            operational_database.close()

    instance = FastAPI(
        title=config.app_name,
        version=config.app_version,
        description=(
            "Contratos e exemplos ficticios da API01, operacoes autenticadas da API06, revisao humana da API07 e indicadores da API09. "
            "RAG, OCR e workflows possuem integracoes e tarefas proprias."
        ),
        debug=False,
        lifespan=lifespan,
    )
    instance.state.settings = config
    instance.state.operational_database = operational_database
    instance.state.private_files = ArquivosPrivados(config.private_path)
    instance.state.acervo = acervo
    instance.add_exception_handler(RequestValidationError, request_validation_handler)
    instance.add_exception_handler(HTTPException, http_error_handler)
    instance.add_exception_handler(Exception, unexpected_error_handler)

    async def operational_error(request, exc):
        if isinstance(exc, AcessoRecusado):
            return error_response(request, exc.status, ErroCodigo.VALIDACAO_CONTRATO, str(exc),
                                  headers={"WWW-Authenticate": "Bearer"} if exc.status == 401 else None)
        if isinstance(exc, ArquivoInvalido):
            return error_response(request, 422, ErroCodigo.ARQUIVO_INVALIDO, str(exc))
        if isinstance(exc, ConflitoPersistencia):
            return error_response(request, 409, ErroCodigo.VERSAO_DIVERGENTE, "Operacao conflitante com o estado registrado.")
        if isinstance(exc, (PermissaoPersistencia, VinculoInvalido, RegistroNaoEncontrado)):
            return error_response(request, 404, ErroCodigo.VALIDACAO_CONTRATO, "Recurso nao encontrado para este usuario.")
        if isinstance(exc, (FalhaTransitoria, LimiteWorkflow)):
            return error_response(request, 503, ErroCodigo.ERRO_INTERNO, "Atendimento interrompido durante o processamento.")
        return error_response(request, 503, ErroCodigo.ERRO_INTERNO, "O servico operacional ainda nao esta disponivel.")

    for kind in (AcessoRecusado, ArquivoInvalido, ConflitoPersistencia,
                 PermissaoPersistencia, VinculoInvalido, RegistroNaoEncontrado, DatabaseError,
                 FalhaTransitoria, LimiteWorkflow):
        instance.add_exception_handler(kind, operational_error)

    @instance.middleware("http")
    async def identify_request(request, call_next):
        # Identificador gerado aqui; nao confia no valor enviado pelo cliente.
        request.state.correlation_id = uuid4()
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = str(request.state.correlation_id)
        return response

    @instance.get("/health", response_model=HealthCheck, tags=["Funcionamento"], summary="Health check da aplicacao")
    def health_check():
        return HealthCheck(
            servico=config.app_name,
            versao_api=config.app_version,
            versao_contratos=CONTRACT_VERSION,
            ambiente=config.app_env,
            commit=config.app_commit,
        )

    instance.include_router(router)
    instance.include_router(operational_router)
    instance.include_router(build_review_router(actor, database))
    instance.include_router(build_indicators_router(actor, database))
    instance.include_router(build_minuta_workflow_router())
    instance.include_router(build_audit_router(actor, database))
    instance.include_router(build_workflow_router(conector_rag or acervo))
    instance.include_router(build_despacho_router(conector_rag or acervo))
    instance.include_router(build_orientacao_router(conector_rag or acervo))

    def openapi_with_contracts():
        if instance.openapi_schema is None:
            schema = get_openapi(
                title=instance.title,
                version=instance.version,
                description=instance.description,
                routes=instance.routes,
            )
            _, models = models_json_schema(
                [(model, "validation") for model in CONTRACTS.values()],
                ref_template="#/components/schemas/{model}",
            )
            schema.setdefault("components", {}).setdefault("schemas", {}).update(models.get("$defs", {}))
            instance.openapi_schema = schema
        return instance.openapi_schema

    instance.openapi = openapi_with_contracts
    return instance


app = create_app()
