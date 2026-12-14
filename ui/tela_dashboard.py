"""UI06 (#26): Dashboard gerencial da area do gestor.

Layout segundo as aulas 10 e 11 de Engenharia de Dados: filtros no topo, cartoes
com os indicadores principais, depois os cinco pares grafico/tabela. A tela so
exibe valores do contrato IndicadoresV1 (ver ui/dashboard.py).
"""

from datetime import date

import altair as alt
import pandas as pd
import streamlit as st

from app.contracts.v1.enums import Categoria, Situacao
from ui import dashboard as dsh
from ui.acompanhamento import FUSO_CUIABA
from ui.conexao import FalhaConexao
from ui.sessao import usuario_atual

PREFIXO = "dash_"
CHAVE_PERIODO = PREFIXO + "periodo"
CHAVE_CATEGORIA = PREFIXO + "categoria"
CHAVE_SITUACAO = PREFIXO + "situacao"
PERIODO_PADRAO = (date(2026, 12, 11), date(2026, 12, 12))
TODOS = "todos"

# Paleta de referencia da skill de visualizacao (validada para series adjacentes no tema claro).
# A cor segue a situacao, nunca a posicao: filtrar nao repinta as barras que sobram.
COR_SERIE_UNICA = "#1D357F"  # cor da marca (ui/estilo.py)
COR_SITUACAO = {
    Situacao.RESPONDIDA: "#257de0",
    Situacao.AGUARDANDO_COMPLEMENTACAO: "#f47230",
    Situacao.EM_CORRECAO: "#00b894",
    Situacao.AGUARDANDO_REVISAO: "#f2a600",
    Situacao.RECEBIDA: "#ee7fac",
    Situacao.EM_PROCESSAMENTO: "#008a17",
    Situacao.APROVADA: "#6a4ce2",
    Situacao.REPROVADA: "#ec4647",
    Situacao.ERRO_PROCESSAMENTO: "#8a8a8a",
}
COR_TEMPO = {"Até a entrega": "#257de0", "Tempo ativo": "#f47230"}
EIXO = {"labelColor": "#5E6D83", "titleColor": "#5E6D83", "gridColor": "#DFE5F0", "domainColor": "#DFE5F0"}


def data_hora(valor) -> str:
    return valor.astimezone(FUSO_CUIABA).strftime("%d/%m/%Y %H:%M")


# --- Filtros --------------------------------------------------------------------------------

def aplicar_cenario(filtros: dsh.Filtros) -> None:
    st.session_state[CHAVE_PERIODO] = (filtros.inicio, filtros.ultimo_dia)
    st.session_state[CHAVE_CATEGORIA] = filtros.categoria.value if filtros.categoria else TODOS
    st.session_state[CHAVE_SITUACAO] = filtros.situacao.value if filtros.situacao else TODOS


def ler_filtros() -> dsh.Filtros | None:
    """Um unico recorte para as cinco visoes. Devolve None enquanto o periodo esta incompleto."""
    st.session_state.setdefault(CHAVE_PERIODO, PERIODO_PADRAO)
    colunas = st.columns([2, 2, 2])
    periodo = colunas[0].date_input("Período de abertura", key=CHAVE_PERIODO, format="DD/MM/YYYY",
                                    help="Dias inclusive, no fuso America/Cuiaba.")
    categoria = colunas[1].selectbox(
        "Serviço", [TODOS] + [item.value for item in Categoria], key=CHAVE_CATEGORIA,
        format_func=lambda valor: "Todos os serviços" if valor == TODOS else valor,
    )
    situacao = colunas[2].selectbox(
        "Situação no corte", [TODOS] + [item.value for item in Situacao], key=CHAVE_SITUACAO,
        format_func=lambda valor: "Todas as situações" if valor == TODOS
        else dsh.ROTULO_SITUACAO_GESTOR[Situacao(valor)],
    )
    if not isinstance(periodo, (tuple, list)) or len(periodo) != 2:
        st.info("Escolha o primeiro e o último dia do período.", icon=":material/date_range:")
        return None
    return dsh.Filtros.por_dias(
        periodo[0], periodo[1],
        None if categoria == TODOS else Categoria(categoria),
        None if situacao == TODOS else Situacao(situacao),
    )


def atalhos_simulacao(fonte: dsh.SimulacaoIndicadores) -> None:
    try:
        cenarios = fonte.cenarios()
    except dsh.FalhaCarga:
        return  # a falha aparece na consulta, logo abaixo
    with st.expander("Recortes simulados, conferidos com o gabarito da QA01"):
        for cenario in cenarios:
            colunas = st.columns([3, 1])
            colunas[0].markdown(f"**{cenario.id}** · {cenario.descricao}  \n{cenario.filtros.descrever()}")
            colunas[1].button("Aplicar", key=f"{PREFIXO}cenario_{cenario.id}", on_click=aplicar_cenario,
                              args=(cenario.filtros,))


# --- Cartoes, graficos e tabelas ------------------------------------------------------------

