"""Identidade derivada exclusivamente da sessao validada no servidor."""

from fastapi import HTTPException, Request

from app.contracts.v1.enums import ErroCodigo
from app.persistence.database import DatabaseError
from .auth import AcessoRecusado, autenticar


def recusar(status, mensagem):
    return HTTPException(status, detail={"codigo": ErroCodigo.VALIDACAO_CONTRATO, "mensagem": mensagem},
                         headers={"WWW-Authenticate": "Bearer"} if status == 401 else None)


def database(request: Request):
    return request.app.state.operational_database


def token(request: Request):
    partes = request.headers.get("Authorization", "").split()
    if len(partes) != 2 or partes[0].lower() != "bearer":
        raise recusar(401, "Entre para acessar este recurso.")
    return partes[1]


def actor(request: Request):
    try:
        return autenticar(database(request), token(request))
    except AcessoRecusado as erro:
        raise recusar(erro.status, str(erro)) from None
    except DatabaseError:
        raise recusar(503, "O servico operacional ainda nao foi inicializado.") from None
