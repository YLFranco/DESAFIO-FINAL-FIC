"""Origem do cadastro enviada pela interface atrás do proxy autorizado."""

from hmac import compare_digest, digest
from ipaddress import ip_address

CABECALHO_ORIGEM = "X-EduOrienta-Cadastro-Origem"
CABECALHO_ASSINATURA = "X-EduOrienta-Cadastro-Assinatura"


def cabecalhos_origem(origem: str, chave: str) -> dict[str, str]:
    # Aceita um único endereço, sem lista de proxies nem identificador de zona.
    if "%" in origem:
        return {}
    try:
        endereco = ip_address(origem)
    except ValueError:
        return {}
    normalizada = str(getattr(endereco, "ipv4_mapped", None) or endereco)
    assinatura = digest(chave.encode(), f"cadastro:{normalizada}".encode(), "sha256").hex()
    return {CABECALHO_ORIGEM: normalizada, CABECALHO_ASSINATURA: assinatura}


def origem_conferida(origem: str, assinatura: str, chave: str) -> str | None:
    esperados = cabecalhos_origem(origem, chave)
    if esperados and compare_digest(assinatura.encode(), esperados[CABECALHO_ASSINATURA].encode()):
        return esperados[CABECALHO_ORIGEM]
    return None
