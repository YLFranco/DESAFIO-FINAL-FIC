"""UI02 (#19): tela Nova solicitacao da area do cidadao."""

import streamlit as st
from pydantic import ValidationError

from ui import solicitacao as regras
from ui.conexao import ClienteAPI, FalhaConexao
from ui.sessao import CHAVE_SESSAO_API, SessaoAPI, usuario_atual

PREFIXO = "sol_"
CHAVE_CONFIRMADA = "ui02_confirmada"


def limpar_formulario(estado) -> None:
    for chave in [item for item in estado.keys() if str(item).startswith(PREFIXO)]:
        del estado[chave]


def tamanho_legivel(valor: int) -> str:
    return f"{valor / 1024:,.0f} KB".replace(",", ".") if valor >= 1024 else f"{valor} bytes"


def mostrar_recebidos(progresso: regras.ProgressoRegistro) -> None:
    if progresso.recebidos:
        st.caption(f"Arquivos com recebimento confirmado ({len(progresso.recebidos)})")
        st.markdown("\n".join(f"- {regras.texto_seguro(item.nome_original)}" for item in progresso.recebidos))


def mostrar_confirmacao(progresso: regras.ProgressoRegistro) -> None:
    confirmada = progresso.solicitacao
    st.success(
        f"Solicitação registrada pela API. Protocolo **{confirmada.protocolo}** · "
        f"situação: {confirmada.situacao.value.replace('_', ' ')}.",
        icon=":material/task_alt:",
    )
    mostrar_recebidos(progresso)
    if progresso.dispensados:
        nomes = ", ".join(regras.texto_seguro(item[0]) for item in progresso.dispensados)
        st.info(f"Envio encerrado sem confirmação para {nomes}. Confira os documentos no protocolo.")
    elif not progresso.recebidos:
        st.caption("Solicitação de texto, sem anexos.")
    st.caption("Consulte o protocolo para acompanhar o processamento.")
    if st.button("Abrir outra solicitação", icon=":material/add:"):
        del st.session_state[CHAVE_CONFIRMADA]
        st.rerun()


def mostrar_formatos() -> None:
    linhas = "\n".join(f"| {nome} | {como} |" for nome, como in regras.FORMATOS_ACEITOS)
    st.markdown("| Formato | Como enviar |\n| --- | --- |\n" + linhas)
    st.caption(
        f"Limite de {regras.LIMITE_MB} MB por arquivo. Arquivos vazios não são aceitos. "
        "Use apenas documentos fictícios, sem dados pessoais reais."
    )


def mostrar_previa(solicitacao, anexos) -> None:
    with st.container(border=True):
        st.subheader("Prévia · teste local")
        st.warning(
            "Teste local: nenhuma solicitação foi registrada e nenhum protocolo foi gerado.",
            icon=":material/science:",
        )
        ano = solicitacao.ano_letivo or "não se aplica"
        st.markdown(
            f"- Serviço: {regras.ROTULO_CATEGORIA[solicitacao.categoria]}\n"
            f"- Ano letivo: {ano}\n"
            f"- Vínculo: {regras.ROTULO_VINCULO[solicitacao.vinculo]}\n"
            f"- Código do estudante: {regras.texto_seguro(solicitacao.titular_id)}\n"
            f"- Anexos: {len(anexos)}"
        )
        for anexo in anexos:
            st.markdown(
                f"- {regras.texto_seguro(anexo.nome_original)} · {regras.ROTULO_FORMATO[anexo.formato]} · "
                f"{tamanho_legivel(anexo.tamanho_bytes)} · SHA-256 `{anexo.sha256[:12]}…`"
            )
        with st.expander("Dados que seriam enviados à API"):
            st.json({
                "solicitacao": solicitacao.model_dump(mode="json"),
                "anexos": [
                    {"nome_original": item.nome_original, "formato": item.formato.value, "tipo_mime": item.tipo_mime,
                     "tamanho_bytes": item.tamanho_bytes, "sha256": item.sha256}
                    for item in anexos
                ],
            })


