"""UI01: estrutura da interface Streamlit do EduOrienta MT.

Executar a partir da raiz do repositorio:
    python -m streamlit run ui/streamlit_app.py
"""

from pathlib import Path
import sys

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import streamlit as st  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from ui.conexao import ClienteAPI, EstadoAPI, FalhaConexao  # noqa: E402
from ui.config import UISettings, read_ui_settings  # noqa: E402
from ui.estilo import ARQUIVOS, CSS, RODAPE, cabecalho  # noqa: E402
from ui.sessao import (  # noqa: E402
    CHAVE_AVISO_SESSAO, PERFIS_DEMO, ROTULO_PERFIL, Usuario, entrar_api, entrar_demo, revalidar_api,
    sair, trocar_perfil, usuario_atual,
)
from ui.solicitacao import texto_seguro  # noqa: E402
from ui.tela_acompanhamento import pagina_minhas_solicitacoes  # noqa: E402
from ui.tela_assistente import pagina_assistente  # noqa: E402
from ui.tela_dashboard import pagina_dashboard  # noqa: E402
from ui.tela_revisao_gerencial import pagina_revisao_gerencial  # noqa: E402
from ui.tela_revisao import pagina_fila_revisao  # noqa: E402
from ui.tela_solicitacao import pagina_nova_solicitacao  # noqa: E402
from ui.tela_usuarios import formulario_criar_conta_cidadao, pagina_cadastro_usuarios  # noqa: E402


@st.cache_data(ttl=30, show_spinner="Verificando a conexão com a API…")
def consultar_api(base_url: str, timeout: float) -> tuple[EstadoAPI | None, str | None]:
    try:
        return ClienteAPI(base_url, timeout).estado(), None
    except FalhaConexao as erro:
        return None, erro.texto()


def configuracao() -> UISettings | None:
    try:
        return read_ui_settings()
    except ValidationError as erro:
        st.error("A interface não pode iniciar porque a configuração é inválida.", icon=":material/error:")
        for item in erro.errors():
            st.markdown("- " + str(item["msg"]).removeprefix("Value error, "))
        return None


def mostrar_estado_api(config: UISettings) -> None:
    estado, falha = consultar_api(config.api_url, config.api_timeout)
    if falha:
        st.error(falha, icon=":material/cloud_off:")
    elif not estado.contratos_compativeis:
        st.warning(
            f"A API usa contratos {estado.versao_contratos}, diferentes dos esperados por esta interface. "
            "Algumas telas podem não funcionar.",
            icon=":material/warning:",
        )
    else:
        st.success(f"API disponível · contratos {estado.versao_contratos}", icon=":material/cloud_done:")


def enviar_login(config: UISettings) -> None:
    estado = st.session_state
    identificador = estado.pop("_login_usuario", "")
    senha = estado.pop("_login_senha", "")
    try:
        entrar_api(estado, ClienteAPI(config.api_url, config.api_timeout), identificador, senha)
    except FalhaConexao as erro:
        estado["_login_falha"] = erro.texto()
    except ValueError as erro:
        estado["_login_falha"] = str(erro)


def pagina_entrar() -> None:
    config: UISettings = st.session_state["_config"]
    st.title("Entrar")
    st.write("Acesse a área correspondente ao seu perfil: cidadão, revisor ou gestor.")
    aviso = st.session_state.pop(CHAVE_AVISO_SESSAO, None)
    if aviso:
        st.warning(aviso, icon=":material/info:")
    mostrar_estado_api(config)

    with st.form("login", clear_on_submit=True, enter_to_submit=True):
        st.subheader("Login")
        st.text_input("Usuário", autocomplete="username", key="_login_usuario")
        st.text_input("Senha", type="password", autocomplete="current-password", key="_login_senha")
        st.form_submit_button("Entrar", type="primary", icon=":material/login:",
                              on_click=enviar_login, args=(config,))
    falha = st.session_state.pop("_login_falha", None)
    if falha:
        st.error(falha, icon=":material/error:")
    st.page_link(PAGINAS["criar_conta"], label="Criar conta de cidadão", icon=":material/person_add:")

    if config.perfis_demo:
        with st.form("login_demo"):
            st.subheader("Modo de desenvolvimento")
            st.caption("Perfis fictícios da QA01, sem senha. Use apenas para testar a navegação local.")
            ator = st.radio(
                "Perfil fictício",
                [item.id for item in PERFIS_DEMO],
                format_func=lambda valor: next(
                    f"{item.nome} · {item.rotulo_perfil}" for item in PERFIS_DEMO if item.id == valor
                ),
            )
            if st.form_submit_button("Entrar com perfil fictício", icon=":material/science:"):
                entrar_demo(st.session_state, ator, config)
                st.session_state["_config"] = config
                st.rerun()


