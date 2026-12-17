"""Formulários de cadastro de contas pela API06."""

import streamlit as st

from app.contracts.v1.enums import Perfil
from ui.conexao import ClienteAPI, FalhaConexao, IdentidadeAPI
from ui.sessao import CHAVE_SESSAO_API, SessaoAPI, usuario_atual
from ui.solicitacao import texto_seguro


PERFIL_CADASTRADO = {
    Perfil.GESTOR: Perfil.CIDADAO,
    Perfil.REVISOR_INDIVIDUAL: Perfil.REVISOR_INDIVIDUAL,
}


def formulario_criar_conta_cidadao() -> None:
    st.write("Escolha um usuário e uma senha para acessar a Área do cidadão.")
    st.caption("Solicitações vinculadas a um estudante exigem um vínculo verificado.")
    with st.form("autocadastro_cidadao", clear_on_submit=True):
        identificador = st.text_input("Usuário de acesso", max_chars=128, autocomplete="username").strip()
        nome = st.text_input("Nome de exibição", max_chars=120).strip()
        senha = st.text_input("Senha", type="password", max_chars=1024, autocomplete="new-password",
                              help="De 12 a 1024 caracteres.")
        confirmacao = st.text_input("Repita a senha", type="password", max_chars=1024, autocomplete="new-password")
        enviado = st.form_submit_button("Criar conta", type="primary", icon=":material/person_add:")
    if not enviado:
        return
    if not identificador or not nome:
        st.error("Informe o usuário de acesso e o nome de exibição.")
        return
    if len(senha) < 12 or senha != confirmacao:
        st.error("Digite uma senha com pelo menos 12 caracteres e repita a mesma senha.")
        return

    config = st.session_state["_config"]
    cliente = ClienteAPI(config.api_url, config.api_timeout)
    try:
        dados = cliente.enviar_json(
            "/api/v1/auth/cadastro-cidadao", {"usuario_id": identificador, "nome": nome, "senha": senha},
            token=None, status_esperado=201,
        )
        conta = IdentidadeAPI.model_validate(dados)
        if conta.id != identificador or conta.perfis != {Perfil.CIDADAO}:
            raise ValueError("A API confirmou outra conta.")
    except FalhaConexao as erro:
        st.error("Esse usuário já está cadastrado. Entre com sua conta ou escolha outro usuário."
                 if erro.status_http == 409 else erro.texto())
        return
    except ValueError:
        st.error("A API retornou uma confirmação inesperada. Confira o cadastro antes de tentar novamente.")
        return
    st.success("Conta criada. Volte para Entrar e use o usuário e a senha que você escolheu.")


def pagina_cadastro_usuarios() -> None:
    st.title("Cadastro de usuários")
    usuario = usuario_atual(st.session_state)
    sessao = st.session_state.get(CHAVE_SESSAO_API)
    perfil = PERFIL_CADASTRADO.get(usuario.perfil) if usuario else None
    if not perfil or not isinstance(sessao, SessaoAPI):
        st.error("Entre com um perfil autorizado para cadastrar uma conta.")
        return

    cidadao = perfil == Perfil.CIDADAO
    st.write("Cadastrar cidadão" if cidadao else "Cadastrar revisor individual")
    if not cidadao:
        st.caption("Cadastre somente integrantes autorizados a revisar solicitações e documentos individuais.")

    with st.form("cadastro_usuario", clear_on_submit=True):
        identificador = st.text_input("Usuário de acesso", max_chars=128)
        nome = st.text_input("Nome de exibição")
        vinculo = cidadao and st.checkbox(
            "Vínculo próprio de estudante maior verificado",
            help="Habilita pedidos em nome próprio. Informe o mesmo usuário como código do estudante.",
        )
        senha = st.text_input("Senha inicial", type="password", max_chars=1024, help="De 12 a 1024 caracteres.")
        confirmacao = st.text_input("Repita a senha inicial", type="password", max_chars=1024)
        enviado = st.form_submit_button("Cadastrar usuário", type="primary", icon=":material/person_add:")
    if not enviado:
        return
    if not identificador.strip() or not nome.strip():
        st.error("Informe o usuário de acesso e o nome de exibição.")
        return
    if len(senha) < 12 or senha != confirmacao:
        st.error("Digite uma senha com pelo menos 12 caracteres e repita a mesma senha.")
        return

    config = st.session_state["_config"]
    cliente = ClienteAPI(config.api_url, config.api_timeout)
    try:
        dados = cliente.enviar_json(
            "/api/v1/usuarios",
            {"usuario_id": identificador.strip(), "nome": nome.strip(), "perfil": perfil.value,
             "senha": senha, "estudante_maior_verificado": vinculo},
            token=sessao.token, status_esperado=201,
        )
        conta = IdentidadeAPI.model_validate(dados)
        if conta.id != identificador.strip() or conta.perfis != {perfil}:
            raise ValueError("A API confirmou outra conta.")
    except FalhaConexao as erro:
        st.error("Esse usuário já está cadastrado. Escolha outro identificador."
                 if erro.status_http == 409 else erro.texto())
        return
    except ValueError:
        st.error("A API retornou uma confirmação inesperada. Confira o cadastro antes de tentar novamente.")
        return
    st.success(f"Conta {texto_seguro(conta.id)} cadastrada. Entregue a senha inicial por um canal protegido.")
