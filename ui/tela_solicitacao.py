"""UI02 (#19): tela Nova solicitacao da area do cidadao."""

import streamlit as st
from pydantic import ValidationError

from ui import solicitacao as regras
from ui.conexao import ClienteAPI, FalhaConexao
from ui.sessao import usuario_atual

PREFIXO = "sol_"
CHAVE_CONFIRMADA = "ui02_confirmada"


def limpar_formulario(estado) -> None:
    for chave in [item for item in estado.keys() if str(item).startswith(PREFIXO)]:
        del estado[chave]


def tamanho_legivel(valor: int) -> str:
    return f"{valor / 1024:,.0f} KB".replace(",", ".") if valor >= 1024 else f"{valor} bytes"


def mostrar_confirmacao() -> None:
    confirmada = st.session_state.get(CHAVE_CONFIRMADA)
    if confirmada is None:
        return
    st.success(
        f"Solicitação registrada pela API. Protocolo **{confirmada.protocolo}** · "
        f"situação: {confirmada.situacao.value.replace('_', ' ')}.",
        icon=":material/task_alt:",
    )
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
    st.title("Nova solicitação")
    st.write(
        "Peça orientação ou uma conferência preliminar de documentos. O cenário inicial é a "
        "conferência de documentos para a matrícula de 2027 (SED10). A efetivação da matrícula "
        "é feita pela Secretaria Escolar."
    )
    mostrar_confirmacao()
    chave = st.session_state.setdefault(PREFIXO + "chave", regras.nova_chave_idempotencia())

    st.subheader("1. Seu pedido")
    categoria = st.selectbox(
        "Serviço", list(regras.ROTULO_CATEGORIA), format_func=regras.ROTULO_CATEGORIA.get, key=PREFIXO + "categoria",
    )
    if categoria in regras.CATEGORIAS_COM_ANO:
        ano = st.selectbox("Ano letivo", [regras.ANO_LETIVO_ATIVO], key=PREFIXO + "ano_obrigatorio",
                           help="2027 é o único ciclo ativo neste protótipo.")
    else:
        ano = st.selectbox("Ano letivo", [None, regras.ANO_LETIVO_ATIVO], key=PREFIXO + "ano_opcional",
                           format_func=lambda valor: "Não se aplica" if valor is None else str(valor))
    vinculo = st.radio("Seu vínculo com o estudante", list(regras.ROTULO_VINCULO),
                       format_func=regras.ROTULO_VINCULO.get, index=None, key=PREFIXO + "vinculo")
    titular = st.text_input("Código do estudante", max_chars=128, key=PREFIXO + "titular",
                            placeholder="EST-TESTE-001",
                            help="Use o código fictício do estudante. Não informe nome, CPF ou outros dados reais.")
    mensagem = st.text_area("Descreva o seu pedido", key=PREFIXO + "mensagem",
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
    if not st.button("Registrar solicitação", type="primary", icon=":material/send:"):
        return
    solicitacao, erros = regras.montar_solicitacao(
        titular_id=titular or "", solicitante_id=usuario.id, vinculo=vinculo, mensagem=mensagem or "",
        categoria=categoria, ano_letivo=ano, chave_idempotencia=chave,
    )
    anexos, erros_anexos = regras.preparar_anexos(aceitos)
    erros += erros_anexos
    erros += [f"Remova o arquivo recusado «{regras.texto_seguro(item.nome)}»." for item in recusados]
    if erros:
        st.error("Ainda não é possível registrar:\n\n" + "\n".join("- " + item for item in erros), icon=":material/error:")
        return
    registro = regras.criar_registro(config, ClienteAPI(config.api_url, config.api_timeout))
    try:
        confirmada = regras.confirmar_registro(solicitacao, registro.registrar(solicitacao, anexos))
    except regras.RegistroIndisponivel as aviso:
        st.info(str(aviso), icon=":material/info:")
        mostrar_previa(solicitacao, anexos)
        return
    except FalhaConexao as erro:
        st.error(erro.texto() + " Seus dados continuam preenchidos.", icon=":material/cloud_off:")
        return
    except (ValidationError, ValueError):
        st.error("A API não confirmou o registro. Nenhum protocolo foi gerado; seus dados continuam preenchidos.",
                 icon=":material/error:")
        return
    limpar_formulario(st.session_state)
    st.session_state[CHAVE_CONFIRMADA] = confirmada
    st.rerun()
