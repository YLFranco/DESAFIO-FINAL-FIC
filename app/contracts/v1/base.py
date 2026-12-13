"""Tipos comuns; validação de dados não substitui autorização de negócio."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

CONTRACT_VERSION = "1.0.0"

Texto = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)]
Identificador = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=128)]
Protocolo = Annotated[str, StringConstraints(strict=True, pattern=r"^LAB-EDU-[0-9]{4,}$")]
HashSHA256 = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
Versao = Annotated[int, Field(strict=True, ge=1)]
Contagem = Annotated[int, Field(strict=True, ge=0)]
Positivo = Annotated[int, Field(strict=True, ge=1)]
AnoLetivo = Annotated[int, Field(strict=True, ge=1, le=9999)]
NumeroNaoNegativo = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
Proporcao = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]


def _data_hora_explicita(value: object) -> object:
    if not isinstance(value, (str, datetime)):
        raise ValueError("data/hora exige texto ISO 8601 com fuso ou datetime consciente")
    return value


def _data_explicita(value: object) -> object:
    if isinstance(value, datetime) or not isinstance(value, (str, date)):
        raise ValueError("data exige texto ISO 8601 de calendário ou date")
    return value


DataHora = Annotated[AwareDatetime, BeforeValidator(_data_hora_explicita)]
DataISO = Annotated[date, BeforeValidator(_data_explicita)]


class ModeloEstrito(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, validate_default=True)


class ContratoV1(ModeloEstrito):
    versao_contrato: Literal["1.0.0"] = CONTRACT_VERSION
