"""UI05 (#22): tela Fila de revisao individual da area do revisor.

Segue o app_revisor.py da Aula 06 de Agentes: a tela importa as regras de
ui/revisao.py e apenas desenha o resultado; o texto fica lado a lado, a
versao examinada a esquerda e o campo editavel a direita, porque a conferencia
humana acontece aqui.
"""

from base64 import b64encode
from html import escape
import json

import streamlit as st
from pydantic import ValidationError

from app.contracts.v1.consulta_individual import ResumoRevisaoIndividual
from app.contracts.v1.enums import Situacao
from ui import revisao as rv
from ui import solicitacao as regras
from ui.conexao import FalhaConexao
from ui.sessao import usuario_atual
from ui.tela_acompanhamento import data_hora
from ui.tela_solicitacao import tamanho_legivel

PREFIXO = "rev_"
CHAVE_AVISO = PREFIXO + "aviso"
ROTULO_ESTADO_CAMPO = {
    "apresentado_legivel": "Legível",
    "ausente_no_material": "Ausente no material",
    "ilegivel": "Ilegível",
    "nao_aplicavel": "Não se aplica",
    "a_confirmar": "A confirmar",
}
ROTULO_EXTRACAO = {"concluida": "Concluída", "parcial": "Parcial", "falha": "Falha"}
ROTULO_PENDENCIA = {"aberta": "Aberta", "complemento_enviado": "Complemento enviado", "resolvida": "Resolvida"}


def chave(protocolo: str, nome: str) -> str:
    return f"{PREFIXO}{protocolo}_{nome}"


def limpar(estado, protocolo: str, *nomes: str) -> None:
    for nome in nomes:
        estado.pop(chave(protocolo, nome), None)


def valor_legivel(valor) -> str:
    if valor is None:
        return "— (null)"
    return valor if isinstance(valor, str) else json.dumps(valor, ensure_ascii=False)


def origem_legivel(origem) -> str:
    partes = [origem.anexo_id, regras.ROTULO_FORMATO[origem.formato]]
    if origem.pagina is not None:
        partes.append(f"página {origem.pagina}")
    if origem.linha is not None:
        partes.append(f"linha {origem.linha}")
    if origem.planilha is not None:
        partes.append(f"planilha {origem.planilha}, célula {origem.celula}")
    if origem.caminho_json is not None:
        partes.append(f"caminho {origem.caminho_json}")
    if origem.inicio_segundos is not None:
        partes.append(f"{origem.inicio_segundos}–{origem.fim_segundos} s")
    return " · ".join(partes) + f" — {origem.localizador}"


def mostrar_fila(itens: list[ResumoRevisaoIndividual]) -> None:
    linhas = "\n".join(
        f"| {rv.nome_protocolo(item.protocolo)} | {regras.ROTULO_CATEGORIA[item.categoria]} | "
        f"{regras.texto_seguro(item.artefato_id)} | {item.versao} | {rv.ROTULO_SITUACAO_VERSAO[item.situacao]} | "
        f"{data_hora(item.atualizada_em)} |"
        for item in itens
    )
    st.markdown("| Protocolo | Serviço | Minuta | Versão atual | Situação da versão | Última atualização |\n"
                "| --- | --- | --- | --- | --- | --- |\n" + linhas)


def mostrar_original(fila, usuario, item, anexo) -> None:
    simulado = isinstance(fila, rv.SimulacaoRevisao)
    if not simulado and not st.button("Preparar anexo", icon=":material/attach_file:",
                                     key=chave(item.protocolo, f"preparar_{anexo.id}")):
        return
    try:
        conteudo = fila.abrir_anexo(item.protocolo, anexo.id, usuario)
    except (ValueError, rv.FilaIndisponivel, rv.AcessoNegado, FalhaConexao) as erro:
        tratar_falha(erro)
        return
    if simulado:
        st.download_button(
            "Abrir anexo", conteudo, file_name=anexo.nome_original, mime=anexo.tipo_mime,
            key=chave(item.protocolo, f"anexo_{anexo.id}"), icon=":material/attach_file:",
            help="Tamanho e SHA-256 conferidos com o anexo registrado.", on_click="ignore",
        )
    else:
        # Os bytes chegam apenas pelo canal desta sessão. O download não cria
        # uma rota de mídia no Streamlit para o arquivo privado.
        dados = b64encode(conteudo).decode("ascii")
        nome = escape(anexo.nome_original, quote=True)
        st.iframe(
            f'<a download="{nome}" href="data:application/octet-stream;base64,{dados}">Baixar anexo conferido</a>',
            height=34,
        )


