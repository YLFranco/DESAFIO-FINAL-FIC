"""UI03 (#20): tela Minhas solicitacoes da area do cidadao."""

import streamlit as st
from pydantic import ValidationError

from ui import acompanhamento as acp
from ui import solicitacao as regras
from ui.conexao import FalhaConexao
from ui.sessao import usuario_atual
from ui.tela_solicitacao import mostrar_formatos, selecionar_anexos, tamanho_legivel

PREFIXO = "acp_"
CHAVE_AVISO = PREFIXO + "aviso"


def data_hora(valor) -> str:
    return valor.astimezone(acp.FUSO_CUIABA).strftime("%d/%m/%Y %H:%M")


def nome_protocolo(protocolo: str) -> str:
    referencia = acp.REFERENCIA_QA.get(protocolo)
    return f"{protocolo} ({referencia})" if referencia else protocolo


def prefixo_complemento(protocolo: str) -> str:
    return f"{PREFIXO}comp_{protocolo}_"


def limpar_complemento(estado, protocolo: str) -> None:
    prefixo = prefixo_complemento(protocolo)
    for chave in [item for item in estado.keys() if str(item).startswith(prefixo)]:
        del estado[chave]


def mostrar_lista(itens: list[acp.ProtocoloCidadao], rotular) -> None:
    linhas = "\n".join(
        f"| {rotular(item.protocolo)} | {regras.ROTULO_CATEGORIA[item.solicitacao.categoria]} | "
        f"{acp.ROTULO_SITUACAO[item.solicitacao.situacao]} | {data_hora(item.solicitacao.atualizada_em)} |"
        for item in itens
    )
    st.markdown("| Protocolo | Serviço | Situação | Última atualização |\n| --- | --- | --- | --- |\n" + linhas)


def mostrar_detalhe(item: acp.ProtocoloCidadao, rotular, *, consulta_real: bool) -> None:
    solicitacao = item.solicitacao
    st.subheader(f"Protocolo {rotular(item.protocolo)}")
    st.markdown(
        f"- Serviço: {regras.ROTULO_CATEGORIA[solicitacao.categoria]}\n"
        f"- Ano letivo: {solicitacao.ano_letivo or 'não se aplica'}\n"
        f"- Situação: **{acp.ROTULO_SITUACAO[solicitacao.situacao]}**\n"
        f"- Código do estudante: {regras.texto_seguro(solicitacao.titular_id)}\n"
        f"- Aberto em: {data_hora(solicitacao.criada_em)} · última atualização: {data_hora(solicitacao.atualizada_em)}"
    )
    with st.expander("Texto do pedido"):
        st.text(solicitacao.mensagem)

    st.markdown("#### Pendências")
    if not item.pendencias:
        st.caption("Nenhuma pendência registrada.")
    for pendencia in item.pendencias:
        rotulo = f"**{acp.ROTULO_PENDENCIA[pendencia.situacao]}**"
        if pendencia.situacao == "aberta":
            # O pedido de envio so aparece enquanto a pendencia esta aberta.
            st.warning(f"{rotulo} · {regras.texto_seguro(pendencia.descricao)}", icon=":material/assignment_late:")
        elif pendencia.situacao == "complemento_enviado":
            orientacao = ("O recebimento consta no histórico. Aguarde a conferência ou acrescente outro documento, se necessário."
                          if consulta_real else acp.ORIENTACAO_PENDENCIA[pendencia.situacao])
            st.info(f"{rotulo}  \n{orientacao}", icon=":material/hourglass_top:")
        else:
            st.success(f"{rotulo}  \n{acp.ORIENTACAO_PENDENCIA[pendencia.situacao]}", icon=":material/task_alt:")

    st.markdown("#### Anexos enviados")
    if not item.anexos:
        st.caption("Nenhum anexo enviado.")
    for anexo in item.anexos:
        st.markdown(
            f"- {regras.texto_seguro(anexo.nome_original)} · {regras.ROTULO_FORMATO[anexo.formato]} · "
            f"{tamanho_legivel(anexo.tamanho_bytes)} · recebido em {data_hora(anexo.recebido_em)}"
        )

    st.markdown("#### Histórico")
    st.markdown("\n".join(
        f"- {data_hora(evento.instante)} · {regras.texto_seguro(evento.descricao)}" for evento in item.historico
    ))

    st.markdown("#### Resposta")
    resposta = item.resposta_liberada
    if resposta is None:
        st.caption("Ainda não há resposta liberada. A resposta aparece aqui somente depois da revisão humana.")
    else:
        st.success(regras.texto_seguro(resposta.texto), icon=":material/mark_email_read:")
        for fonte in resposta.fontes:
            st.caption(f"Fonte: {regras.texto_seguro(fonte.titulo)} · {regras.texto_seguro(fonte.localizador)}")