def selecionar_anexos(prefixo: str, rotulo: str, ajuda: str) -> tuple[list, list]:
    """Upload com a conferencia preliminar da UI02; reaproveitado pelo complemento da UI03.

    Devolve (aceitos, recusados): aceitos sao pares (AnexoPreparado, tipo de PDF ou None).
    As chaves dos widgets usam o prefixo, para preservar a selecao entre execucoes.
    """
    arquivos = st.file_uploader(rotulo, accept_multiple_files=True, key=prefixo + "arquivos", help=ajuda) or []
    aceitos, recusados = [], []
    for arquivo in arquivos:
        avaliado = regras.avaliar_arquivo(arquivo.name, arquivo.getvalue())
        if isinstance(avaliado, regras.ArquivoRecusado):
            recusados.append(avaliado)
            st.error(avaliado.mensagem() + " Remova-o da lista e envie outro arquivo; os demais dados foram mantidos.",
                     icon=":material/error:")
            continue
        with st.container(border=True):
            st.markdown(f"**{regras.texto_seguro(avaliado.nome)}** · {tamanho_legivel(avaliado.tamanho_bytes)}")
            tipo_pdf = None
            if avaliado.exige_tipo_pdf:
                tipo_pdf = st.radio(
                    f"Tipo do PDF {regras.texto_seguro(avaliado.nome)}", regras.FORMATOS_PDF,
                    format_func=regras.ROTULO_FORMATO.get, index=None, horizontal=True,
                    key=prefixo + "pdf_" + arquivo.file_id,
                    help="Textual: o texto pode ser selecionado. Digitalizado: imagem ou foto do documento.",
                )
            else:
                st.caption("Formato: " + regras.ROTULO_FORMATO[avaliado.formato()])
        aceitos.append((avaliado, tipo_pdf))
    return aceitos, recusados