def mostrar_material(fila, usuario, item: rv.ItemRevisao) -> None:
    st.markdown("#### Anexos e campos extraídos")
    extracoes = {extracao.anexo_id: extracao for extracao in item.extracoes}
    for anexo in item.anexos:
        with st.container(border=True):
            st.markdown(
                f"**{regras.texto_seguro(anexo.id)}** · {regras.texto_seguro(anexo.nome_original)}  \n"
                f"{regras.ROTULO_FORMATO[anexo.formato]} · {tamanho_legivel(anexo.tamanho_bytes)} · "
                f"recebido em {data_hora(anexo.recebido_em)}"
            )
            mostrar_original(fila, usuario, item, anexo)
            extracao = extracoes.get(anexo.id)
            if extracao is None:
                st.caption("Sem extração registrada para este anexo.")
                continue
            st.markdown(
                f"Extração {regras.texto_seguro(extracao.id)} · versão {extracao.versao} · "
                f"{ROTULO_EXTRACAO[extracao.estado]} · {data_hora(extracao.extraida_em)}"
            )
            for alerta in extracao.alertas:
                st.warning(regras.texto_seguro(alerta), icon=":material/warning:")
            if extracao.erro is not None:
                st.caption(f"Erro estruturado: {extracao.erro.codigo} · {regras.texto_seguro(extracao.erro.mensagem)}")
            if extracao.campos:
                st.dataframe(
                    [{"Campo": campo.nome, "Valor": valor_legivel(campo.valor),
                      "Estado": ROTULO_ESTADO_CAMPO[campo.estado], "De onde veio": origem_legivel(campo.origem)}
                     for campo in extracao.campos],
                    hide_index=True, width="stretch",
                )

    st.markdown("#### Pendências do protocolo")
    if not item.pendencias:
        st.caption("Nenhuma pendência registrada.")
    for pendencia in item.pendencias:
        st.markdown(f"- **{ROTULO_PENDENCIA[pendencia.situacao]}** · {regras.texto_seguro(pendencia.id)} · "
                    f"{regras.texto_seguro(pendencia.descricao)}")


def opcoes_versao(item: rv.ItemRevisao) -> dict[int, str]:
    return {
        minuta.versao: f"Versão {minuta.versao} · {item.rotulo_versao(minuta)}"
                       + (" (atual)" if minuta.versao == item.atual.versao else "")
        for minuta in reversed(item.versoes)
    }


def mostrar_minuta(item: rv.ItemRevisao, minuta) -> None:
    st.markdown(
        f"- Minuta: {regras.texto_seguro(minuta.id)} · **versão {minuta.versao}** · {item.rotulo_versao(minuta)}\n"
        f"- Criada em: {data_hora(minuta.criada_em)} · ano letivo {minuta.ano_letivo or 'não se aplica'}"
    )
    st.markdown("**Texto da minuta**")
    with st.container(border=True):
        st.text(minuta.texto)
    st.markdown("**Fontes**")
    if not minuta.fontes:
        st.caption("A minuta não cita fontes.")
    for fonte in minuta.fontes:
        st.markdown(
            f"- {regras.texto_seguro(fonte.titulo)} · versão {regras.texto_seguro(fonte.versao)} · "
            f"{regras.texto_seguro(fonte.localizador)} · ciclo {fonte.ano_letivo or 'qualquer'} · {fonte.estado}"
        )
    st.markdown("**Verificações e pendências da minuta**")
    if not minuta.verificacoes and not minuta.pendencias:
        st.caption("Nenhuma verificação ou pendência registrada nesta versão.")
    for verificacao in minuta.verificacoes:
        st.markdown(f"- {regras.texto_seguro(verificacao.codigo)} · {ROTULO_ESTADO_CAMPO[verificacao.estado]} · "
                    f"{regras.texto_seguro(verificacao.justificativa)}")
    for pendencia in minuta.pendencias:
        st.markdown(f"- Pendência: {regras.texto_seguro(pendencia)}")
    if minuta.revisao is not None:
        revisao = minuta.revisao
        st.info(
            f"**Decisão registrada: {rv.ROTULO_DECISAO[revisao.decisao]}** · versão {revisao.versao} · "
            f"{regras.texto_seguro(revisao.revisor_id)} · {data_hora(revisao.instante)}  \n"
            f"Justificativa: {regras.texto_seguro(revisao.justificativa)}",
            icon=":material/gavel:",
        )


