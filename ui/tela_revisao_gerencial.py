"""UI07 (#28). Revisão de relatórios na área do gestor."""

import streamlit as st
from pydantic import ValidationError

from app.contracts.v1.enums import DecisaoRevisao
from ui import dashboard as painel
from ui import revisao_gerencial as regras
from ui.assistente import texto_seguro
from ui.conexao import FalhaConexao
from ui.sessao import usuario_atual
from ui.tela_dashboard import data_hora, mostrar_resumo, mostrar_visao

PREFIXO = "ui07_"
CHAVE_AVISO = PREFIXO + "aviso"
DECISOES = {
    DecisaoRevisao.APROVADA: "Aprovar",
    DecisaoRevisao.REPROVADA: "Reprovar",
    DecisaoRevisao.SOLICITAR_CORRECAO: "Pedir correção",
}


def executar(operacao, *args, confirmacao: str) -> None:
    try:
        item = operacao(*args)
    except ValidationError:
        st.error("A operação não gerou um registro válido. Confira o texto e a decisão.")
    except (regras.RevisaoGerencialErro, PermissionError) as erro:
        st.error(str(erro))
    except FalhaConexao as erro:
        if erro.status_http == 409:
            st.error("A decisão, a versão ou o estado do relatório mudou. Consulte a versão vigente.")
        else:
            st.error(erro.texto())
    else:
        versao = item if isinstance(item, int) else item.relatorio.versao
        st.session_state[CHAVE_AVISO] = confirmacao.format(versao=versao)
        st.rerun()


def mostrar_decisao(item: regras.VersaoGerencial) -> None:
    revisao = item.relatorio.revisao
    if revisao is None:
        st.caption("Aguardando decisão gerencial.")
        return
    st.markdown(
        f"**{painel.ROTULO_DECISAO[revisao.decisao]} · versão {revisao.versao}** · "
        f"{revisao.revisor_id} · {data_hora(revisao.instante)}"
    )
    st.markdown(f"Justificativa · {texto_seguro(revisao.justificativa)}")


def momento_publicacao(item: regras.VersaoGerencial) -> str:
    instante = data_hora(item.publicada_em)
    return f"{instante} · {item.publicada_por}" if item.publicada_por else instante


def rotulo_estado(relatorio, simulacao: bool) -> str:
    if simulacao and relatorio.situacao == "publicada":
        return "Publicada em simulação"
    return regras.ROTULO_ESTADO[relatorio.situacao]


def mostrar_publicacao(publicar, argumentos: tuple, item: regras.VersaoGerencial,
                       vigente: bool, chave: str, simulacao: bool) -> None:
    relatorio = item.relatorio
    modo = " em simulação" if simulacao else ""
    st.subheader("Publicação da versão")
    if item.publicada_em is not None:
        st.success(
            f"{relatorio.id} · versão {relatorio.versao} publicada{modo} em {momento_publicacao(item)}.",
            icon=":material/task_alt:",
        )
    elif not vigente or relatorio.situacao != "aprovada":
        st.info("A publicação exige aprovação da versão atual.", icon=":material/lock:")
    if st.button(
        f"Publicar relatório{modo}", type="primary", icon=":material/publish:",
        disabled=not vigente or relatorio.situacao != "aprovada",
        key=chave + "_publicar",
    ):
        executar(publicar, *argumentos, confirmacao="Versão {versao} publicada" + modo + ".")


def mostrar_minuta(
    fila: regras.FilaGerencial | regras.FilaGerencialAPI, referencia: int | str,
    item: regras.VersaoGerencial, vigente: bool,
) -> None:
    relatorio = item.relatorio
    simulacao = isinstance(fila, regras.FilaGerencial)
    argumentos = (referencia, relatorio.versao) if simulacao else (item,)
    chave = f"{PREFIXO}{referencia}_{relatorio.versao}_{item.sha256 or 'demo'}"
    with st.container(border=True):
        st.subheader("Texto da minuta")
        st.markdown(texto_seguro(relatorio.texto))
        st.caption(f"Referência da minuta inicial · {item.referencia_inicial}")

    if vigente:
        with st.expander("Editar minuta"):
            with st.form(chave + "_edicao"):
                texto = st.text_area("Texto da nova versão", relatorio.texto, height=175)
                motivo = st.text_area("Motivo da edição", height=90)
                editar = st.form_submit_button("Salvar como nova versão", icon=":material/save:")
            if editar:
                executar(fila.editar, *argumentos, texto, motivo,
                         confirmacao="Versão {versao} salva e encaminhada para nova revisão.")

    st.subheader("Decisão gerencial")
    if vigente and relatorio.revisao is None:
        with st.form(chave + "_decisao"):
            st.caption(f"Versão examinada · {relatorio.versao} ({relatorio.id})")
            decisao = st.radio("Decisão", list(DECISOES), format_func=DECISOES.__getitem__, index=None, horizontal=True)
            justificativa = st.text_area("Justificativa", height=100)
            decidir = st.form_submit_button("Registrar decisão", icon=":material/gavel:")
        if decidir:
            executar(fila.decidir, *argumentos, decisao, justificativa,
                     confirmacao="Decisão registrada para a versão {versao}.")
    else:
        mostrar_decisao(item)

    mostrar_publicacao(fila.publicar, argumentos, item, vigente, chave, simulacao)


