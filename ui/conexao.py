"""Cliente HTTP minimo da API, com mensagens de falha compreensiveis.

Usa apenas a biblioteca padrao. Nenhum detalhe tecnico da excecao e exibido
ao usuario; o identificador de correlacao da API e repassado quando existir.
"""

import json
import socket
from typing import Callable, Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ValidationError

from app.contracts.v1 import CONTRACT_VERSION


class FalhaConexao(Exception):
    """Falha ao falar com a API, com mensagem pronta para a interface."""

    def __init__(self, mensagem: str, correlacao_id: str | None = None):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.correlacao_id = correlacao_id

    def texto(self) -> str:
        if self.correlacao_id:
            return f"{self.mensagem} Código para suporte: {self.correlacao_id}."
        return self.mensagem


class EstadoAPI(BaseModel):
    """Resposta de GET /health (HealthCheck da API01, #2)."""

    status: Literal["ok"]
    servico: str
    versao_api: str
    versao_contratos: str
    ambiente: str
    commit: str

    @property
    def contratos_compativeis(self) -> bool:
        return self.versao_contratos == CONTRACT_VERSION


class ClienteAPI:
    def __init__(self, base_url: str, timeout: float, abrir: Callable = urlopen):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._abrir = abrir

    def obter_json(self, caminho: str) -> dict:
        pedido = Request(self.base_url + caminho, headers={"Accept": "application/json"})
        try:
            with self._abrir(pedido, timeout=self.timeout) as resposta:
                corpo = resposta.read()
        except HTTPError as erro:
            raise falha_http(erro) from None
        except (TimeoutError, socket.timeout):
            raise FalhaConexao(
                f"A API demorou mais de {self.timeout:g} segundos para responder. "
                "Aguarde alguns instantes e tente novamente."
            ) from None
        except URLError as erro:
            if isinstance(erro.reason, (TimeoutError, socket.timeout)):
                raise FalhaConexao(
                    f"A API demorou mais de {self.timeout:g} segundos para responder. "
                    "Aguarde alguns instantes e tente novamente."
                ) from None
            raise FalhaConexao(
                f"Não foi possível conectar à API do EduOrienta MT em {self.base_url}. "
                "Verifique se o serviço está em execução e se o endereço está correto."
            ) from None
        except OSError:
            raise FalhaConexao("A conexão com a API foi interrompida. Tente novamente.") from None
        try:
            dados = json.loads(corpo)
        except (ValueError, UnicodeDecodeError):
            raise FalhaConexao("A API respondeu em um formato inesperado. Tente novamente mais tarde.") from None
        if not isinstance(dados, dict):
            raise FalhaConexao("A API respondeu em um formato inesperado. Tente novamente mais tarde.")
        return dados

    def estado(self) -> EstadoAPI:
        try:
            return EstadoAPI.model_validate(self.obter_json("/health"))
        except ValidationError:
            raise FalhaConexao(
                "O serviço respondeu, mas não parece ser a API do EduOrienta MT. Confira o endereço configurado."
            ) from None


def falha_http(erro: HTTPError) -> FalhaConexao:
    """Converte o envelope ErroV1 da API em mensagem legivel."""
    correlacao = erro.headers.get("X-Correlation-ID") if erro.headers else None
    try:
        envelope = json.loads(erro.read())
        correlacao = envelope.get("correlacao_id") or correlacao
    except (ValueError, UnicodeDecodeError, AttributeError, OSError):
        envelope = None
    if erro.code >= 500:
        mensagem = "A API encontrou uma falha interna e não concluiu o pedido. Tente novamente mais tarde."
    elif erro.code == 404:
        mensagem = "O recurso pedido não existe nesta versão da API. A interface e a API podem estar desatualizadas."
    elif erro.code in {401, 403}:
        mensagem = "Acesso não autorizado pela API. Entre novamente ou confira o seu perfil."
    elif isinstance(envelope, dict) and isinstance(envelope.get("mensagem"), str):
        mensagem = "A API recusou o pedido: " + envelope["mensagem"]
    else:
        mensagem = f"A API recusou o pedido (código HTTP {erro.code})."
    return FalhaConexao(mensagem, correlacao if isinstance(correlacao, str) else None)