def tratar_falha(erro: Exception) -> None:
    if isinstance(erro, rv.ConflitoVersao):
        st.error(f"**Conflito de versão.** {erro}", icon=":material/sync_problem:")
        preservada = erro.decisao_preservada
        if preservada is not None:
            st.caption(f"Decisão preservada: {rv.ROTULO_DECISAO[preservada.decisao]} da versão {preservada.versao}, "
                       f"por {preservada.revisor_id} em {data_hora(preservada.instante)}.")
    elif isinstance(erro, rv.ProjecaoPublicaImpedida):
        st.error(f"Aprovação bloqueada. {regras.texto_seguro(str(erro))}", icon=":material/error:")
    elif isinstance(erro, rv.FilaIndisponivel):
        st.info(str(erro), icon=":material/info:")
    elif isinstance(erro, rv.AcessoNegado):
        st.error(str(erro), icon=":material/block:")
    elif isinstance(erro, FalhaConexao):
        st.error(erro.texto(), icon=":material/cloud_off:")
    else:
        st.error(str(erro) if isinstance(erro, ValueError) and not isinstance(erro, ValidationError)
                 else "A operação não foi confirmada. Consulte o histórico antes de repetir.", icon=":material/error:")


def editar(fila, usuario, item: rv.ItemRevisao, minuta) -> None:
    st.markdown("#### Editar a minuta")
    st.caption("Salvar gera uma nova versão, pendente de revisão. As versões anteriores e suas decisões são mantidas.")
    antes, depois = st.columns(2)
    with antes:
        st.text_area(f"Versão {minuta.versao} (como está)", value=minuta.texto, height=200, disabled=True,
                     key=chave(item.protocolo, f"original_v{minuta.versao}"))
    with depois:
        texto = st.text_area("Texto para conferência e ajuste", value=minuta.texto, height=200,
                             key=chave(item.protocolo, f"texto_v{minuta.versao}"))
    if not st.button("Salvar como nova versão", icon=":material/save:",
                     key=chave(item.protocolo, f"salvar_v{minuta.versao}")):
        return
    try:
        fila.editar(item.protocolo, minuta.versao, texto, usuario)
    except (rv.ConflitoVersao, rv.FilaIndisponivel, rv.AcessoNegado, FalhaConexao, ValueError) as erro:
        tratar_falha(erro)
        return
    limpar(st.session_state, item.protocolo, "versao", f"texto_v{minuta.versao}")
    st.session_state[CHAVE_AVISO] = (
        f"Versão {minuta.versao + 1} criada a partir da versão {minuta.versao}. "
        "Ela aguarda revisão; nenhuma decisão anterior foi alterada."
    )
    st.rerun()