def pagina_nova_solicitacao() -> None:
    usuario = usuario_atual(st.session_state)
    # Defesa apenas de interface; a autorizacao efetiva e feita pela API.
    if usuario is None or usuario.area != "cidadao":
        st.error("Esta área não está disponível para o seu perfil.", icon=":material/block:")
        return
    config = st.session_state["_config"]
    cliente = ClienteAPI(config.api_url, config.api_timeout)
    token = None
    if usuario.origem == "api":
        sessao = st.session_state.get(CHAVE_SESSAO_API)
        if not isinstance(sessao, SessaoAPI) or sessao.usuario_id != usuario.id or sessao.base_url != cliente.base_url:
            st.error("Entre novamente para registrar solicitações pela API.", icon=":material/lock:")
            return
        token = sessao.token
    st.title("Nova solicitação")
    st.write(
        "Peça orientação ou uma conferência preliminar de documentos. O cenário inicial é a "
        "conferência de documentos para a matrícula de 2027 (SED10). A efetivação da matrícula "
        "é feita pela Secretaria Escolar."
    )
    if confirmada := st.session_state.get(CHAVE_CONFIRMADA):
        mostrar_confirmacao(confirmada)
        return
    chave = st.session_state.setdefault(PREFIXO + "chave", regras.nova_chave_idempotencia())
    progresso = st.session_state.get(PREFIXO + "parcial")
    parcial = progresso.solicitacao if progresso else None
    if parcial:
        st.warning(
            f"Protocolo **{parcial.protocolo}** registrado. "
            f"{st.session_state[PREFIXO + 'aviso_anexo']} Confira os arquivos para continuar.",
            icon=":material/warning:",
        )
        mostrar_recebidos(progresso)
        nomes = ", ".join(regras.texto_seguro(item[0]) for item in progresso.pendentes)
        st.caption(f"Aguardando confirmação de {nomes}.")

    st.subheader("1. Seu pedido")
    categorias = list(regras.ROTULO_CATEGORIA)
    categoria = st.selectbox(
        "Serviço", categorias, format_func=regras.ROTULO_CATEGORIA.get, key=PREFIXO + "categoria",
        index=categorias.index(parcial.categoria) if parcial else 0, disabled=parcial is not None,
    )
    if categoria in regras.CATEGORIAS_COM_ANO:
        ano = st.selectbox("Ano letivo", [regras.ANO_LETIVO_ATIVO], key=PREFIXO + "ano_obrigatorio",
                           help="2027 é o único ciclo ativo neste protótipo.", disabled=parcial is not None)
    else:
        anos = [None, regras.ANO_LETIVO_ATIVO]
        ano = st.selectbox("Ano letivo", anos, key=PREFIXO + "ano_opcional",
                           index=anos.index(parcial.ano_letivo) if parcial else 0, disabled=parcial is not None,
                           format_func=lambda valor: "Não se aplica" if valor is None else str(valor))
    vinculos = list(regras.ROTULO_VINCULO)
    vinculo = st.radio("Seu vínculo com o estudante", vinculos,
                       format_func=regras.ROTULO_VINCULO.get, key=PREFIXO + "vinculo",
                       index=vinculos.index(parcial.vinculo) if parcial else None, disabled=parcial is not None)
    titular = st.text_input("Código do estudante", max_chars=128, key=PREFIXO + "titular",
                            value=parcial.titular_id if parcial else "", disabled=parcial is not None,
                            placeholder="EST-TESTE-001",
                            help="Use o código fictício do estudante. Não informe nome, CPF ou outros dados reais.")
    mensagem = st.text_area("Descreva o seu pedido", key=PREFIXO + "mensagem",
                            value=parcial.mensagem if parcial else "", disabled=parcial is not None,
                            placeholder="Ex.: Solicito conferência dos documentos para a matrícula de 2027.",
                            help="O texto digitado aqui é o formato Texto digitado.")

    st.subheader("2. Documentos (opcional)")
    mostrar_formatos()
    st.caption(
        "Para transcrição automática, o formato previsto é WAV PCM de até 10 minutos "
        "(8 a 48 kHz, 1 ou 2 canais). MP3 e M4A são aceitos como anexos para conferência humana."
    )
    aceitos, recusados = selecionar_anexos(
        PREFIXO, "Anexar documentos",
        "Selecione um ou mais arquivos. Um arquivo recusado não remove os demais nem os campos acima.",
    )

    st.subheader("3. Registrar")
    st.caption("O número de protocolo só aparece depois que a API confirmar o registro.")
    anexos, erros_anexos = regras.preparar_anexos(aceitos)
    removidos = progresso.removidos(anexos) if progresso else ()
    registrar = st.button("Registrar solicitação", type="primary", icon=":material/send:", disabled=bool(removidos))
    confirmar_remocao = False
    if removidos:
        nomes = ", ".join(regras.texto_seguro(item[0]) for item in removidos)
        st.info(f"Arquivos retirados sem confirmação de recebimento: {nomes}. Volte a selecioná-los ou confirme a nova seleção.")
        confirmar_remocao = st.button("Concluir com a seleção atual", icon=":material/check:")
    if not (confirmar_remocao or (registrar and not removidos)):
        return
    solicitacao, erros = regras.montar_solicitacao(
        titular_id=titular or "", solicitante_id=usuario.id, vinculo=vinculo, mensagem=mensagem or "",
        categoria=categoria, ano_letivo=ano, chave_idempotencia=chave,
    )
    erros += erros_anexos
    erros += [f"Remova o arquivo recusado «{regras.texto_seguro(item.nome)}»." for item in recusados]
    if erros:
        st.error("Ainda não é possível registrar:\n\n" + "\n".join("- " + item for item in erros), icon=":material/error:")
        return
    registro = regras.criar_registro(config, cliente, token=token)
    try:
        confirmada = registro.registrar(
            solicitacao, anexos, anterior=progresso, confirmar_remocao=confirmar_remocao,
        )
    except regras.RegistroIndisponivel as aviso:
        st.info(str(aviso), icon=":material/info:")
        mostrar_previa(solicitacao, anexos)
        return
    except regras.FalhaEnvioAnexo as erro:
        st.session_state[PREFIXO + "parcial"] = erro.progresso
        st.session_state[PREFIXO + "aviso_anexo"] = str(erro)
        st.rerun()
    except FalhaConexao as erro:
        st.error(erro.texto() + " Seus dados continuam preenchidos.", icon=":material/cloud_off:")
        return
    except (ValidationError, ValueError):
        st.error("A API não confirmou o registro. Seus dados continuam preenchidos.",
                 icon=":material/error:")
        return
    limpar_formulario(st.session_state)
    st.session_state[CHAVE_CONFIRMADA] = confirmada
    st.rerun()
