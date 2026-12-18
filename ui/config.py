"""Configuracao externa da interface, no mesmo padrao de app/core/config.py."""

import os
from typing import Literal
from urllib.parse import urlsplit

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

VERDADEIRO = {"1", "true", "sim", "yes", "on"}


class UISettings(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True, hide_input_in_errors=True)

    cadastro_chave_origem: SecretStr | None = Field(default=None, min_length=32, max_length=128)
    app_env: Literal["local", "homologacao", "producao"] = "local"
    api_url: str = "http://127.0.0.1:8000"
    api_timeout: float = Field(default=5.0, gt=0, le=30)
    # Perfis fictícios para a demonstração e os testes de navegação local.
    perfis_demo: bool = False

    @field_validator("api_url")
    @classmethod
    def validar_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("EDUORIENTA_API_URL deve ser uma URL http(s) com host.")
        try:
            # urlsplit so valida a porta quando parts.port e lido.
            parts.port
        except ValueError:
            porta = parts.netloc.rpartition(":")[2]
            raise ValueError(
                f"EDUORIENTA_API_URL tem porta invalida ({porta!r}); use um numero entre 0 e 65535."
            ) from None
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("EDUORIENTA_API_URL nao pode conter credenciais, consulta ou fragmento.")
        return value.rstrip("/")

    @model_validator(mode="after")
    def demo_somente_local(self):
        if self.perfis_demo and self.app_env != "local":
            raise ValueError("Perfis ficticios so podem ser ativados com EDUORIENTA_APP_ENV=local.")
        return self


def read_ui_settings() -> UISettings:
    # O ambiente do processo tem prioridade sobre o arquivo local.
    load_dotenv(dotenv_path=".env", override=False)
    return UISettings(
        cadastro_chave_origem=os.getenv("EDUORIENTA_CADASTRO_CHAVE_ORIGEM") or None,
        app_env=os.getenv("EDUORIENTA_APP_ENV", "local"),
        api_url=os.getenv("EDUORIENTA_API_URL", "http://127.0.0.1:8000"),
        api_timeout=os.getenv("EDUORIENTA_API_TIMEOUT", "5"),
        perfis_demo=os.getenv("EDUORIENTA_UI_PERFIS_DEMO", "false").strip().lower() in VERDADEIRO,
    )
