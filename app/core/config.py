"""Configuracao externa com as tecnicas de Python 12 e 17."""

import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from app import __version__


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)

    app_name: str = Field(default="EduOrienta MT", min_length=1, max_length=80)
    cadastro_chave_origem: SecretStr | None = Field(default=None, min_length=32, max_length=128)
    app_env: Literal["local", "homologacao", "producao"] = "local"
    app_version: str = __version__
    app_commit: str = Field(default="local", pattern=r"^(local|[0-9a-f]{40})$")
    database_path: Path = Path("data/operacional.sqlite3")
    private_path: Path = Path("data/privado")
    n8n_chave_api: SecretStr | None = Field(default=None, min_length=32, max_length=128)
    n8n_orientacao_url: AnyHttpUrl | None = None
    n8n_chave_evento: SecretStr | None = Field(default=None, min_length=32, max_length=128)
    index_path: Path = Path("data/indice")
    # Catálogo de ensaio: troca o acervo do projeto por fontes fictícias e embeddings simulados.
    acervo_ficticio: Path | None = None

    @field_validator("n8n_orientacao_url")
    @classmethod
    def validar_url_da_orientacao(cls, url: AnyHttpUrl | None) -> AnyHttpUrl | None:
        if url is not None and (url.username or url.password or url.query or url.fragment):
            raise ValueError("A URL do webhook deve conter apenas o endereço e o caminho.")
        return url

    @model_validator(mode="after")
    def recusar_acervo_ficticio_em_producao(self):
        if self.acervo_ficticio is not None and self.app_env == "producao":
            raise ValueError("O acervo fictício não pode ser usado em produção.")
        return self


def read_settings() -> Settings:
    # O ambiente do processo tem prioridade sobre o arquivo local.
    load_dotenv(dotenv_path=".env", override=False)
    return Settings(
        app_name=os.getenv("EDUORIENTA_APP_NAME", "EduOrienta MT"),
        cadastro_chave_origem=os.getenv("EDUORIENTA_CADASTRO_CHAVE_ORIGEM") or None,
        app_env=os.getenv("EDUORIENTA_APP_ENV", "local"),
        app_commit=os.getenv("EDUORIENTA_APP_COMMIT", "local"),
        database_path=os.getenv("EDUORIENTA_DATABASE_PATH", "data/operacional.sqlite3"),
        private_path=os.getenv("EDUORIENTA_PRIVATE_PATH", "data/privado"),
        n8n_chave_api=os.getenv("EDUORIENTA_N8N_CHAVE_API") or None,
        n8n_orientacao_url=os.getenv("EDUORIENTA_N8N_ORIENTACAO_URL") or None,
        n8n_chave_evento=os.getenv("EDUORIENTA_N8N_CHAVE_EVENTO") or None,
        index_path=os.getenv("EDUORIENTA_INDEX_PATH", "data/indice"),
        acervo_ficticio=os.getenv("EDUORIENTA_ACERVO_FICTICIO") or None,
    )
