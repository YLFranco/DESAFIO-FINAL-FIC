"""Envelope uniforme; erros nao devolvem payloads nem detalhes de excecoes."""

from uuid import UUID, uuid4

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from app.contracts.v1.enums import ErroCodigo
from app.contracts.v1.models import ErroV1


def correlation_id(request: Request) -> str:
    value = getattr(request.state, "correlation_id", None)
    return str(value if isinstance(value, UUID) else uuid4())


def error_response(request: Request, status: int, code: ErroCodigo, message: str, details=None, headers=None):
    identifier = correlation_id(request)
    return JSONResponse(
        status_code=status,
        content=ErroV1(
            codigo=code,
            mensagem=message,
            detalhes=details or [],
            correlacao_id=identifier,
        ).model_dump(mode="json"),
        headers={**(headers or {}), "X-Correlation-ID": identifier},
    )


def validation_details(exc: ValidationError | RequestValidationError) -> list[dict]:
    # input, ctx e URL podem conter o dado recebido ou objetos nao serializaveis.
    return [
        {
            "local": list(item["loc"]),
            "tipo": item["type"],
            "mensagem": item["msg"],
        }
        for item in exc.errors()
    ]


async def request_validation_handler(request: Request, exc: RequestValidationError):
    invalid_json = any(error["type"] == "json_invalid" for error in exc.errors())
    return error_response(
        request,
        422,
        ErroCodigo.JSON_INVALIDO if invalid_json else ErroCodigo.VALIDACAO_CONTRATO,
        "JSON invalido." if invalid_json else "A entrada nao atende ao contrato.",
        validation_details(exc),
    )


async def http_error_handler(request: Request, exc: HTTPException):
    if isinstance(exc.detail, dict) and "codigo" in exc.detail:
        return error_response(request, exc.status_code, exc.detail["codigo"], exc.detail["mensagem"], headers=exc.headers)
    mapping = {
        404: (ErroCodigo.ROTA_NAO_ENCONTRADA, "Rota nao encontrada."),
        405: (ErroCodigo.METODO_NAO_PERMITIDO, "Metodo nao permitido nesta rota."),
    }
    code, message = mapping.get(exc.status_code, (ErroCodigo.ERRO_INTERNO, "Falha na requisicao."))
    return error_response(request, exc.status_code, code, message, headers=exc.headers)


async def unexpected_error_handler(request: Request, exc: Exception):
    return error_response(request, 500, ErroCodigo.ERRO_INTERNO, "Falha interna da aplicacao.")
