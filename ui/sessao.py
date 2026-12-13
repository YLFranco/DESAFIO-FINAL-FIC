"""Identidade da sessao, perfis e areas de navegacao.

A interface mostra ou oculta areas para orientar o uso; isso nao e controle de
acesso. Cada operacao deve ser autorizada pela API a partir do token emitido
na #8, nunca a partir do perfil guardado no navegador.
"""

from dataclasses import dataclass
from typing import Literal, MutableMapping

from app.contracts.v1.enums import Perfil
from ui.conexao import ClienteAPI
from ui.config import UISettings

CHAVE_USUARIO = "usuario"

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


class LoginIndisponivel(Exception):
    """Login real ainda nao oferecido pela API (#8)."""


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
    """Ponto de integracao com o login da #8.

    Confere a conexao para dar uma mensagem util (FalhaConexao) e informa que
    a rota de autenticacao ainda nao existe. Credenciais nunca sao guardadas.
    """
    if not identificador.strip() or not senha:
        raise ValueError("Informe o usuário e a senha.")
    cliente.estado()
    raise LoginIndisponivel(
        "A API está disponível, mas o login ainda não foi implementado (Issue #8). "
        "Em ambiente local, ative os perfis fictícios para testar a navegação."
    )


def sair(estado: MutableMapping) -> None:
    """Remove identidade, mensagens e valores de formularios da sessao."""
    estado.clear()
