"""Aplicacao minima da API01: health check e contratos v1."""

from typing import Literal
from uuid import uuid4

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel
from pydantic.json_schema import models_json_schema
from starlette.exceptions import HTTPException

from app.api.v1.contracts import router
from app.contracts.v1 import CONTRACTS, CONTRACT_VERSION
from app.core.config import Settings, read_settings
from app.core.errors import http_error_handler, request_validation_handler, unexpected_error_handler


class HealthCheck(BaseModel):
    status: Literal["ok"] = "ok"
    servico: str
    versao_api: str
    versao_contratos: str
    ambiente: str
    commit: str


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or read_settings()
    instance = FastAPI(
        title=config.app_name,
        version=config.app_version,
        description=(
            "Estrutura inicial da API01. Publica contratos e exemplos ficticios para integracao. "
            "As rotas de validacao nao implementam autenticacao, persistencia, RAG, OCR, "
            "revisao ou entrega de respostas; essas operacoes pertencem as tarefas seguintes."
        ),
        debug=False,
    )
    instance.state.settings = config
    instance.add_exception_handler(RequestValidationError, request_validation_handler)
    instance.add_exception_handler(HTTPException, http_error_handler)
    instance.add_exception_handler(Exception, unexpected_error_handler)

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