def decidir(fila, usuario, item: rv.ItemRevisao, minuta, *, operacional: bool) -> None:
    st.markdown("#### Registrar decisão")
    opcoes = rv.DECISOES_API if operacional else tuple(rv.SITUACAO_POR_DECISAO)
    with st.form(chave(item.protocolo, f"decisao_v{minuta.versao}")):
        st.markdown(f"Versão examinada: **{minuta.versao}** ({regras.texto_seguro(minuta.id)})")
        decisao = st.radio("Decisão", opcoes, format_func=rv.ROTULO_ACAO.get,
                           index=None, key=chave(item.protocolo, "decisao"), horizontal=True,
                           help="Solicitar complemento abre uma pendência para o cidadão enviar documentos." if operacional else None)
        justificativa = st.text_area("Justificativa", key=chave(item.protocolo, "justificativa"),
                                     help="Obrigatória. Fica registrada com a versão, a data e o revisor.")
        enviado = st.form_submit_button("Registrar decisão", type="primary", icon=":material/gavel:")
    if not enviado:
        return
    if decisao is None:
        st.error("Selecione uma decisão.", icon=":material/error:")
        return
    try:
        depois_item = fila.decidir(item.protocolo, minuta.versao, decisao, justificativa, usuario)
    except (rv.ConflitoVersao, rv.FilaIndisponivel, rv.AcessoNegado, FalhaConexao, ValueError) as erro:
        tratar_falha(erro)
        return
    limpar(st.session_state, item.protocolo, "decisao", "justificativa")
    revisao = depois_item.versao(minuta.versao).revisao
    st.session_state[CHAVE_AVISO] = (
        f"Decisão registrada: {rv.ROTULO_DECISAO[revisao.decisao]} da versão {revisao.versao}, "
        f"por {revisao.revisor_id} em {data_hora(revisao.instante)}."
    )
    st.rerun()


def mostrar_projecao(item: rv.ItemRevisao, simulado: bool) -> None:
    st.markdown("#### O que o titular poderia receber")
    if simulado:
        st.caption("Prévia da resposta pública em simulação local.")
    elif item.atual.situacao != "aprovada":
        st.info("A entrega exige aprovação da versão vigente.", icon=":material/visibility_off:")
        return
    else:
        st.caption("Projeção pública da versão vigente. A API registra a entrega ao titular.")
    try:
        publica = rv.projecao_publica(item)
    except rv.ProjecaoPublicaImpedida as erro:
        st.error(f"Prévia pública indisponível. {regras.texto_seguro(str(erro))}", icon=":material/error:")
        return
    except ValidationError:
        st.error("A prévia pública deste protocolo está indisponível.", icon=":material/error:")
        return
    if publica.texto is None:
        st.info("Nenhuma versão aprovada. O titular vê apenas o andamento «Em revisão», sem o texto da minuta.",
                icon=":material/visibility_off:")
        return
    aprovada = item.aprovada_vigente
    st.success(f"Versão {aprovada.versao} aprovada · {regras.texto_seguro(publica.texto)}",
               icon=":material/mark_email_read:")
    for fonte in publica.fontes:
        st.caption(f"Fonte: {regras.texto_seguro(fonte.titulo)} · {regras.texto_seguro(fonte.localizador)}")
    if item.atual.versao != aprovada.versao:
        st.caption(f"A versão {item.atual.versao} ({item.rotulo_versao(item.atual)}) não substitui a versão aprovada "
                   "enquanto não for aprovada.")


def mostrar_entrega(fila: rv.FilaRevisaoAPI, usuario, item: rv.ItemRevisao, minuta) -> None:
    st.markdown("#### Entrega ao titular")
    if item.solicitacao.situacao == Situacao.RESPONDIDA:
        st.success(f"Resposta da versão {item.atual.versao} entregue ao titular.", icon=":material/mark_email_read:")
        return
    pode_entregar = (minuta.versao == item.atual.versao and minuta.situacao == "aprovada"
                     and item.solicitacao.situacao == Situacao.APROVADA)
    if st.button("Entregar resposta aprovada", icon=":material/send:", disabled=not pode_entregar,
                 key=chave(item.protocolo, f"entrega_v{minuta.versao}")):
        try:
            fila.liberar(item.protocolo, minuta.versao, usuario)
        except (rv.ConflitoVersao, rv.FilaIndisponivel, rv.AcessoNegado, FalhaConexao, ValueError) as erro:
            tratar_falha(erro)
        else:
            st.session_state[CHAVE_AVISO] = f"Resposta da versão {minuta.versao} liberada pela API."
            st.rerun()


def mostrar_trilha(item: rv.ItemRevisao) -> None:
    with st.expander("Trilha do protocolo"):
        st.markdown("\n".join(
            f"- {data_hora(evento.instante)} · {regras.texto_seguro(evento.descricao)}"
            + (f" · {regras.texto_seguro(evento.autor_id)}" if evento.autor_id else "")
            for evento in item.trilha
        ))