def pagina_criar_conta() -> None:
    st.title("Criar conta de cidadão")
    formulario_criar_conta_cidadao()
    st.page_link(PAGINAS["entrar"], label="Voltar para Entrar", icon=":material/arrow_back:")


# Paginas registradas na execucao atual, para links internos (st.page_link).
PAGINAS = {}


def area(titulo: str, descricao: str, area_esperada: str, recursos: list[tuple[str, str, str]]) -> None:
    usuario = usuario_atual(st.session_state)
    # Defesa apenas de interface; a autorizacao efetiva e feita pela API.
    if usuario is None or usuario.area != area_esperada:
        st.error("Esta área não está disponível para o seu perfil.", icon=":material/block:")
        return
    with st.container(key="edu-inicio"):
        st.title(titulo)
        st.write(descricao)
    with st.container(key="edu-atalhos"):
        for coluna, (nome, texto, situacao) in zip(st.columns(len(recursos)), recursos):
            with coluna:
                st.markdown(f"**{nome}**")
                st.write(texto)
                if situacao in PAGINAS:
                    st.page_link(PAGINAS[situacao], label=f"Ir para {nome}", icon=":material/arrow_forward:")
                else:
                    st.caption(f"Em desenvolvimento · {situacao}")


def pagina_cidadao() -> None:
    area(
        "Área do cidadão",
        "Abra solicitações, acompanhe seus protocolos e tire dúvidas sobre os serviços escolares.",
        "cidadao",
        [
            ("Nova solicitação", "Descreva o pedido e envie documentos para conferência preliminar.", "nova_solicitacao"),
            ("Minhas solicitações", "Consulte a situação e as pendências dos seus protocolos e envie complementos.", "minhas_solicitacoes"),
            ("Assistente virtual", "Orientação geral com fontes identificadas e consulta dos seus protocolos.",
             "assistente"),
        ],
    )


def pagina_revisor() -> None:
    area(
        "Área do revisor",
        "Confira extrações, fontes e minutas antes de liberar qualquer resposta individual.",
        "revisor",
        [("Fila de revisão individual",
          "Conferir anexo, campos extraídos e fontes, editar a minuta e aprovar, reprovar ou pedir correção.",
          "fila_revisao")],
    )


def pagina_gestor() -> None:
    area(
        "Área do gestor",
        "Acompanhe indicadores do atendimento e revise a minuta do relatório gerencial.",
        "gestor",
        [
            ("Dashboard gerencial", "Cinco tabelas e cinco gráficos com filtros de período, serviço e situação.",
             "dashboard_gerencial"),
            ("Revisão do relatório", "Confira a minuta e os indicadores e registre a decisão por versão.",
             "revisao_gerencial"),
        ],
    )


def pagina_sem_area() -> None:
    usuario = usuario_atual(st.session_state)
    st.title("Perfil sem área nesta versão")
    st.write(f"O perfil {usuario.rotulo_perfil} ainda não possui telas na interface. Use Sair para trocar de conta.")


