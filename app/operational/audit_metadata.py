"""Filtro de identificadores tecnicos; nao detecta todo segredo arbitrario."""

import re


# Mesmas familias verificadas por scripts/check_repository.py, sem importar
# ferramentas de desenvolvimento no processo da aplicacao.
TOKEN_LITERAL = re.compile(
    r"\bBearer\s+(?!\{\{|\$env)[A-Za-z0-9_.+/=-]{8,}"
    r"|\bsk-[A-Za-z0-9_-]{12,}|\bgh[pousr]_[A-Za-z0-9]{16,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{16,}", re.IGNORECASE,
)
SENSITIVE_PREFIXES = (
    "apikey", "accesstoken", "refreshtoken", "clientsecret", "password",
    "authorization", "privatekey", "secret", "token", "credentialdata", "bearer",
)


def technical_reference(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]", "", value.lower())
    if (TOKEN_LITERAL.search(value) or normalized.startswith(SENSITIVE_PREFIXES)
            or value.lower().startswith(("sk-", "github_pat_", "ghp_", "gho_", "ghu_", "ghs_", "ghr_"))):
        raise ValueError("Identificador tecnico nao pode conter credencial")
    return value