def pagina_fila_revisao() -> None:
    usuario = usuario_atual(st.session_state)
    # Defesa apenas de interface; a autorizacao efetiva e feita pela API.
    if usuario is None or usuario.area != "revisor":
        st.error("Esta área não está disponível para o seu perfil.", icon=":material/block:")
        return
    config = st.session_state["_config"]
    st.title("Fila de revisão individual")
    st.write("Confira o anexo, os campos extraídos, as fontes e a minuta antes de decidir. "
             "Somente a versão aprovada pode chegar ao titular.")
    try:
        fila = rv.criar_fila(config, usuario, st.session_state)
    except rv.AcessoNegado as erro:
        st.error(str(erro), icon=":material/block:")
        return
    operacional = isinstance(fila, rv.FilaRevisaoAPI)
    if isinstance(fila, rv.SimulacaoRevisao):
        st.warning(
            "Simulação local: minuta fictícia da QA01 (caso QA-C17), sem consulta à API. "
            "Nada é gravado nem entregue; ao sair, a simulação recomeça.",
            icon=":material/science:",
        )
    aviso = st.session_state.pop(CHAVE_AVISO, None)
    if aviso:
        st.success(aviso, icon=":material/task_alt:")
    try:
        itens = fila.listar(usuario)
    except (rv.FilaIndisponivel, rv.AcessoNegado, FalhaConexao) as erro:
        tratar_falha(erro)
        return
    except (ValidationError, ValueError):
        st.error("A resposta da API não pôde ser lida. Tente novamente mais tarde.", icon=":material/error:")
        return
    if not itens:
        st.info("Não há minutas na fila.", icon=":material/inbox:")
        return

    por_protocolo = {item.protocolo: item for item in itens}
    resumos = itens if operacional else [
        ResumoRevisaoIndividual(
            protocolo=item.protocolo, categoria=item.solicitacao.categoria, artefato_id=item.atual.id,
            versao=item.atual.versao, situacao=item.atual.situacao, atualizada_em=item.solicitacao.atualizada_em,
        )
        for item in itens
    ]
    mostrar_fila(resumos)
    escolhido = st.selectbox("Abrir protocolo", list(por_protocolo), index=None, format_func=rv.nome_protocolo,
                             key=PREFIXO + "protocolo", placeholder="Escolha um protocolo")
    if escolhido is None:
        return
    try:
        item = fila.consultar(escolhido, usuario) if operacional else por_protocolo[escolhido]
    except (rv.FilaIndisponivel, rv.AcessoNegado, FalhaConexao, ValueError) as erro:
        tratar_falha(erro)
        return
    solicitacao = item.solicitacao
    st.subheader(f"Protocolo {rv.nome_protocolo(item.protocolo)}")
    st.markdown(
        f"Serviço: {regras.ROTULO_CATEGORIA[solicitacao.categoria]} · ano letivo {solicitacao.ano_letivo} · "
        f"estudante {regras.texto_seguro(solicitacao.titular_id)} · solicitante "
        f"{regras.texto_seguro(solicitacao.solicitante_id)}"
    )
    with st.expander("Texto do pedido"):
        st.text(solicitacao.mensagem)

    material, coluna_minuta = st.columns(2, gap="large")
    with material:
        mostrar_material(fila, usuario, item)
    with coluna_minuta:
        st.markdown("#### Minuta")
        opcoes = opcoes_versao(item)
        numero = st.selectbox("Versão em exame", list(opcoes), format_func=opcoes.get,
                              key=chave(item.protocolo, "versao"))
        minuta = item.versao(numero)
        if numero != item.atual.versao:
            st.warning(f"Há uma versão mais recente ({item.atual.versao}). Decisões e edições sobre a versão "
                       f"{numero} serão recusadas por conflito de versão.", icon=":material/history:")
        mostrar_minuta(item, minuta)

    editar(fila, usuario, item, minuta)
    decidir(fila, usuario, item, minuta, operacional=operacional)
    mostrar_projecao(item, simulado=not operacional)
    if operacional:
        mostrar_entrega(fila, usuario, item, minuta)
    mostrar_trilha(item)