def enviar_complemento(consulta, usuario, item: acp.ProtocoloCidadao, simulacao: bool) -> None:
    prefixo = prefixo_complemento(item.protocolo)
    st.markdown("#### Enviar complemento")
    st.write("Anexe o documento pedido na pendência. Ele entra neste mesmo protocolo; os anexos anteriores são mantidos.")
    mostrar_formatos()
    aceitos, recusados = selecionar_anexos(
        prefixo, "Documentos do complemento",
        "Selecione um ou mais arquivos. Um arquivo recusado não remove os demais.",
    )
    chave = st.session_state.setdefault(prefixo + "chave", regras.nova_chave_idempotencia())
    if not st.button("Enviar complemento", type="primary", icon=":material/upload_file:"):
        return
    anexos, erros = regras.preparar_anexos(aceitos)
    erros += [f"Remova o arquivo recusado «{regras.texto_seguro(arquivo.nome)}»." for arquivo in recusados]
    if not aceitos and not recusados:
        erros.append("Selecione ao menos um arquivo para o complemento.")
    if erros:
        st.error("Ainda não é possível enviar:\n\n" + "\n".join("- " + texto for texto in erros), icon=":material/error:")
        return
    mantida = " A seleção de arquivos foi mantida para nova tentativa."
    try:
        depois = consulta.complementar(item.protocolo, usuario.id, anexos, chave)
        if not isinstance(consulta, acp.ConsultaAPI):
            depois = acp.confirmar_complemento(item, depois, anexos)
    except acp.ConsultaIndisponivel as aviso:
        st.info(str(aviso) + mantida, icon=":material/info:")
        return
    except acp.AcessoNegado:
        st.error("Este protocolo não está disponível para o seu usuário.", icon=":material/block:")
        return
    except FalhaConexao as erro:
        st.error(erro.texto() + mantida, icon=":material/cloud_off:")
        return
    except (ValidationError, ValueError):
        st.error("A API ainda não confirmou o complemento completo. Confira os anexos do protocolo." + mantida,
                 icon=":material/error:")
        return
    limpar_complemento(st.session_state, item.protocolo)
    if simulacao:
        aviso = (f"Simulação: complemento anexado ao protocolo {depois.protocolo}, com {len(anexos)} arquivo(s). "
                 "Os anexos e o histórico anteriores foram mantidos. A conferência do novo documento "
                 "e a mudança de situação cabem à API.")
    else:
        aviso = f"Complemento recebido pela API no protocolo {depois.protocolo}."
    st.session_state[CHAVE_AVISO] = aviso
    st.rerun()


def pagina_minhas_solicitacoes() -> None:
    usuario = usuario_atual(st.session_state)
    # Defesa apenas de interface; a autorizacao efetiva e feita pela API.
    if usuario is None or usuario.area != "cidadao":
        st.error("Esta área não está disponível para o seu perfil.", icon=":material/block:")
        return
    config = st.session_state["_config"]
    st.title("Minhas solicitações")
    st.write("Acompanhe a situação dos seus protocolos, as pendências e as respostas já liberadas.")

    consulta = acp.criar_consulta(config, usuario, st.session_state)
    simulacao = isinstance(consulta, acp.SimulacaoLocal)
    consulta_real = isinstance(consulta, acp.ConsultaAPI)
    rotular = nome_protocolo if simulacao else str
    if simulacao:
        st.warning(
            "Simulação local: protocolos fictícios da QA01 (caso QA-C09), sem consulta à API. "
            "Nada é gravado; ao sair, a simulação recomeça.",
            icon=":material/science:",
        )
    aviso = st.session_state.pop(CHAVE_AVISO, None)
    if aviso:
        st.success(aviso, icon=":material/task_alt:")
    try:
        itens = acp.do_cidadao(consulta.listar(usuario.id), usuario.id)
    except acp.ConsultaIndisponivel as erro:
        st.info(str(erro), icon=":material/info:")
        return
    except FalhaConexao as erro:
        st.error(erro.texto(), icon=":material/cloud_off:")
        return
    except (ValidationError, ValueError):
        st.error("A resposta da API não pôde ser lida. Tente novamente mais tarde.", icon=":material/error:")
        return
    if not itens:
        st.info("Você ainda não tem solicitações registradas.", icon=":material/inbox:")
        return

    mostrar_lista(itens, rotular)
    por_protocolo = {item.protocolo: item for item in itens}
    escolhido = st.selectbox(
        "Abrir protocolo", list(por_protocolo), index=None, format_func=rotular,
        key=PREFIXO + "protocolo", placeholder="Escolha um protocolo",
    )
    if escolhido is None:
        return
    item = por_protocolo[escolhido]
    if consulta_real:
        try:
            item = consulta.detalhar(escolhido, usuario.id)
        except acp.AcessoNegado:
            st.error("Este protocolo não está disponível para o seu usuário.", icon=":material/block:")
            return
        except FalhaConexao as erro:
            st.error(erro.texto(), icon=":material/cloud_off:")
            return
        except (ValidationError, ValueError):
            st.error("O detalhe recebido da API não pôde ser lido.", icon=":material/error:")
            return
    with st.container(border=True):
        mostrar_detalhe(item, rotular, consulta_real=consulta_real)
        if item.aceita_complemento or (consulta_real and acp.pendencia_de_complemento(item) is not None):
            enviar_complemento(consulta, usuario, item, simulacao)
