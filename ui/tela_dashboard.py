"""UI06 (#26): Dashboard gerencial da area do gestor.

Painel da branch prototipo com filtros, cartões e cinco pares gráfico/tabela.
A tela exibe os valores do contrato IndicadoresV1 (ver ui/dashboard.py): da API09
para o gestor autenticado, ou de QA-IND-01 para o perfil fictício em demo local.
Uma única consulta por execução alimenta cartões, gráficos e tabelas.
"""

from datetime import date

import altair as alt
import pandas as pd
import streamlit as st

from app.contracts.v1.enums import Categoria, Situacao
from ui import dashboard as dsh
from ui.conexao import FalhaConexao
from ui.estilo import CORES, FONTE
from ui.sessao import usuario_atual

PREFIXO = "dash_"
CHAVE_PERIODO = PREFIXO + "periodo"
CHAVE_CATEGORIA = PREFIXO + "categoria"
CHAVE_SITUACAO = PREFIXO + "situacao"
PERIODO_PADRAO = (date(2026, 12, 11), date(2026, 12, 12))
TODOS = "todos"

# A cor é fixa por situação, inclusive quando um filtro reduz as séries.
COR_SITUACAO = {
    Situacao.RESPONDIDA: CORES["green"],
    Situacao.AGUARDANDO_COMPLEMENTACAO: CORES["amber"],
    Situacao.EM_CORRECAO: "#C36C20",
    Situacao.AGUARDANDO_REVISAO: CORES["review"],
    Situacao.RECEBIDA: CORES["muted"],
    Situacao.EM_PROCESSAMENTO: CORES["blue"],
    Situacao.APROVADA: "#14796C",
    Situacao.REPROVADA: CORES["red"],
    Situacao.ERRO_PROCESSAMENTO: "#764D60",
}
COR_DECISAO = {
    "Aprovada": CORES["green"],
    "Reprovada": CORES["red"],
    "Pedido de correção": CORES["amber"],
    "Sem decisão": CORES["muted"],
}
COR_TEMPO = {"Até a entrega": CORES["brand"], "Tempo ativo": CORES["accent"]}
EIXO = {
    "labelColor": CORES["muted"], "titleColor": CORES["ink_soft"],
    "gridColor": CORES["line_light"], "domainColor": CORES["line"],
}


def data_hora(valor) -> str:
    return valor.astimezone(dsh.FUSO_CUIABA).strftime("%d/%m/%Y %H:%M")


# --- Filtros --------------------------------------------------------------------------------

def aplicar_cenario(filtros: dsh.Filtros) -> None:
    st.session_state[CHAVE_PERIODO] = (filtros.inicio, filtros.ultimo_dia)
    st.session_state[CHAVE_CATEGORIA] = filtros.categoria.value if filtros.categoria else TODOS
    st.session_state[CHAVE_SITUACAO] = filtros.situacao.value if filtros.situacao else TODOS


def ler_filtros(periodo_padrao: tuple[date, date] = PERIODO_PADRAO) -> dsh.Filtros | None:
    """Um unico recorte para as cinco visoes. Devolve None enquanto o periodo esta incompleto."""
    st.session_state.setdefault(CHAVE_PERIODO, periodo_padrao)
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
    icones = ("folder_open", "task_alt", "assignment_late", "fact_check")
    with st.container(key="edu-kpis"):
        for coluna, (rotulo, valor, explicacao), icone in zip(st.columns(4), dsh.resumo(ind), icones):
            with coluna:
                st.metric(f":material/{icone}: {rotulo}", valor)
                st.caption(explicacao)


