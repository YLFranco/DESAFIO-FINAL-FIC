"""Coordena o processamento de uma versão já registrada e prepara revisão humana."""

from dataclasses import asdict, replace
import logging
from typing import Annotated
from uuid import uuid4

from pydantic import Field, TypeAdapter, ValidationError
from sqlalchemy import select

from app.agente import AtendimentoEncaminhado, AtendimentoRegistrado, Contexto, Recusa, executar
from app.contracts.v1.enums import Categoria, ErroCodigo, FormatoEntrada, Situacao
from app.contracts.v1.models import ExtracaoV1, MinutaIndividualV1, VerificacaoDocumentoV1
from app.persistence.models import Anexo, Extracao, Idempotencia, VersaoIndividual
from app.persistence.repository import ConflitoPersistencia, RepositorioOperacional, agora
from app.services.indice.embeddings import UsoEmbeddings, observar_embeddings
from .audit import AUDITORIA_TENTATIVA, DetalhesTentativaWorkflow, NomeTecnico, Referencia
from .auth import AcessoRecusado
from .limites_workflow import FalhaTransitoria, LimiteWorkflow, LimitesWorkflow, OrcamentoWorkflow
from .permissions import autorizar_solicitacao
from .review import ServicoProcessamento, TRANSICOES_OPERACIONAIS, pode_reprocessar_anexo


OPERACAO = "ia07_atendimento"
IDS_FONTES = TypeAdapter(Annotated[list[Referencia], Field(max_length=100)])
MODELO_AUDITORIA = TypeAdapter(NomeTecnico | None)
LOG = logging.getLogger(__name__)


class FalhaFerramenta(Recusa):
    """Conserva o status da extração ou da orientação quando o encaminhamento roda como ferramenta."""

    def __init__(self, resposta):
        super().__init__(resposta.status, resposta.erro.codigo, resposta.erro.mensagem, resposta.erro.detalhes)


def _chamar(nome, argumentos, contexto):
    resposta = executar(nome, argumentos, contexto)
    if resposta.erro is not None:
        if resposta.status == 503:
            erros = {d.tipo for d in resposta.erro.detalhes}
            if "prazo_excedido" in erros:
                raise LimiteWorkflow("prazo_excedido")
            if "banco_ocupado" in erros:
                raise FalhaTransitoria("banco_ocupado")
        raise FalhaFerramenta(resposta)
    return resposta.dados


def _conferir_pedido(session, pedido, evento, *, anexo_novo=None):
    destinos = TRANSICOES_OPERACIONAIS.get(pedido.situacao, ())
    pode_processar = (
        pedido.situacao == Situacao.EM_PROCESSAMENTO or Situacao.EM_PROCESSAMENTO in destinos
        or (anexo_novo in evento.anexos and pode_reprocessar_anexo(session, pedido, anexo_novo))
    )
    if pedido.versao != evento.versao_solicitacao or not pode_processar:
        raise ConflitoPersistencia("Estado ou versão do atendimento mudou.")
    anexos = [session.get(Anexo, anexo_id) for anexo_id in evento.anexos]
    if any(anexo is None or anexo.protocolo != pedido.protocolo for anexo in anexos):
        raise AcessoRecusado("Recurso não encontrado para este usuário.", 404)
    if pedido.situacao == Situacao.AGUARDANDO_COMPLEMENTACAO and not any(
        anexo.recebido_em >= pedido.atualizada_em for anexo in anexos
    ):
        raise ConflitoPersistencia("O complemento exige um anexo posterior à pendência.")


def _audio_para_escuta(extracao):
    return extracao.formato == FormatoEntrada.AUDIO and extracao.erro is not None and any(
        detalhe.tipo == "processamento_externo_desabilitado" for detalhe in extracao.erro.detalhes
    )


