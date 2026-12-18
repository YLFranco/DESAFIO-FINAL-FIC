"""UI04 (#21): tela Assistente virtual da area do cidadao."""

import re
from zoneinfo import ZoneInfo

import streamlit as st
from pydantic import ValidationError

from app.contracts.v1 import RespostaRAGV1
from app.contracts.v1.enums import ANO_LETIVO_ATIVO, Situacao
from app.contracts.v1.portal_seduc import RespostaPortalSeducV1
from ui import acompanhamento as acp
from ui import assistente as regras
from ui.conexao import ClienteAPI, FalhaConexao
from ui.sessao import usuario_atual

PREFIXO = "chat_"
MATRICULA_WEB_FAQ = "https://matricula.seduc.mt.gov.br/matweb/hwmatriculaweb.aspx?8="
PORTARIA_MATRICULA_2027 = "https://iomat.mt.gov.br/legislacao/diario_oficial/detalhes/1019746"


def falta_evidencia_documental(pergunta: str, rag: RespostaRAGV1) -> bool:
    if rag.resultado != "sem_evidencia" or rag.ano_letivo != 2027:
        return False
    texto = regras.normalizar(pergunta)
    return bool(re.search(r"\bmatricul\w*\b", texto)
                and re.search(r"\b(?:document\w*|papelada|papeis|comprovantes?)\b", texto))


def em_simulacao(config, usuario) -> bool:
    return usuario.origem == "demo" and config.perfis_demo and config.app_env == "local"


def responder(pergunta: str, usuario, config, cenario: str) -> regras.Resposta:
    classificacao = regras.classificar(pergunta)
    simulacao = em_simulacao(config, usuario)
    resposta = regras.responder_classificacao(classificacao, simulacao=simulacao)
    if resposta is not None:
        return resposta
    # A consulta de protocolo reaproveita a sessão de acompanhamento da UI03.
    assistente = regras.criar_assistente(
        config, usuario, ClienteAPI(config.api_url, max(config.api_timeout, 8)), cenario, st.session_state,
    )
    try:
        if classificacao.tipo == "protocolo":
            # Consulta de protocolo: identidade da sessao; o servidor decide o que pode ser mostrado.
            itens = assistente.consultar_protocolos(usuario.id, classificacao.protocolos)
            return regras.montar_resposta_protocolos(itens, classificacao.protocolos)
        if classificacao.tipo == "editais":
            return regras.montar_resposta_editais(assistente.consultar_editais(pergunta))
        rag = regras.validar_rag(assistente.orientar(pergunta, classificacao))
        portal = None
        if (not simulacao and rag.resultado == "sem_evidencia" and rag.ano_letivo == ANO_LETIVO_ATIVO
                and not falta_evidencia_documental(pergunta, rag)):
            try:
                portal = assistente.consultar_editais(pergunta)
            except (regras.AssistenteIndisponivel, FalhaConexao, ValidationError):
                # A consulta complementar não substitui a resposta de ausência de evidência.
                pass
        return regras.montar_resposta_rag(rag, portal)
    except regras.AssistenteIndisponivel as aviso:
        return regras.Resposta("falha", str(aviso))
    except acp.AcessoNegado:
        return regras.Resposta("falha", "Entre novamente para consultar os protocolos da sua conta.")
    except FalhaConexao as erro:
        if classificacao.tipo == "orientacao" and erro.status_http == 503:
            erro = FalhaConexao("A orientação geral está indisponível no momento.", erro.correlacao_id, erro.status_http)
        return regras.Resposta("falha", erro.texto() + " Sua pergunta ficou registrada abaixo; tente novamente.")
    except (ValidationError, ValueError):
        return regras.Resposta(
            "falha", "A resposta recebida não pôde ser conferida e não foi exibida. Tente novamente mais tarde."
        )


def mostrar_protocolo(item: regras.ProtocoloResumo) -> None:
    referencia = f" ({item.referencia_qa})" if item.referencia_qa else ""
    linhas = [f"**{item.protocolo}**{referencia} · {item.servico} · situação: "
              f"**{regras.ROTULO_SITUACAO[item.situacao]}**"]
    for pendencia in item.pendencias:
        # Aberta: a descricao com o pedido de envio. Depois do complemento, somente a orientacao
        # da UI03, para nao pedir de novo um documento ja enviado.
        if pendencia.situacao == "aberta":
            texto = regras.texto_seguro(pendencia.descricao)
        else:
            texto = regras.ORIENTACAO_PENDENCIA[pendencia.situacao]
        linhas.append(f"- Pendência ({regras.ROTULO_PENDENCIA[pendencia.situacao]}): {texto}")
    if item.resposta_liberada:
        linhas.append(f"- Resposta liberada: {regras.texto_seguro(item.resposta_liberada)}")
    elif item.situacao == Situacao.RESPONDIDA:
        linhas.append("- Abra o protocolo em Minhas solicitações para ler a resposta liberada.")
    else:
        linhas.append("- Ainda não há resposta liberada. Ela aparece somente depois da revisão humana.")
    st.markdown("\n".join(linhas))


def mostrar_fontes(fontes) -> None:
    linhas = []
    for fonte in fontes:
        ciclo = f" · Ciclo {fonte.ano_letivo}" if fonte.ano_letivo else ""
        linhas.append(f"- Documento: {regras.texto_seguro(fonte.titulo)} (versão {regras.texto_seguro(fonte.versao)})"
                      f" · Localização: {regras.texto_seguro(fonte.localizador)}{ciclo}")
    st.markdown("**Fontes consultadas**\n\n" + "\n".join(linhas))