# Area -> paginas (chave, titulo, funcao, icone); a primeira e a pagina inicial.
PAGINAS_AREA = {
    "cidadao": [
        ("inicio", "Área do cidadão", pagina_cidadao, ":material/home:"),
        ("nova_solicitacao", "Nova solicitação", pagina_nova_solicitacao, ":material/edit_document:"),
        ("minhas_solicitacoes", "Minhas solicitações", pagina_minhas_solicitacoes, ":material/folder_open:"),
        ("assistente", "Assistente virtual", pagina_assistente, ":material/smart_toy:"),
    ],
    "revisor": [
        ("inicio", "Área do revisor", pagina_revisor, ":material/fact_check:"),
        ("fila_revisao", "Fila de revisão individual", pagina_fila_revisao, ":material/rule:"),
        ("cadastro_usuarios", "Cadastro de usuários", pagina_cadastro_usuarios, ":material/person_add:"),
    ],
    "gestor": [
        ("inicio", "Área do gestor", pagina_gestor, ":material/monitoring:"),
        ("dashboard_gerencial", "Dashboard gerencial", pagina_dashboard, ":material/bar_chart:"),
        ("revisao_gerencial", "Revisão do relatório", pagina_revisao_gerencial, ":material/assignment:"),
        ("cadastro_usuarios", "Cadastro de usuários", pagina_cadastro_usuarios, ":material/person_add:"),
    ],
}


def selecionar_perfil() -> None:
    trocar_perfil(st.session_state, st.session_state["_perfil_api"])


def barra_lateral(usuario: Usuario, cliente: ClienteAPI) -> None:
    with st.sidebar:
        st.markdown(f"**{texto_seguro(usuario.nome)}**  \nPerfil: {usuario.rotulo_perfil}")
        if usuario.origem == "demo":
            st.caption("Perfil fictício · modo de desenvolvimento")
        if len(usuario.perfis) > 1:
            st.selectbox("Trocar perfil", usuario.perfis, index=usuario.perfis.index(usuario.perfil),
                         format_func=ROTULO_PERFIL.__getitem__, key="_perfil_api", on_change=selecionar_perfil)
        st.button("Sair", icon=":material/logout:", on_click=sair, args=(st.session_state, cliente),
                  width="stretch", help="Encerra a sessão e limpa os dados desta aba.")


def main() -> None:
    st.set_page_config(page_title="EduOrienta MT", page_icon=":material/school:", layout="wide")
    st.logo(ARQUIVOS / "eduorienta-mt.svg", icon_image=ARQUIVOS / "eduorienta-icone.svg", size="large")
    st.html(CSS)
    topo = st.empty()
    config = configuracao()
    if config is None:
        topo.markdown(cabecalho("Configuração"), unsafe_allow_html=True)
        st.stop()
    cliente = ClienteAPI(config.api_url, config.api_timeout)
    try:
        usuario = revalidar_api(st.session_state, cliente)
    except FalhaConexao as erro:
        topo.markdown(cabecalho("Sessão"), unsafe_allow_html=True)
        st.title("Confirme sua sessão")
        st.error(erro.texto(), icon=":material/cloud_off:")
        st.button("Tentar novamente", icon=":material/refresh:")
        st.button("Sair", icon=":material/logout:", on_click=sair, args=(st.session_state, cliente))
        st.html(RODAPE)
        st.stop()
    st.session_state["_config"] = config

    PAGINAS.clear()
    if usuario is None:
        PAGINAS["entrar"] = st.Page(pagina_entrar, title="Entrar", icon=":material/login:", default=True)
        PAGINAS["criar_conta"] = st.Page(
            pagina_criar_conta, title="Criar conta de cidadão", icon=":material/person_add:", url_path="criar-conta",
        )
        pagina = st.navigation(list(PAGINAS.values()), position="hidden")
    else:
        barra_lateral(usuario, cliente)
        definicoes = PAGINAS_AREA.get(usuario.area, [("inicio", "Início", pagina_sem_area, ":material/person:")])
        for indice, (chave, titulo, funcao, icone) in enumerate(definicoes):
            if chave == "cadastro_usuarios" and usuario.origem != "api":
                continue
            PAGINAS[chave] = st.Page(funcao, title=titulo, icon=icone, default=indice == 0)
        pagina = st.navigation({"Atendimento": list(PAGINAS.values())})
    topo.markdown(cabecalho(pagina.title), unsafe_allow_html=True)
    pagina.run()
    st.html(RODAPE)


main()
