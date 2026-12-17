"""Leitura pública de um protocolo já autorizado para o titular."""

from sqlalchemy import select

from app.contracts.v1 import AnexoV1, RespostaPublicaV1, SolicitacaoV1
from app.contracts.v1.acompanhamento import EventoCidadao, PendenciaCidadao, ProtocoloCidadao
from app.contracts.v1.enums import Situacao
from app.persistence.models import Anexo, EntregaIndividual, Evento
from app.persistence.repository import RepositorioOperacional


TRANSICOES_PUBLICAS = {
    Situacao.EM_PROCESSAMENTO: "Pedido em processamento.",
    Situacao.AGUARDANDO_COMPLEMENTACAO: "Solicitado complemento de documentos.",
    Situacao.AGUARDANDO_REVISAO: "Pedido encaminhado para revisão.",
    Situacao.ERRO_PROCESSAMENTO: "Houve uma falha no processamento.",
}
PENDENCIA_DOCUMENTAL = "Envie os documentos solicitados neste mesmo protocolo."
EVENTOS_PUBLICOS = (
    "anexo_registrado", "situacao_alterada", "processamento_alterado", "minuta_registrada", "resposta_entregue",
)
ETAPAS_INTERNAS = {Situacao.APROVADA, Situacao.REPROVADA, Situacao.EM_CORRECAO}


def projetar_pedido(pedido: SolicitacaoV1) -> SolicitacaoV1:
    if pedido.situacao in ETAPAS_INTERNAS:
        return pedido.model_copy(update={"situacao": Situacao.AGUARDANDO_REVISAO})
    return pedido


def anexos_do_protocolo(session, protocolo: str) -> list[AnexoV1]:
    consulta = select(Anexo.payload).where(Anexo.protocolo == protocolo).order_by(Anexo.recebido_em, Anexo.id)
    return [AnexoV1.model_validate(payload) for payload in session.scalars(consulta)]


def resposta_liberada(session, pedido) -> RespostaPublicaV1 | None:
    if pedido.situacao != Situacao.RESPONDIDA:
        return None
    entrega = session.scalar(select(EntregaIndividual).where(
        EntregaIndividual.protocolo == pedido.protocolo,
    ).order_by(EntregaIndividual.entregue_em.desc(), EntregaIndividual.id.desc()).limit(1))
    if entrega is None:
        return None
    return RespostaPublicaV1.model_validate(entrega.payload["resposta"])


def consultar_andamento(session, pedido) -> ProtocoloCidadao:
    anexos = anexos_do_protocolo(session, pedido.protocolo)
    ids_anexos = {anexo.id for anexo in anexos}
    historico = [EventoCidadao(instante=pedido.criada_em, descricao="Solicitação recebida.")]
    pendencias: dict[str, PendenciaCidadao] = {}
    aberta = None
    consulta = select(Evento).where(
        Evento.protocolo == pedido.protocolo, Evento.tipo.in_(EVENTOS_PUBLICOS),
    ).order_by(Evento.id)
    resposta = resposta_liberada(session, pedido)
    for evento in session.scalars(consulta):
        dados = evento.detalhes
        if evento.tipo == "anexo_registrado":
            if dados.get("anexo_id") not in ids_anexos:
                continue
            descricao = "Documento recebido."
            if aberta is not None:
                pendencias[aberta] = pendencias[aberta].model_copy(update={"situacao": "complemento_enviado"})
                descricao = "Documento de complemento recebido."
        elif evento.tipo == "resposta_entregue":
            if resposta is None:
                continue
            descricao = "Resposta liberada."
        else:
            destino = dados.get("situacao_nova")
            descricao = TRANSICOES_PUBLICAS.get(destino)
            if descricao is None:
                continue
            pendencia_id = dados.get("pendencia_id")
            if destino == Situacao.AGUARDANDO_COMPLEMENTACAO and isinstance(pendencia_id, str):
                aberta = pendencia_id
                pendencias[aberta] = PendenciaCidadao(id=f"PEND-{evento.id}", descricao=PENDENCIA_DOCUMENTAL,
                                                      situacao="aberta")
            elif dados.get("pendencia_acao") == "resolucao" and aberta is not None and pendencia_id == aberta:
                pendencias[aberta] = pendencias[aberta].model_copy(update={"situacao": "resolvida"})
                aberta = None
        historico.append(EventoCidadao(instante=evento.instante, descricao=descricao))
    if pedido.situacao == Situacao.AGUARDANDO_COMPLEMENTACAO and aberta is None:
        pendencias["legada"] = PendenciaCidadao(id=f"PEND-LEGADA-{pedido.versao}", descricao=PENDENCIA_DOCUMENTAL,
                                                situacao="aberta")
    return ProtocoloCidadao(solicitacao=projetar_pedido(RepositorioOperacional._solicitacao_contrato(pedido)), anexos=anexos,
                           historico=sorted(historico, key=lambda evento: evento.instante),
                           pendencias=list(pendencias.values()), resposta=resposta)