def escolher_simulacao(fila: regras.FilaGerencial):
    st.warning(
        "Simulação local com dados fictícios. A minuta, as decisões e a publicação ficam nesta sessão.",
        icon=":material/science:",
    )
    previas = {
        item.numero: item for item in st.session_state.get(painel.CHAVE_SOLICITACOES, [])
        if item.simulacao and item.solicitante_id == fila.gestor_id
    }
    if not previas:
        st.info("No Dashboard gerencial, selecione um recorte e clique em Solicitar minuta gerencial.")
        return
    numero = st.selectbox(
        "Solicitação do Dashboard", sorted(previas, reverse=True),
        format_func=lambda n: f"Prévia nº {n} · {previas[n].descricao_recorte}", key=PREFIXO + "previa",
    )
    versoes = fila.versoes(numero)
    if not versoes:
        if st.button("Carregar minuta de teste", type="primary", key=PREFIXO + "carregar"):
            executar(fila.abrir, previas[numero], confirmacao="Minuta de teste carregada na versão {versao}.")
        return
    return numero, versoes


def escolher_relatorio(fila: regras.FilaGerencialAPI):
    opcoes = {item.id: item for item in fila.listar()}
    if not opcoes:
        st.info("Solicite uma minuta no Dashboard gerencial. A fila mostra os relatórios gerados pelo workflow.")
        return
    identificador = st.selectbox(
        "Relatório gerencial", list(opcoes),
        format_func=lambda chave: (
            f"{chave} · versão {opcoes[chave].versao} · corte em {data_hora(opcoes[chave].recorte.corte)}"
        ),
        key=PREFIXO + "relatorio",
    )
    return identificador, fila.versoes(identificador)


def pagina_revisao_gerencial() -> None:
    usuario = usuario_atual(st.session_state)
    st.title("Revisão do relatório")
    try:
        fila = regras.fila_da_sessao(st.session_state.get("_config"), usuario, st.session_state)
        simulacao = isinstance(fila, regras.FilaGerencial)
        selecao = escolher_simulacao(fila) if simulacao else escolher_relatorio(fila)
    except PermissionError as erro:
        st.error(str(erro), icon=":material/block:")
        return
    except regras.SessaoGerencialInvalida as erro:
        st.info(str(erro), icon=":material/info:")
        return
    except FalhaConexao as erro:
        st.error(erro.texto())
        return
    except ValidationError:
        st.error("A API devolveu um histórico incompatível com o contrato.")
        return
    except regras.RevisaoGerencialErro as erro:
        st.error(str(erro))
        return
    if selecao is None:
        return
    referencia, versoes = selecao
    if not versoes:
        st.error("Não há versões disponíveis para o relatório selecionado.")
        return
    if aviso := st.session_state.pop(CHAVE_AVISO, None):
        st.success(aviso, icon=":material/task_alt:")
    por_numero = {item.relatorio.versao: item for item in versoes}
    ultima = versoes[-1].relatorio.versao
    escolhida = st.selectbox(
        "Versão em exame", sorted(por_numero, reverse=True),
        format_func=lambda n: f"Versão {n}",
        key=f"{PREFIXO}versao_{referencia}_{ultima}",
    )
    vigente = escolhida == ultima
    if not vigente:
        st.warning(f"Versão desatualizada. Selecione a versão {ultima} para editar, decidir ou publicar.")
    item = por_numero[escolhida]
    relatorio = item.relatorio
    ind = relatorio.indicadores
    filtros = painel.filtros_do_recorte(ind)

    st.markdown(f"**{relatorio.id} · versão {relatorio.versao} · {rotulo_estado(relatorio, simulacao)}**")
    st.caption(
        f"Recorte: {filtros.descrever()} · Corte: {data_hora(ind.recorte.corte)} (exclusivo) · "
        f"Fuso: {ind.recorte.fuso} · Versão dos dados: {ind.versao_dados}"
    )
    if simulacao:
        st.caption(f"Fonte dos indicadores · Prévia nº {referencia} do Dashboard · {item.fonte_indicadores}")
    else:
        st.caption(f"Período exato · {data_hora(ind.recorte.inicio)} a {data_hora(ind.recorte.fim)} (fim exclusivo)")
        st.caption(f"Fonte dos indicadores · {item.fonte_indicadores}")

    minuta, indicadores, historico = st.tabs(["Minuta e decisão", "Indicadores do recorte", "Trilha de revisão"])
    with minuta:
        mostrar_minuta(fila, referencia, item, vigente)
    with indicadores:
        mostrar_resumo(ind)
        st.caption(
            f"Mediana até a entrega: {painel.formatar_mediana(ind.tempo_total)} · "
            f"Tempo ativo: {painel.formatar_mediana(ind.tempo_ativo)}"
        )
        for visao in painel.visoes(ind):
            mostrar_visao(visao, filtros)
    with historico:
        for versao in reversed(versoes):
            rel = versao.relatorio
            with st.container(border=True):
                st.markdown(f"**Versão {rel.versao} · {rotulo_estado(rel, simulacao)}**")
                if versao.edicao is None:
                    st.caption(f"Criada em {data_hora(rel.criado_em)}")
                else:
                    st.caption(f"Editada em {data_hora(rel.criado_em)} · {versao.edicao.editor_id}")
                    if versao.edicao.justificativa:
                        st.markdown(f"Motivo da edição · {texto_seguro(versao.edicao.justificativa)}")
                mostrar_decisao(versao)
                if versao.publicada_em is not None:
                    modo = " simulada" if simulacao else ""
                    st.caption(f"Publicação{modo} em {momento_publicacao(versao)}")
