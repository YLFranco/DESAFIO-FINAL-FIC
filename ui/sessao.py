"""Identidade da sessao, perfis e areas de navegacao.

A interface mostra ou oculta areas para orientar o uso; isso nao e controle de
acesso. Cada operacao deve ser autorizada pela API a partir do token emitido
na #8, nunca a partir do perfil guardado no navegador.
"""

from dataclasses import dataclass, replace
from typing import Literal, MutableMapping

from pydantic import SecretStr

from app.contracts.v1.enums import Perfil
from ui.conexao import ClienteAPI, FalhaConexao, IdentidadeAPI
from ui.config import UISettings

CHAVE_USUARIO = "usuario"
CHAVE_SESSAO_API = "_sessao_api"
CHAVE_AVISO_SESSAO = "_aviso_sessao"

ROTULO_PERFIL = {
    Perfil.CIDADAO: "Cidadão",
    Perfil.REVISOR_INDIVIDUAL: "Revisor",
    Perfil.GESTOR: "Gestor",
    Perfil.CURADOR: "Curador",
}

# Area exibida para cada perfil do contrato (D09). O curador nao tem area na UI01.
AREA_POR_PERFIL = {
    Perfil.CIDADAO: "cidadao",
    Perfil.REVISOR_INDIVIDUAL: "revisor",
    Perfil.GESTOR: "gestor",
}


@dataclass(frozen=True)
class Usuario:
    id: str
    nome: str
    perfil: Perfil
    origem: Literal["demo", "api"]
    perfis: tuple[Perfil, ...] = ()

    @property
    def rotulo_perfil(self) -> str:
        return ROTULO_PERFIL[self.perfil]

    @property
    def area(self) -> str | None:
        return AREA_POR_PERFIL.get(self.perfil)


# Mesmos atores ficticios da QA01 (tests/qa01/dados/perfis.json).
PERFIS_DEMO = (
    Usuario("QA-ATOR-A", "Cidadão A (fictício)", Perfil.CIDADAO, "demo"),
    Usuario("QA-ATOR-B", "Cidadão B (fictício)", Perfil.CIDADAO, "demo"),
    Usuario("QA-ATOR-R", "Revisor de teste (fictício)", Perfil.REVISOR_INDIVIDUAL, "demo"),
    Usuario("QA-ATOR-G", "Gestor de teste (fictício)", Perfil.GESTOR, "demo"),
)


@dataclass(frozen=True)
class SessaoAPI:
    token: SecretStr
    base_url: str
    usuario_id: str


def usuario_atual(estado: MutableMapping) -> Usuario | None:
    valor = estado.get(CHAVE_USUARIO)
    return valor if isinstance(valor, Usuario) else None


def entrar_demo(estado: MutableMapping, ator_id: str, config: UISettings) -> Usuario:
    if not config.perfis_demo or config.app_env != "local":
        raise PermissionError("Perfis fictícios estão desativados neste ambiente.")
    usuario = next((item for item in PERFIS_DEMO if item.id == ator_id), None)
    if usuario is None:
        raise ValueError("Perfil fictício desconhecido.")
    estado.clear()
    estado[CHAVE_USUARIO] = usuario
    return usuario


def entrar_api(estado: MutableMapping, cliente: ClienteAPI, identificador: str, senha: str) -> Usuario:
    """Abre uma sessão da API06 e guarda apenas a identidade e o token emitido."""
    if not identificador.strip() or not senha:
        raise ValueError("Informe o usuário e a senha.")
    resposta = cliente.entrar(identificador.strip(), senha)
    usuario = _usuario_api(resposta.usuario)
    sessao = SessaoAPI(resposta.access_token, cliente.base_url, usuario.id)
    estado.clear()
    estado[CHAVE_USUARIO] = usuario
    estado[CHAVE_SESSAO_API] = sessao
    return usuario


def _usuario_api(identidade: IdentidadeAPI, preferido: Perfil | None = None) -> Usuario:
    perfis = tuple(perfil for perfil in Perfil if perfil in identidade.perfis)
    perfil = preferido if preferido in perfis else perfis[0]
    return Usuario(identidade.id, identidade.nome, perfil, "api", perfis)


def revalidar_api(estado: MutableMapping, cliente: ClienteAPI) -> Usuario | None:
    """Confirma identidade e papéis no servidor antes de abrir uma página."""
    sessao = estado.get(CHAVE_SESSAO_API)
    anterior = usuario_atual(estado)
    if not isinstance(sessao, SessaoAPI):
        if anterior is not None and anterior.origem == "api":
            estado.clear()
            return None
        return anterior
    if sessao.base_url != cliente.base_url:
        _limpar(estado, "O endereço da API mudou. Entre novamente.")
        return None
    try:
        identidade = cliente.identidade(sessao.token)
    except FalhaConexao as erro:
        if erro.status_http not in {401, 403}:
            raise
        _limpar(estado, "Sua sessão expirou ou o acesso foi revogado. Entre novamente.")
        return None
    if identidade.id != sessao.usuario_id:
        _limpar(estado, "A API retornou uma identidade diferente da sessão. Entre novamente.")
        return None
    atual = _usuario_api(identidade, anterior.perfil if anterior else None)
    if anterior is None or anterior.perfis != atual.perfis:
        estado.clear()
        estado[CHAVE_SESSAO_API] = sessao
    estado[CHAVE_USUARIO] = atual
    return atual


def trocar_perfil(estado: MutableMapping, perfil: Perfil) -> None:
    usuario = usuario_atual(estado)
    sessao = estado.get(CHAVE_SESSAO_API)
    if usuario and isinstance(sessao, SessaoAPI) and perfil in usuario.perfis and perfil != usuario.perfil:
        estado.clear()
        estado[CHAVE_SESSAO_API] = sessao
        estado[CHAVE_USUARIO] = replace(usuario, perfil=perfil)


def _limpar(estado: MutableMapping, aviso: str | None) -> None:
    estado.clear()
    if aviso:
        estado[CHAVE_AVISO_SESSAO] = aviso


def sair(estado: MutableMapping, cliente: ClienteAPI | None = None) -> None:
    """Revoga a sessão da API quando disponível e limpa o estado local."""
    sessao = estado.get(CHAVE_SESSAO_API)
    aviso = None
    try:
        if isinstance(sessao, SessaoAPI) and cliente is not None and sessao.base_url == cliente.base_url:
            cliente.sair(sessao.token)
    except FalhaConexao as erro:
        if erro.status_http != 401:
            aviso = "Você saiu desta aba. A API não confirmou o encerramento da sessão no servidor."
    finally:
        _limpar(estado, aviso)
