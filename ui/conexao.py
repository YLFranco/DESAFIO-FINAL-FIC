"""Cliente HTTP minimo da API, com mensagens de falha compreensiveis.

Usa apenas a biblioteca padrao. Nenhum detalhe tecnico da excecao e exibido
ao usuario; o identificador de correlacao da API e repassado quando existir.
"""

import json
import re
import socket
from hashlib import sha256
from http.client import IncompleteRead
from typing import TYPE_CHECKING, Callable, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, urlopen
from uuid import UUID

from pydantic import BaseModel, Field, SecretStr, ValidationError, field_validator

from app.contracts.v1 import AnexoV1, CONTRACT_VERSION
from app.contracts.v1.base import DataHora, Identificador, Texto
from app.contracts.v1.enums import Perfil

if TYPE_CHECKING:
    from ui.solicitacao import AnexoEnvio


class FalhaConexao(Exception):
    """Falha ao falar com a API, com mensagem pronta para a interface."""

    def __init__(self, mensagem: str, correlacao_id: str | None = None, status_http: int | None = None):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.correlacao_id = correlacao_id
        self.status_http = status_http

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


class IdentidadeAPI(BaseModel):
    id: Identificador
    nome: Texto
    perfis: frozenset[Perfil] = Field(min_length=1)