def mostrar_portal(portal: RespostaPortalSeducV1, *, complementar: bool) -> None:
    aviso = "Consulta externa ao acervo cadastrado · Portal oficial da SEDUC-MT"
    if portal.consultado_em is None:
        st.warning(aviso + "\n\nO portal de Editais está indisponível para consulta automática.")
    else:
        data_consulta = portal.consultado_em.astimezone(ZoneInfo("America/Cuiaba")).strftime("%d/%m/%Y às %H:%M")
        motivo = "O acervo não trouxe evidência para esta pergunta. " if complementar else ""
        st.info(f"{aviso}\n\n{motivo}Página de Editais consultada em {data_consulta} (horário de Cuiabá).")
        if not portal.publicacoes and complementar:
            st.text("Nenhuma publicação correspondente na página consultada.")
        for numero, item in enumerate(portal.publicacoes, 1):
            st.text(item.titulo)
            if item.data_listagem:
                st.caption(f"Data na listagem da SEDUC-MT · {item.data_listagem:%d/%m/%Y}")
            st.link_button(f"Abrir publicação original {numero}", item.link)
    st.link_button("Ver página oficial de Editais da SEDUC-MT", portal.fonte)


def mostrar_mensagem(mensagem: regras.Mensagem) -> None:
    if mensagem.papel == "user":
        with st.chat_message("user"):
            st.markdown(regras.texto_seguro(mensagem.texto))
        return
    resposta = mensagem.resposta
    with st.chat_message("assistant", avatar=":material/smart_toy:"):
        st.caption(resposta.rotulo + (" · simulação" if mensagem.simulacao else ""))
        if resposta.tipo == "falha":
            st.error(resposta.texto, icon=":material/cloud_off:")
            return
        st.markdown(regras.texto_seguro(resposta.texto))
        for item in resposta.protocolos:
            mostrar_protocolo(item)
        if resposta.fontes:
            mostrar_fontes(resposta.fontes)
        if resposta.portal is not None:
            mostrar_portal(resposta.portal, complementar=resposta.rag is not None)
        if (not mensagem.simulacao and resposta.rag is not None
                and falta_evidencia_documental(mensagem.texto, resposta.rag)):
            st.info("Referência oficial fora do acervo autorizado · Documentos para matrícula de 2027. "
                    "A Matrícula Web orienta a atualizar os documentos no cadastro do estudante ou levar "
                    "os originais e as cópias à unidade escolar para conferência. Confira a lista na pergunta 13 "
                    "da Matrícula Web ou no art. 5º da Portaria nº 663/2026/GS/SEDUC/MT.")
            st.link_button("Abrir dúvidas frequentes da Matrícula Web", MATRICULA_WEB_FAQ)
            st.link_button("Consultar a Portaria nº 663/2026", PORTARIA_MATRICULA_2027)
        if resposta.requer_revisao:
            nota = " Na simulação, nada foi encaminhado." if mensagem.simulacao else ""
            st.info("Sem resposta automática: a dúvida precisa de análise humana." + nota, icon=":material/support_agent:")


def processar(pergunta: str, usuario, config, cenario: str, conversa: list) -> None:
    resposta = responder(pergunta, usuario, config, cenario)
    conversa.append(regras.Mensagem("user", pergunta))
    conversa.append(regras.Mensagem("assistant", pergunta, resposta, em_simulacao(config, usuario)))


def pagina_assistente() -> None:
    usuario = usuario_atual(st.session_state)
    # Defesa apenas de interface; a autorizacao efetiva e feita pela API.
    if usuario is None or usuario.area != "cidadao":
        st.error("Esta área não está disponível para o seu perfil.", icon=":material/block:")
        return
    config = st.session_state["_config"]
    st.title("Assistente virtual")
    st.write(
        "Você está conversando com um **assistente virtual automatizado**, não com uma pessoa. "
        "As respostas são orientações e não substituem o atendimento da Secretaria Escolar."
    )
    st.markdown(
        "- **Orientação geral:** escreva sua dúvida sobre um serviço escolar. O assistente identifica "
        "o assunto e consulta as fontes do acervo, sem usar dados da sua conta.\n"
        "- **Editais:** consulte publicações oficiais da SEDUC-MT com link para o documento original.\n"
        "- **Consulta de protocolo:** situação e pendências das suas solicitações, por exemplo "
        "“Qual o andamento do protocolo LAB-EDU-0001?”."
    )
    cenario = "QA-C13"
    if em_simulacao(config, usuario):
        st.warning(
            "Simulação local: respostas fictícias da QA01 (casos QA-C12 a QA-C15). "
            "Não há RAG, n8n nem consulta à API; nada é enviado ou gravado.",
            icon=":material/science:",
        )
        cenario = st.selectbox("Acervo simulado", list(regras.CENARIOS), format_func=regras.CENARIOS.get,
                               key=PREFIXO + "cenario")

    conversa = regras.historico(st.session_state, usuario.id)
    for mensagem in conversa:
        mostrar_mensagem(mensagem)

    if conversa and conversa[-1].resposta and conversa[-1].resposta.tipo == "falha":
        if st.button("Tentar novamente", icon=":material/refresh:"):
            conversa.pop()
            mensagem = conversa.pop()
            processar(mensagem.texto, usuario, config, cenario, conversa)
            st.rerun()
    if conversa and st.button("Limpar conversa", icon=":material/delete_sweep:"):
        conversa.clear()
        st.rerun()

    with st.container():
        pergunta = st.chat_input("Escreva sua pergunta", key=PREFIXO + "pergunta", max_chars=1000)
    if pergunta and pergunta.strip():
        processar(pergunta.strip(), usuario, config, cenario, conversa)
        st.rerun()
