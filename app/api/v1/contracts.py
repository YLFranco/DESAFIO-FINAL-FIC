"""Catalogo, exemplos e validacao de contratos, sem efeitos operacionais."""

from importlib.resources import files
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from pydantic import ValidationError

from app.contracts.v1 import CONTRACTS, CONTRACT_VERSION
from app.contracts.v1.enums import ErroCodigo
from app.contracts.v1.models import ErroV1
from app.core.errors import error_response, validation_details

router = APIRouter(
    prefix="/api/v1/contratos",
    tags=["Contratos v1"],
    responses={404: {"model": ErroV1}, 422: {"model": ErroV1}, 500: {"model": ErroV1}},
)


def get_contract(name: str):
    model = CONTRACTS.get(name)
    if model is None:
        raise HTTPException(
            status_code=404,
            detail={"codigo": ErroCodigo.CONTRATO_NAO_ENCONTRADO, "mensagem": "Contrato nao encontrado."},
        )
    return model


@router.get("", summary="Listar contratos versionados")
def list_contracts():
    return {
        "versao_contratos": CONTRACT_VERSION,
        "finalidade": "Validacao estrutural; nao registra, processa ou aprova solicitacoes.",
        "contratos": [
            {
                "nome": name,
                "modelo": model.__name__,
                "schema": f"/api/v1/contratos/{name}/schema",
                "exemplo": f"/api/v1/contratos/{name}/exemplo",
                "validacao": f"/api/v1/contratos/{name}/validar",
            }
            for name, model in CONTRACTS.items()
        ],
    }


@router.get("/{nome}/schema", summary="Consultar JSON Schema de um contrato")
def contract_schema(nome: str):
    return get_contract(nome).model_json_schema()


@router.get("/{nome}/exemplo", summary="Consultar exemplo ficticio validado")
def contract_example(nome: str):
    model = get_contract(nome)
    resource = files("app.examples").joinpath("v1", nome + ".json")
    if not resource.is_file():
        raise HTTPException(
            status_code=404,
            detail={"codigo": ErroCodigo.CONTRATO_NAO_ENCONTRADO, "mensagem": "Exemplo nao disponivel para este contrato."},
        )
    # Um exemplo incorreto deve falhar como erro interno, sem ser entregue como valido.
    return model.model_validate_json(resource.read_text(encoding="utf-8")).model_dump(mode="json")


@router.post("/{nome}/validar", summary="Validar estrutura sem gravar ou executar a operacao")
def validate_contract(nome: str, request: Request, payload: dict[str, Any] = Body(...)):
    model = get_contract(nome)
    try:
        result = model.model_validate(payload)
    except ValidationError as exc:
        return error_response(
            request,
            422,
            ErroCodigo.VALIDACAO_CONTRATO,
            "A entrada nao atende ao contrato.",
            validation_details(exc),
        )
    return {
        "versao_contratos": CONTRACT_VERSION,
        "contrato": nome,
        "valido": True,
        "dados": result.model_dump(mode="json"),
    }