class AutenticacaoAPI(BaseModel):
    access_token: SecretStr
    token_type: Literal["bearer"]
    expira_em: DataHora
    usuario: IdentidadeAPI

    @field_validator("access_token")
    @classmethod
    def validar_token(cls, token: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token.get_secret_value()):
            raise ValueError("Token da API06 inválido.")
        return token


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class ClienteAPI:
    def __init__(self, base_url: str, timeout: float, abrir: Callable | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._abrir = abrir or urlopen
        self._abrir_protegido = abrir or build_opener(ProxyHandler({}), SemRedirecionamento()).open

    def _ler(self, pedido: Request, *, protegido: bool = False, status_esperado: int | None = None) -> bytes:
        abrir = self._abrir_protegido if protegido else self._abrir
        try:
            with abrir(pedido, timeout=self.timeout) as resposta:
                if status_esperado is not None and resposta.status != status_esperado:
                    raise FalhaConexao("A API retornou uma confirmação inesperada.")
                return resposta.read()
        except HTTPError as erro:
            with erro:
                raise falha_http(erro, protegido=protegido) from None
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
        except (IncompleteRead, OSError):
            raise FalhaConexao("A conexão com a API foi interrompida. Tente novamente.") from None

    def _ler_json(self, pedido: Request, tipo: type, *, protegido: bool = False, status_esperado: int | None = None):
        corpo = self._ler(pedido, protegido=protegido, status_esperado=status_esperado)
        try:
            dados = json.loads(corpo)
        except (ValueError, UnicodeDecodeError):
            raise FalhaConexao("A API respondeu em um formato inesperado. Tente novamente mais tarde.") from None
        if not isinstance(dados, tipo):
            raise FalhaConexao("A API respondeu em um formato inesperado. Tente novamente mais tarde.")
        return dados

    def _objeto(self, pedido: Request, *, protegido: bool = False, status_esperado: int | None = None) -> dict:
        return self._ler_json(pedido, dict, protegido=protegido, status_esperado=status_esperado)

    def _obter_json(self, caminho: str, tipo: type, token: SecretStr | None):
        cabecalhos = {"Accept": "application/json"}
        if token is not None:
            cabecalhos["Authorization"] = f"Bearer {token.get_secret_value()}"
        pedido = Request(self.base_url + caminho, headers=cabecalhos)
        return self._ler_json(pedido, tipo, protegido=token is not None)

    def obter_json(self, caminho: str, *, token: SecretStr | None = None) -> dict:
        return self._obter_json(caminho, dict, token)

    def obter_lista_json(self, caminho: str, *, token: SecretStr) -> list:
        return self._obter_json(caminho, list, token)

    def baixar_anexo(self, anexo_id: str, *, token: SecretStr) -> bytes:
        caminho = f"/api/v1/anexos/{quote(anexo_id, safe='')}/conteudo"
        pedido = Request(self.base_url + caminho, headers={
            "Accept": "application/octet-stream", "Authorization": f"Bearer {token.get_secret_value()}",
        })
        return self._ler(pedido, protegido=True, status_esperado=200)

    def enviar_json(
        self, caminho: str, dados: dict, *, status_esperado: int, token: SecretStr | None = None,
        cabecalhos_extras: dict[str, str] | None = None,
    ) -> dict:
        cabecalhos = {"Accept": "application/json", "Content-Type": "application/json", **(cabecalhos_extras or {})}
        if token is not None:
            cabecalhos["Authorization"] = f"Bearer {token.get_secret_value()}"
        pedido = Request(
            self.base_url + caminho, data=json.dumps(dados).encode("utf-8"), method="POST",
            headers=cabecalhos,
        )
        return self._objeto(pedido, protegido=True, status_esperado=status_esperado)

    def estado(self) -> EstadoAPI:
        try:
            return EstadoAPI.model_validate(self.obter_json("/health"))
        except ValidationError:
            raise FalhaConexao(
                "O serviço respondeu, mas não parece ser a API do EduOrienta MT. Confira o endereço configurado."
            ) from None

    def entrar(self, usuario_id: str, senha: str) -> AutenticacaoAPI:
        pedido = Request(
            self.base_url + "/api/v1/auth/login",
            data=json.dumps({"usuario_id": usuario_id, "senha": senha}).encode("utf-8"),
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            return AutenticacaoAPI.model_validate(self._objeto(pedido, protegido=True))
        except FalhaConexao as erro:
            if erro.status_http == 401:
                raise FalhaConexao("Usuário ou senha inválidos.", erro.correlacao_id, erro.status_http) from None
            raise
        except ValidationError:
            raise FalhaConexao("A API retornou uma sessão inválida. Confira a configuração e tente novamente.") from None

    def identidade(self, token: SecretStr) -> IdentidadeAPI:
        try:
            return IdentidadeAPI.model_validate(self.obter_json("/api/v1/auth/me", token=token))
        except ValidationError:
            raise FalhaConexao("A API retornou uma identidade inválida. Tente novamente mais tarde.") from None

    def sair(self, token: SecretStr) -> None:
        pedido = Request(self.base_url + "/api/v1/auth/logout", method="POST",
                         headers={"Authorization": f"Bearer {token.get_secret_value()}"})
        self._ler(pedido, protegido=True, status_esperado=204)

    def enviar_anexo(
        self, protocolo: str, anexo: "AnexoEnvio", *, token: SecretStr, escopo_reenvio: str | None = None,
    ) -> AnexoV1:
        consulta = urlencode({"nome": anexo.nome_original, "formato": anexo.formato.value})
        url = f"{self.base_url}/api/v1/solicitacoes/{quote(protocolo, safe='')}/anexos?{consulta}"
        identidade = [anexo.nome_original, anexo.formato.value, anexo.sha256]
        if escopo_reenvio is not None:
            identidade.append(escopo_reenvio)
        chave = "UI-" + sha256(json.dumps(identidade).encode("utf-8")).hexdigest()
        pedido = Request(
            url, data=anexo.conteudo, method="POST",
            headers={"Accept": "application/json", "Content-Type": anexo.tipo_mime,
                     "Authorization": f"Bearer {token.get_secret_value()}",
                     "X-Content-SHA256": anexo.sha256, "Idempotency-Key": chave},
        )
        try:
            confirmado = AnexoV1.model_validate(self._objeto(pedido, protegido=True))
        except ValidationError:
            raise FalhaConexao("A API retornou dados inválidos para o anexo.") from None
        if (confirmado.protocolo != protocolo or confirmado.nome_original != anexo.nome_original
                or confirmado.formato != anexo.formato or confirmado.tamanho_bytes != anexo.tamanho_bytes
                or confirmado.sha256 != anexo.sha256):
            raise FalhaConexao("A confirmação da API diverge do arquivo enviado.")
        return confirmado


def falha_http(erro: HTTPError, *, protegido: bool = False) -> FalhaConexao:
    """Converte o envelope ErroV1 da API em mensagem legivel."""
    correlacao = erro.headers.get("X-Correlation-ID") if erro.headers else None
    try:
        envelope = json.loads(erro.read())
        correlacao = envelope.get("correlacao_id") or correlacao
    except (ValueError, UnicodeDecodeError, AttributeError, IncompleteRead, OSError):
        envelope = None
    if erro.code >= 500:
        mensagem = "A API encontrou uma falha interna e não concluiu o pedido. Tente novamente mais tarde."
    elif erro.code == 404:
        mensagem = "O recurso pedido não existe nesta versão da API. A interface e a API podem estar desatualizadas."
    elif erro.code in {401, 403}:
        mensagem = "Acesso não autorizado pela API. Entre novamente ou confira o seu perfil."
    elif protegido and erro.code == 429:
        mensagem = "Muitas tentativas. Aguarde alguns instantes e tente novamente."
    elif not protegido and isinstance(envelope, dict) and isinstance(envelope.get("mensagem"), str):
        mensagem = "A API recusou o pedido: " + envelope["mensagem"]
    else:
        mensagem = f"A API recusou o pedido (código HTTP {erro.code})."
    correlacao = correlacao if isinstance(correlacao, str) else None
    if protegido and correlacao is not None:
        try:
            correlacao = str(UUID(correlacao))
        except ValueError:
            correlacao = None
    return FalhaConexao(mensagem, correlacao, erro.code)
