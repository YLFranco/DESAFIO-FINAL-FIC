"""Fronteira de eventos explícita; aliases externos não alteram o motor."""

from datetime import datetime
import unicodedata

from app.contracts.v1.enums import Categoria, DecisaoRevisao, Situacao
from .engine import BaseIndicadores, EventoMetrico, HistoricoInsuficiente, PedidoBase


def _chave(valor):
    return "_".join("".join(c for c in unicodedata.normalize("NFKD", str(valor).casefold())
                            if not unicodedata.combining(c)).split())


def _data(valor):
    return valor if isinstance(valor, datetime) else datetime.fromisoformat(valor)


def _motivo(valor):
    return "documental" if _chave(valor) in {"documental", "complementacao_documental"} else str(valor or "").strip()


def normalizar_evento(identificador, protocolo, instante, tipo, detalhes, *, ordem=0):
    """API07 atual + aliases documentados. Não deriva valores de snapshots atuais."""
    tipo = _chave(tipo)
    instante = _data(instante)
    saida = []

    def adicionar(acao, **campos):
        indice = len(saida)
        saida.append(EventoMetrico(f"{identificador}:{indice}", protocolo, instante,
                                  ordem * 10 + indice, acao, **campos))

    if tipo == "solicitacao_recebida":
        adicionar("recebimento", chave=detalhes.get("chave_idempotencia"), reenvio=detalhes.get("reenvio"))
    elif tipo in {"situacao_alterada", "processamento_alterado", "minuta_registrada"}:
        try:
            adicionar("estado", anterior=Situacao(detalhes["situacao_anterior"]), nova=Situacao(detalhes["situacao_nova"]))
        except (ValueError, KeyError) as exc:
            raise HistoricoInsuficiente("transicao_sem_estados") from exc
        acao = detalhes.get("pendencia_acao")
        if detalhes.get("situacao_nova") == Situacao.AGUARDANDO_COMPLEMENTACAO and acao != "abertura":
            raise HistoricoInsuficiente("pendencia_nao_instrumentada")
        if acao:
            if acao not in {"abertura", "resolucao"}:
                raise HistoricoInsuficiente("acao_pendencia_desconhecida")
            adicionar("pendencia_aberta" if acao == "abertura" else "pendencia_resolvida",
                      pendencia_id=detalhes.get("pendencia_id"), motivo=_motivo(detalhes.get("motivo")))
    elif tipo in {"decisao_humana_individual", "revisao_individual"}:
        try:
            adicionar("decisao", decisao=DecisaoRevisao(detalhes["decisao"]))
        except (ValueError, KeyError) as exc:
            raise HistoricoInsuficiente("decisao_nao_instrumentada") from exc
    elif tipo == "resposta_entregue":
        adicionar("entrega")
    elif tipo in {"processamento_iniciado", "processamento_encerrado"}:
        adicionar("inicio_ativo" if tipo.endswith("iniciado") else "fim_ativo")
    elif tipo in {"pendencia_aberta", "pendencia_resolvida"}:
        adicionar(tipo, pendencia_id=detalhes.get("pendencia_id"), motivo=_motivo(detalhes.get("motivo")))
    # Outros eventos de auditoria (anexos, edição, RAG, reenvio de resposta) não
    # são contados como solicitações ou decisões. Eventos semânticos reconhecidos
    # acima exigem seus campos; não são silenciosamente descartados.
    return tuple(saida)


def base_de_registros(envios, eventos):
    """Adapter de registros tabulares/CSV com aliases QA01, sem ler arquivos.

    Suporta protocolo/protocolo_referencia, instante/aberto_em, categoria/servico,
    chave_idempotencia/chave_reenvio. Produção nunca importa calculador/gabarito.
    """
    pedidos, normalizados, recebidos = {}, [], set()
    for numero, envio in enumerate(sorted(envios, key=lambda r: _data(r.get("instante", r.get("aberto_em"))))):
        protocolo = envio.get("protocolo", envio.get("protocolo_referencia"))
        instante = _data(envio.get("instante", envio.get("aberto_em")))
        categoria = Categoria(envio.get("categoria", envio.get("servico")))
        chave = envio.get("chave_idempotencia", envio.get("chave_reenvio"))
        if not protocolo or not chave:
            raise HistoricoInsuficiente("recebimento_tabular_incompleto")
        if protocolo in pedidos and pedidos[protocolo].categoria != categoria:
            raise HistoricoInsuficiente("categoria_divergente_reenvio")
        pedidos.setdefault(protocolo, PedidoBase(protocolo, categoria, instante))
        normalizados.append(EventoMetrico("recebimento:" + str(envio.get("envio", numero)), protocolo,
                                         instante, numero, "recebimento", chave=chave,
                                         reenvio=(protocolo, chave) in recebidos))
        recebidos.add((protocolo, chave))
    for numero, evento in enumerate(eventos):
        protocolo = evento.get("protocolo", evento.get("protocolo_referencia"))
        instante, tipo = _data(evento["instante"]), _chave(evento["tipo"])
        referencia = evento.get("referencia_ou_resultado")
        identificador = "tabular:" + str(evento.get("evento", numero))
        detalhes = dict(evento.get("detalhes", {}))
        extras = []
        if tipo in {"pendencia_aberta", "pendencia_resolvida"}:
            detalhes.update(pendencia_id=evento.get("pendencia_id", f"{protocolo}:{referencia}"),
                            motivo=evento.get("motivo", referencia))
            if tipo == "pendencia_aberta":
                extras.append(("estado", dict(nova=Situacao.AGUARDANDO_COMPLEMENTACAO)))
        elif tipo == "minuta_enviada_a_revisao":
            extras.append(("estado", dict(nova=Situacao.AGUARDANDO_REVISAO)))
        elif tipo == "decisao_individual":
            decisao = DecisaoRevisao(_chave(referencia))
            extras.append(("decisao", dict(decisao=decisao)))
            destino = {DecisaoRevisao.APROVADA: Situacao.APROVADA,
                       DecisaoRevisao.REPROVADA: Situacao.EM_CORRECAO,
                       DecisaoRevisao.SOLICITAR_CORRECAO: Situacao.EM_CORRECAO,
                       DecisaoRevisao.SOLICITAR_COMPLEMENTACAO: Situacao.AGUARDANDO_COMPLEMENTACAO}[decisao]
            extras.append(("estado", dict(nova=destino)))
        elif tipo == "resposta_entregue":
            extras.append(("estado", dict(nova=Situacao.RESPONDIDA)))
        for subindice, (acao, campos) in enumerate(extras):
            normalizados.append(EventoMetrico(f"{identificador}:marco:{subindice}", protocolo, instante,
                                             numero * 10 + subindice, acao, **campos))
        convertidos = normalizar_evento(identificador, protocolo, instante, tipo, detalhes, ordem=numero)
        # Marcos tabulares antecedem o evento associado no mesmo instante.
        normalizados.extend(EventoMetrico(**{**vars(e), "ordem": e.ordem + len(extras)}) for e in convertidos)
    return BaseIndicadores(tuple(pedidos.values()), tuple(normalizados))