def mostrar_resumo(ind) -> None:
    colunas = st.columns(4)
    for coluna, (rotulo, valor, explicacao) in zip(colunas, dsh.resumo(ind)):
        with coluna.container(border=True):
            st.metric(rotulo, valor)
            st.caption(explicacao)


def grafico(visao: dsh.Visao) -> alt.Chart | None:
    dados = pd.DataFrame(visao.linhas)
    if visao.id == "volume_por_dia":
        base = alt.Chart(dados).encode(
            x=alt.X("dia:N", title="Dia de abertura", sort=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("quantidade:Q", title="Protocolos", axis=alt.Axis(tickMinStep=1)),
            tooltip=[alt.Tooltip("dia:N", title="Dia"), alt.Tooltip("quantidade:Q", title="Protocolos")],
        )
        grafico_ = (base.mark_line(color=COR_SERIE_UNICA, strokeWidth=2)
                    + base.mark_point(color=COR_SERIE_UNICA, filled=True, size=80, stroke="white", strokeWidth=2))
    elif visao.id == "servico_por_situacao":
        presentes = [item for item in Situacao if item.value in set(dados["codigo_situacao"])]
        grafico_ = alt.Chart(dados).mark_bar(cornerRadiusEnd=4, stroke="white", strokeWidth=2).encode(
            x=alt.X("servico:N", title="Serviço", axis=alt.Axis(labelAngle=0)),
            y=alt.Y("quantidade:Q", title="Protocolos", stack="zero", axis=alt.Axis(tickMinStep=1)),
            color=alt.Color("situacao:N", title="Situação", scale=alt.Scale(
                domain=[dsh.ROTULO_SITUACAO_GESTOR[item] for item in presentes],
                range=[COR_SITUACAO[item] for item in presentes])),
            order=alt.Order("codigo_situacao:N"),
            tooltip=[alt.Tooltip("servico:N", title="Serviço"), alt.Tooltip("situacao:N", title="Situação"),
                     alt.Tooltip("quantidade:Q", title="Protocolos")],
        )
    elif visao.id == "pendencias_por_motivo":
        grafico_ = alt.Chart(dados).mark_bar(cornerRadiusEnd=4, color=COR_SERIE_UNICA).encode(
            y=alt.Y("motivo:N", title="Motivo"),
            x=alt.X("quantidade:Q", title="Pendências abertas", axis=alt.Axis(tickMinStep=1)),
            tooltip=[alt.Tooltip("motivo:N", title="Motivo"), alt.Tooltip("quantidade:Q", title="Pendências")],
        )
    elif visao.id == "decisoes_individuais":
        grafico_ = alt.Chart(dados).mark_bar(cornerRadiusEnd=4, color=COR_SERIE_UNICA).encode(
            x=alt.X("decisao:N", title="Última decisão", sort=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("quantidade:Q", title="Protocolos", axis=alt.Axis(tickMinStep=1)),
            tooltip=[alt.Tooltip("decisao:N", title="Decisão"), alt.Tooltip("quantidade:Q", title="Protocolos")],
        )
    else:
        longo = pd.DataFrame([
            {"servico": linha["servico"], "medida": medida, "minutos": linha[chave], "texto": linha[texto]}
            for linha in visao.linhas
            for medida, chave, texto in (("Até a entrega", "total_min", "total"), ("Tempo ativo", "ativo_min", "ativo"))
            if linha[chave] is not None  # mediana nula nao vira barra de zero; a tabela mostra "nao calculavel"
        ])
        if longo.empty:
            return None
        grafico_ = alt.Chart(longo).mark_bar(cornerRadiusEnd=4).encode(
            x=alt.X("servico:N", title="Serviço", axis=alt.Axis(labelAngle=0)),
            xOffset=alt.XOffset("medida:N", sort=list(COR_TEMPO)),
            y=alt.Y("minutos:Q", title="Mediana (minutos)"),
            color=alt.Color("medida:N", title="Medida", sort=list(COR_TEMPO),
                            scale=alt.Scale(domain=list(COR_TEMPO), range=list(COR_TEMPO.values()))),
            tooltip=[alt.Tooltip("servico:N", title="Serviço"), alt.Tooltip("medida:N", title="Medida"),
                     alt.Tooltip("texto:N", title="Mediana")],
        )
    return grafico_.properties(height=260).configure_axis(**EIXO).configure_view(stroke=None)


def tabela(visao: dsh.Visao) -> pd.DataFrame:
    return pd.DataFrame([{rotulo: linha[chave] for chave, rotulo in visao.colunas.items()} for linha in visao.linhas])


def mostrar_visao(visao: dsh.Visao, filtros: dsh.Filtros) -> None:
    with st.container(border=True):
        st.subheader(visao.titulo)
        st.caption(f"Unidade: {visao.unidade} · Recorte: {filtros.descrever()}")
        st.markdown(visao.denominador)
        if visao.estado == "sem_dados" or not visao.linhas:
            st.info(visao.aviso, icon=":material/inbox:")
            return
        if visao.estado == "zero":
            st.caption(visao.aviso)
        coluna_grafico, coluna_tabela = st.columns([3, 2])
        with coluna_grafico:
            desenho = grafico(visao)
            if desenho is None:
                st.warning(visao.aviso or dsh.NAO_CALCULAVEL, icon=":material/functions:")
            else:
                st.altair_chart(desenho, width="stretch")
        with coluna_tabela:
            st.dataframe(tabela(visao), hide_index=True, width="stretch")


# --- Solicitacao de minuta ------------------------------------------------------------------

def mostrar_solicitacoes() -> None:
    solicitacoes = st.session_state.get(dsh.CHAVE_SOLICITACOES, [])
    if not solicitacoes:
        return
    st.markdown("#### Prévias de solicitação de minuta")
    for item in reversed(solicitacoes):
        with st.container(border=True):
            st.markdown(f"**Prévia nº {item.numero} · SIMULAÇÃO LOCAL** · solicitada em {data_hora(item.solicitada_em)}")
            st.warning(item.situacao_envio, icon=":material/science:")
            st.markdown(
                f"- Recorte: {item.descricao_recorte}\n"
                f"- Filtros: `{item.filtros}`\n"
                f"- Data de corte: {data_hora(item.corte)} (exclusiva, America/Cuiaba)\n"
                f"- Versão dos dados: {item.versao_dados}"
            )
            with st.expander("Indicadores exibidos (cópia enviada com a solicitação)"):
                st.json(item.indicadores, expanded=False)


def area_minuta(usuario, filtros, ind, simulacao: bool) -> None:
    st.markdown("### Minuta do relatório gerencial")
    st.write("A solicitação leva uma cópia do recorte, da data de corte, da versão dos dados e dos indicadores "
             "exibidos acima. Mudar os filtros depois não altera as solicitações já feitas.")
    disponivel = ind is not None and simulacao
    if st.button("Solicitar minuta gerencial", type="primary", icon=":material/description:",
                 disabled=not disponivel, key=PREFIXO + "solicitar"):
        item = dsh.solicitar_minuta(st.session_state, usuario.id, filtros, ind)
        st.success(f"Prévia nº {item.numero} registrada nesta sessão (simulação local, nada foi enviado).",
                   icon=":material/task_alt:")
    if not disponivel:
        st.caption("Disponível quando os indicadores do recorte estiverem carregados. O envio real depende "
                   "da API09 (#25) e da geração da minuta (#27).")
    mostrar_solicitacoes()


# --- Pagina ---------------------------------------------------------------------------------

def carregar(fonte, filtros):
    """Devolve (indicadores, None) ou (None, (tipo, mensagem)) sem deixar a excecao chegar a tela."""
    try:
        return dsh.consultar(fonte, filtros), None
    except dsh.RecorteNaoSimulado as aviso:
        return None, ("fora", str(aviso))
    except dsh.IndicadoresIndisponiveis as aviso:
        return None, ("pendente", str(aviso))
    except FalhaConexao as erro:
        return None, ("falha", erro.texto())
    except dsh.FalhaCarga as erro:
        return None, ("falha", f"Falha ao carregar os indicadores: {erro} Nenhum valor foi exibido.")


def pagina_dashboard() -> None:
    usuario = usuario_atual(st.session_state)
    # Defesa apenas de interface; a autorizacao efetiva e feita pela API.
    if usuario is None or usuario.area != "gestor":
        st.error("Esta área não está disponível para o seu perfil.", icon=":material/block:")
        return
    config = st.session_state["_config"]
    st.title("Dashboard gerencial")
    st.write("Indicadores do atendimento no recorte escolhido. Os mesmos filtros valem para as cinco visões.")

    fonte = dsh.criar_fonte(config, usuario, st.session_state)
    simulacao = isinstance(fonte, dsh.SimulacaoIndicadores)
    if simulacao:
        st.warning(
            "Simulação local: valores já calculados do caso fictício QA-IND-01 e dos recortes de conferência "
            "da QA01, sem consulta à API09 (#25). A tela não recalcula indicadores.",
            icon=":material/science:",
        )
        atalhos_simulacao(fonte)

    filtros = ler_filtros()
    ind = None
    if filtros is not None:
        ind, problema = carregar(fonte, filtros)
        if problema:
            tipo, mensagem = problema
            if tipo == "falha":
                st.error(mensagem, icon=":material/error:")
            elif tipo == "fora":
                st.warning(mensagem, icon=":material/filter_alt_off:")
            else:
                st.info(mensagem, icon=":material/info:")

    if ind is not None:
        st.caption(
            f"Recorte: {filtros.descrever()} · Corte: {data_hora(ind.recorte.corte)} (exclusivo) · "
            f"Fuso: {ind.recorte.fuso} · Versão dos dados: {ind.versao_dados} · "
            f"Gerado em: {data_hora(ind.gerados_em)} · Tempos em minutos"
        )
        mostrar_resumo(ind)
        st.caption(f"Mediana geral até a entrega: {dsh.formatar_mediana(ind.tempo_total)} · "
                   f"tempo ativo: {dsh.formatar_mediana(ind.tempo_ativo)}")
        for visao in dsh.visoes(ind):
            mostrar_visao(visao, filtros)
    area_minuta(usuario, filtros, ind, simulacao)