def preparar_atendimento(contexto: Contexto, evento: AtendimentoRegistrado, *, limites=None,
                         conferir_registro=None, anexo_novo=None, anexos_excedentes=False,
                         fundamentar_documentacao=False) -> AtendimentoEncaminhado:
    """Recebe contexto montado no servidor. Grava extrações, minuta e recibo atomicamente."""
    db = contexto.database
    pessoa = contexto.autenticar()
    repo = RepositorioOperacional(db)
    processamento = ServicoProcessamento(db)
    uso_embeddings = UsoEmbeddings()

    def autorizar(session):
        return autorizar_solicitacao(session, contexto.autenticar_em(session), evento.protocolo)

    def conferir(session, pedido):
        if conferir_registro is not None:
            conferir_registro(session)
        _conferir_pedido(session, pedido, evento, anexo_novo=anexo_novo)

    def registrar_tentativa(medicao, valor):
        try:
            fontes = IDS_FONTES.validate_python(sorted({f.id for f in getattr(valor, "fontes", ())}))
        except ValidationError:
            fontes = []
            LOG.warning("IDs de fontes omitidos do registro da execução %s.", contexto.correlacao_id)
        try:
            modelo = MODELO_AUDITORIA.validate_python(uso_embeddings.modelo)
        except ValidationError:
            modelo = None
        with db.transaction() as session:
            autorizar(session)
            detalhes = DetalhesTentativaWorkflow(**asdict(medicao), execucao_id=str(contexto.correlacao_id),
                                                  fontes_ids=fontes, modelo=modelo, versao_prompt=None,
                                                  tokens_consumidos=uso_embeddings.tokens)
            repo._evento(session, AUDITORIA_TENTATIVA, protocolo=evento.protocolo, ator_id=pessoa.id,
                         detalhes=detalhes.model_dump(mode="json"))

    orcamento = OrcamentoWorkflow(limites or LimitesWorkflow.do_ambiente(), observar=registrar_tentativa)
    contexto_ferramenta = replace(contexto, prazo=orcamento.prazo)

    def consultar(nome, argumentos):
        def chamar(_):
            nonlocal uso_embeddings
            with observar_embeddings() as uso_embeddings:
                return _chamar(nome, argumentos, contexto_ferramenta)

        return orcamento.chamar(nome, chamar, idempotente=True)

    with db.session() as session:
        pedido = autorizar(session)
        recibo = session.scalar(select(Idempotencia).where(Idempotencia.titular_id == pessoa.id,
                                 Idempotencia.operacao == OPERACAO, Idempotencia.chave == evento.chave_idempotencia))
        repetida = recibo is not None
        if not repetida:
            conferir(session, pedido)
        categoria, ciclo = pedido.categoria, pedido.ano_letivo
        prontas = {}
        for anexo_id in (() if repetida else evento.anexos):
            anterior = session.scalar(select(Extracao).where(Extracao.anexo_id == anexo_id)
                                      .order_by(Extracao.versao.desc()).limit(1))
            if anterior is not None:
                prontas[anexo_id] = ExtracaoV1.model_validate(anterior.payload)

    extracoes = []
    orientacao = None
    base_documental = None
    consulta_documental = fundamentar_documentacao and categoria == Categoria.SED10 and bool(evento.anexos)
    # Chamadas externas ou OCR ficam fora da transação SQLite. Nenhum efeito é publicado aqui.
    if not repetida:
        if evento.pergunta_geral:
            orientacao = consultar("rag", {"pergunta": evento.pergunta_geral, "categoria": categoria, "ano_letivo": ciclo})
        else:
            extracoes = [prontas.get(i) or consultar("extracao", {"anexo_id": i}) for i in evento.anexos]
            if consulta_documental:
                # O conector recebe somente a pergunta geral, o serviço e o ciclo.
                try:
                    evidencia = consultar("rag", {
                        "pergunta": "Quais documentos para matrícula?", "categoria": categoria, "ano_letivo": ciclo,
                    })
                except FalhaFerramenta as erro:
                    if erro.codigo != ErroCodigo.FONTE_INDISPONIVEL:
                        raise
                else:
                    if evidencia.resultado == "fundamentada" and evidencia.ano_letivo == ciclo:
                        base_documental = evidencia

    def encaminhar(session):
        orcamento.tempo_restante()
        pedido = autorizar(session)
        conferir(session, pedido)
        if pedido.situacao != Situacao.EM_PROCESSAMENTO:
            processamento.transicionar_na_sessao(
                session, pedido.protocolo, pedido.versao, Situacao.EM_PROCESSAMENTO, anexo_novo=anexo_novo,
            )
        pendencias = []
        for extracao in extracoes:
            if _audio_para_escuta(extracao):
                # O WAV passou pelas barreiras locais. A política deste fluxo
                # encaminha o original ao revisor sem ocupar a versão da extração.
                pendencias.append(f"O áudio do anexo {extracao.anexo_id} precisa de escuta pelo revisor.")
                continue
            if extracao.anexo_id not in prontas:
                repo.salvar_extracao_na_sessao(session, extracao)
            if extracao.estado != "concluida":
                pendencias.append(f"A extração do anexo {extracao.anexo_id} requer conferência.")
        ultima = session.scalar(select(VersaoIndividual).where(VersaoIndividual.protocolo == evento.protocolo)
                               .order_by(VersaoIndividual.versao.desc()).limit(1))
        texto = "A documentação foi processada. Confira os campos e suas origens na revisão."
        fontes = []
        if anexos_excedentes:
            pendencias.append("O protocolo tem mais anexos que o limite do processamento automático. Confira os demais originais.")
        if base_documental is not None:
            texto += "\n\n" + base_documental.texto
            fontes = base_documental.fontes
        elif consulta_documental:
            pendencias.append("O acervo autorizado não confirmou a orientação documental para este serviço e ciclo.")
        if orientacao is not None:
            texto = orientacao.texto
            fontes = orientacao.fontes
            pendencias = ["O acervo exige esclarecimento ou revisão da orientação."] if orientacao.requer_revisao else []
        minuta = MinutaIndividualV1(id=ultima.id if ultima else str(uuid4()), protocolo=evento.protocolo,
                                   versao=ultima.versao + 1 if ultima else 1, situacao="aguardando_revisao",
                                   categoria=pedido.categoria, ano_letivo=pedido.ano_letivo, texto=texto,
                                   fontes=fontes, pendencias=pendencias,
                                   verificacoes=[VerificacaoDocumentoV1(codigo=campo.nome, estado=campo.estado,
                                                                       justificativa="Campo lido na extração privada.",
                                                                       origens=[campo.origem])
                                                 for e in extracoes for campo in e.campos if campo.origem is not None],
                                   criada_em=agora(), revisao=None)
        processamento.salvar_minuta_na_sessao(session, minuta)
        orcamento.tempo_restante()
        return {"protocolo": minuta.protocolo, "minuta_id": minuta.id, "versao_minuta": minuta.versao}, False

    resultado = repo._idempotente(pessoa.id, OPERACAO, evento.chave_idempotencia,
                                 evento.model_dump(mode="json", exclude={"chave_idempotencia"}), encaminhar,
                                 preparar=autorizar)
    return AtendimentoEncaminhado(**resultado.dados, repetida=resultado.repetida)