def grafico(visao: dsh.Visao) -> alt.Chart | None:
    dados = pd.DataFrame(visao.linhas)
    if visao.id == "volume_por_dia":
        base = alt.Chart(dados).encode(
            x=alt.X("dia:N", title="Dia de abertura", sort=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("quantidade:Q", title="Protocolos", axis=alt.Axis(tickMinStep=1)),
            tooltip=[alt.Tooltip("dia:N", title="Dia"), alt.Tooltip("quantidade:Q", title="Protocolos")],
        )
        grafico_ = (
            base.mark_line(color=CORES["brand"], strokeWidth=3)
            + base.mark_point(color=CORES["accent_dark"], filled=True, size=80, stroke="white", strokeWidth=2)
        )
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
        grafico_ = alt.Chart(dados).mark_bar(cornerRadiusEnd=4, color=CORES["amber"]).encode(
            y=alt.Y("motivo:N", title="Motivo"),
            x=alt.X("quantidade:Q", title="Pendências abertas", axis=alt.Axis(tickMinStep=1)),
            tooltip=[alt.Tooltip("motivo:N", title="Motivo"), alt.Tooltip("quantidade:Q", title="Pendências")],
        )
    elif visao.id == "decisoes_individuais":
        grafico_ = alt.Chart(dados).mark_bar(cornerRadiusEnd=4).encode(
            y=alt.Y("decisao:N", title="Última decisão", sort=None),
            x=alt.X("quantidade:Q", title="Protocolos", axis=alt.Axis(tickMinStep=1)),
            color=alt.Color("decisao:N", legend=None,
                            scale=alt.Scale(domain=list(COR_DECISAO), range=list(COR_DECISAO.values()))),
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
    return (
        grafico_.properties(height=210)
        .configure(font=FONTE, background=CORES["surface"])
        .configure_axis(**EIXO)
        .configure_legend(orient="bottom", columns=2, labelLimit=225,
                          titleColor=CORES["ink_soft"], labelColor=CORES["muted"])
        .configure_view(stroke=None)
    )


def tabela(visao: dsh.Visao) -> pd.DataFrame:
    return pd.DataFrame([{rotulo: linha[chave] for chave, rotulo in visao.colunas.items()} for linha in visao.linhas])


def mostrar_visao(visao: dsh.Visao, filtros: dsh.Filtros) -> None:
    st.subheader(visao.titulo)
    st.caption(f"Unidade: {visao.unidade} · Recorte: {filtros.descrever()}")
    st.markdown(visao.denominador)
    if visao.estado == "sem_dados" or not visao.linhas:
        st.info(visao.aviso, icon=":material/inbox:")
        return
    if visao.estado == "zero":
        st.caption(visao.aviso)
    desenho = grafico(visao)
    if desenho is None:
        st.warning(visao.aviso or dsh.NAO_CALCULAVEL, icon=":material/functions:")
    else:
        st.altair_chart(desenho, theme=None, width="stretch")
    with st.expander("Ver tabela de dados"):
        st.dataframe(tabela(visao), hide_index=True, width="stretch")


# --- Solicitacao de minuta ------------------------------------------------------------------

def mostrar_andamento_minuta(fonte: dsh.IndicadoresAPI, item, envio) -> None:
    st.caption(f"Solicitação recebida · execução {envio.execucao_id}")
    try:
        andamento = fonte.consultar_minuta(item, envio)
    except FalhaConexao as erro:
        st.warning(erro.texto(), icon=":material/warning:")
        return
    if andamento.estado == "aguardando_revisao" and andamento.minuta is not None:
        st.success(
            f"Minuta {andamento.minuta.id} · versão {andamento.minuta.versao} · Aguardando revisão gerencial.",
            icon=":material/task_alt:",
        )
    elif andamento.estado == "falha":
        mensagens = {
            "sessao_encerrada": "A sessão que solicitou a minuta expirou ou foi encerrada.",
            "versao_divergente": "A versão dos indicadores mudou. Atualize o painel e confira uma nova prévia.",
            "limite_tentativas": "O processamento atingiu o limite de tentativas.",
        }
        st.error(mensagens.get(andamento.motivo, "A geração da minuta falhou. Consulte a auditoria da execução."))
    elif andamento.estado == "em_processamento":
        st.info("Geração da minuta em andamento.")
    else:
        st.info("Aguardando processamento pelo n8n.")


def mostrar_solicitacoes(fonte) -> None:
    solicitacoes = st.session_state.get(dsh.CHAVE_SOLICITACOES, [])
    if not solicitacoes:
        return
    envios = st.session_state.setdefault(dsh.CHAVE_ENVIOS, {})
    st.markdown("#### Prévias de solicitação de minuta")
    if envios:
        st.button("Atualizar andamento", icon=":material/refresh:")
    for item in reversed(solicitacoes):
        with st.container(border=True, key=f"edu-previa-{item.numero}"):
            st.markdown(f"**Prévia nº {item.numero} · {item.rotulo}** · solicitada em {data_hora(item.solicitada_em)}")
            envio = envios.get(item.chave_envio)
            if envio is not None and isinstance(fonte, dsh.IndicadoresAPI):
                mostrar_andamento_minuta(fonte, item, envio)
            else:
                st.warning(item.situacao_envio, icon=":material/science:" if item.simulacao else ":material/schedule:")
            st.markdown(
                f"- Origem dos dados: {item.origem}\n"
                f"- Recorte: {item.descricao_recorte}\n"
                f"- Filtros: `{item.filtros}`\n"
                f"- Data de corte: {data_hora(item.corte)} (exclusiva, America/Cuiaba)\n"
                f"- Versão dos dados: {item.versao_dados}"
            )
            with st.expander("Cópia dos indicadores exibidos"):
                st.json(item.indicadores, expanded=False)
            if envio is None and not item.simulacao and isinstance(fonte, dsh.IndicadoresAPI):
                if st.button("Enviar para gerar minuta", key=f"edu-enviar-{item.numero}", icon=":material/send:"):
                    try:
                        envios[item.chave_envio] = fonte.enviar_minuta(item)
                    except FalhaConexao as erro:
                        st.error(erro.texto(), icon=":material/error:")
                    else:
                        st.rerun()


CHAVE_AVISO_MINUTA = PREFIXO + "aviso_minuta"


def registrar_minuta(usuario_id: str, filtros: dsh.Filtros, ind, simulacao: bool) -> None:
    """Callback do botao: usa os argumentos da execucao renderizada, antes de qualquer nova consulta no rerun."""
    try:
        item = dsh.solicitar_minuta(st.session_state, usuario_id, filtros, ind, simulacao=simulacao)
    except dsh.FalhaCarga as erro:
        st.session_state[CHAVE_AVISO_MINUTA] = ("erro", f"A prévia não foi registrada: {erro}")
        return
    origem = "dados fictícios" if simulacao else "dados da API09"
    st.session_state[CHAVE_AVISO_MINUTA] = (
        "ok", f"Prévia nº {item.numero} registrada com {origem} (versão {item.versao_dados}).")


def botao_minuta(usuario, filtros, ind, simulacao: bool) -> None:
    disponivel = ind is not None
    st.button(
        "Solicitar minuta gerencial", type="primary", icon=":material/description:",
        disabled=not disponivel, key=PREFIXO + "solicitar",
        on_click=registrar_minuta, args=(usuario.id, filtros, ind, simulacao),
        help="Guarda uma prévia na sessão com os filtros, o corte, a versão dos dados e os indicadores exibidos.",
    )
    aviso = st.session_state.pop(CHAVE_AVISO_MINUTA, None)
    if aviso:
        tipo, mensagem = aviso
        if tipo == "ok":
            st.success(mensagem, icon=":material/task_alt:")
        else:
            st.error(mensagem, icon=":material/error:")
    if not disponivel:
        st.caption("Disponível quando os indicadores do recorte estiverem carregados e conferidos.")


# --- Pagina ---------------------------------------------------------------------------------

def carregar(fonte, filtros):
    """Devolve (indicadores, None) ou (None, (tipo, mensagem)) sem deixar a excecao chegar a tela."""
    try:
        return dsh.consultar(fonte, filtros), None
    except dsh.RecorteNaoSimulado as aviso:
        return None, ("fora", str(aviso))
    except dsh.IndicadoresIndisponiveis as aviso:
        return None, ("sessao", str(aviso))
    except dsh.ProcessamentoPendente as aviso:
        return None, ("processamento", aviso.texto())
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
    titulo, acoes = st.columns([3, 2], vertical_alignment="center")
    with titulo:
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

    with st.container(border=True, key="edu-filtros"):
        filtros = ler_filtros(PERIODO_PADRAO if simulacao else dsh.periodo_recente())
    ind = None
    if filtros is not None:
        ind, problema = carregar(fonte, filtros)
        if problema:
            tipo, mensagem = problema
            if tipo == "falha":
                st.error(mensagem, icon=":material/error:")
            elif tipo == "fora":
                st.warning(mensagem, icon=":material/filter_alt_off:")
            elif tipo == "processamento":
                st.warning(mensagem, icon=":material/hourglass_top:")
            else:
                st.warning(mensagem, icon=":material/lock:")

    with acoes:
        botao_minuta(usuario, filtros, ind, simulacao)
    if ind is not None:
        origem = "fictícia (QA-IND-01)" if simulacao else "API09"
        st.caption(
            f"Origem dos dados: {origem} · Recorte: {filtros.descrever()} · "
            f"Corte: {data_hora(ind.recorte.corte)} (exclusivo) · "
            f"Fuso: {ind.recorte.fuso} · Versão dos dados: {ind.versao_dados} · "
            f"Gerado em: {data_hora(ind.gerados_em)} · Tempos em minutos"
        )
        mostrar_resumo(ind)
        st.caption(f"Mediana geral até a entrega: {dsh.formatar_mediana(ind.tempo_total)} · "
                   f"tempo ativo: {dsh.formatar_mediana(ind.tempo_ativo)}")
        volume, servicos, pendencias, decisoes, tempos = dsh.visoes(ind)
        with st.container(key="edu-graficos"):
            for par in ((volume, servicos), (pendencias, decisoes)):
                for coluna, visao in zip(st.columns(2, gap="medium"), par):
                    with coluna:
                        mostrar_visao(visao, filtros)
            with st.container(key="edu-tempos"):
                mostrar_visao(tempos, filtros)
    mostrar_solicitacoes(fonte)
