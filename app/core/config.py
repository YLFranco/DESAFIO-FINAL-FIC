"""Configuracao externa com as tecnicas de Python 12 e 17."""

import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app import __version__


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    app_name: str = Field(default="EduOrienta MT", min_length=1, max_length=80)
    app_env: Literal["local", "homologacao", "producao"] = "local"
    app_version: str = __version__
    app_commit: str = Field(default="local", pattern=r"^(local|[0-9a-f]{40})$")
    database_path: Path = Path("data/operacional.sqlite3")
    private_path: Path = Path("data/privado")
    workflow_orientacoes: Path | None = None
    workflow_token: SecretStr | None = Field(default=None, min_length=32, max_length=256)
    workflow_chamadas: int = Field(default=12, ge=1, le=48)
    workflow_duracao_s: int = Field(default=45, ge=1, le=120)
    workflow_timeout_s: int = Field(default=15, ge=1, le=120)
    workflow_tentativas: int = Field(default=2, ge=1, le=3)


def read_settings() -> Settings:
    # O ambiente do processo tem prioridade sobre o arquivo local.
    load_dotenv(dotenv_path=".env", override=False)
    return Settings(
        app_name=os.getenv("EDUORIENTA_APP_NAME", "EduOrienta MT"),
        app_env=os.getenv("EDUORIENTA_APP_ENV", "local"),
        app_commit=os.getenv("EDUORIENTA_APP_COMMIT", "local"),
        database_path=os.getenv("EDUORIENTA_DATABASE_PATH", "data/operacional.sqlite3"),
        private_path=os.getenv("EDUORIENTA_PRIVATE_PATH", "data/privado"),
        workflow_orientacoes=os.getenv("EDUORIENTA_WORKFLOW_ORIENTACOES") or None,
        workflow_token=os.getenv("EDUORIENTA_WORKFLOW_TOKEN") or None,
        workflow_chamadas=os.getenv("EDUORIENTA_WORKFLOW_CHAMADAS", "12"),
        workflow_duracao_s=os.getenv("EDUORIENTA_WORKFLOW_DURACAO_S", "45"),
        workflow_timeout_s=os.getenv("EDUORIENTA_WORKFLOW_TIMEOUT_S", "15"),
        workflow_tentativas=os.getenv("EDUORIENTA_WORKFLOW_TENTATIVAS", "2"),
    )
