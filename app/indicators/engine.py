"""Métricas por coorte de abertura e fotografia anterior ao corte exclusivo."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from statistics import median
from zoneinfo import ZoneInfo

from app.contracts.v1.enums import Categoria, DecisaoRevisao, Situacao
from app.contracts.v1.models import IndicadoresV1, RecorteV1


class HistoricoInsuficiente(ValueError):
    """Código sanitizado; nunca contém mensagem, nome ou protocolo individual."""

    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__("Histórico insuficiente ou inconsistente: " + codigo)


def _instante(valor):
    if not isinstance(valor, datetime) or valor.tzinfo is None or valor.utcoffset() is None:
        raise HistoricoInsuficiente("instante_sem_fuso")
    return valor.astimezone(timezone.utc)


@dataclass(frozen=True)
class PedidoBase:
    protocolo: str
    categoria: Categoria
    criada_em: datetime


@dataclass(frozen=True)
class EventoMetrico:
    id: str
    protocolo: str
    instante: datetime
    ordem: int
    tipo: str
    anterior: Situacao | None = None
    nova: Situacao | None = None
    pendencia_id: str | None = None
    motivo: str | None = None
    decisao: DecisaoRevisao | None = None
    chave: str | None = None
    reenvio: bool | None = None


@dataclass(frozen=True)
class BaseIndicadores:
    pedidos: tuple[PedidoBase, ...]
    eventos: tuple[EventoMetrico, ...]


@dataclass(frozen=True)
class PainelCalculado:
    # JSON imutável: views/consumidores sempre recebem cópias do mesmo snapshot.
    snapshot_json: str
    exclusoes: tuple[tuple[str, str, int], ...]

    def indicadores(self):
        return IndicadoresV1.model_validate_json(self.snapshot_json)


def _resumir(pedido, eventos):
    situacao, decisao = Situacao.RECEBIDA, None
    pendencias, recebimentos, chaves = {}, 0, set()
    inicio_ativo, ativo, intervalos, ativo_invalido = None, 0.0, 0, False
    entrega, ativo_entrega, valido_entrega = None, None, False

    def estado(nova, instante):
        nonlocal situacao, inicio_ativo, ativo, intervalos, ativo_invalido
        if nova == Situacao.EM_PROCESSAMENTO and situacao != Situacao.EM_PROCESSAMENTO:
            if inicio_ativo is not None:
                ativo_invalido = True
            inicio_ativo = instante
        elif nova != Situacao.EM_PROCESSAMENTO and inicio_ativo is not None:
            ativo += (instante - inicio_ativo).total_seconds() / 60
            intervalos += 1
            inicio_ativo = None
        situacao = nova

    for evento in eventos:
        instante = _instante(evento.instante)
        if instante < _instante(pedido.criada_em):
            raise HistoricoInsuficiente("evento_anterior_abertura")
        if evento.tipo == "recebimento":
            if not evento.chave or type(evento.reenvio) is not bool:
                raise HistoricoInsuficiente("recebimento_sem_chave_ou_marcador")
            if evento.reenvio != (evento.chave in chaves) or (chaves and evento.chave not in chaves):
                raise HistoricoInsuficiente("recebimento_inconsistente")
            chaves.add(evento.chave)
            recebimentos += 1
        elif evento.tipo == "estado":
            if (evento.anterior is not None and evento.anterior != situacao) or evento.nova is None:
                raise HistoricoInsuficiente("sequencia_estados_incompleta")
            estado(Situacao(evento.nova), instante)
        elif evento.tipo == "inicio_ativo":
            if inicio_ativo is not None:
                ativo_invalido = True
            inicio_ativo = instante
            situacao = Situacao.EM_PROCESSAMENTO
        elif evento.tipo == "fim_ativo":
            if inicio_ativo is None:
                ativo_invalido = True
            else:
                ativo += (instante - inicio_ativo).total_seconds() / 60
                intervalos += 1
                inicio_ativo = None
        elif evento.tipo == "pendencia_aberta":
            if not evento.pendencia_id or not evento.motivo or evento.pendencia_id in pendencias:
                raise HistoricoInsuficiente("pendencia_sem_identidade_ou_duplicada")
            pendencias[evento.pendencia_id] = evento.motivo
        elif evento.tipo == "pendencia_resolvida":
            if evento.pendencia_id not in pendencias:
                raise HistoricoInsuficiente("resolucao_sem_abertura")
            del pendencias[evento.pendencia_id]
        elif evento.tipo == "decisao":
            if evento.decisao is None:
                raise HistoricoInsuficiente("decisao_ausente")
            decisao = DecisaoRevisao(evento.decisao)
        elif evento.tipo == "entrega":
            if situacao != Situacao.RESPONDIDA:
                raise HistoricoInsuficiente("entrega_sem_estado_respondida")
            entrega = instante
            ativo_entrega = ativo
            valido_entrega = intervalos > 0 and not ativo_invalido and inicio_ativo is None
        else:
            raise HistoricoInsuficiente("tipo_evento_desconhecido")
    if not recebimentos:
        raise HistoricoInsuficiente("recebimentos_nao_instrumentados")
    if pendencias and situacao != Situacao.AGUARDANDO_COMPLEMENTACAO:
        raise HistoricoInsuficiente("pendencia_incompativel_com_estado")
    if situacao == Situacao.AGUARDANDO_COMPLEMENTACAO and not pendencias:
        raise HistoricoInsuficiente("pendencia_nao_instrumentada")
    if situacao == Situacao.RESPONDIDA and entrega is None:
        raise HistoricoInsuficiente("entrega_nao_instrumentada")
    # Uma edição posterior reabre o pedido. Uma entrega antiga não torna o
    # protocolo respondido no corte, nem integra as medianas de entregues atuais.
    entregue = situacao == Situacao.RESPONDIDA
    return dict(categoria=Categoria(pedido.categoria), criada_em=_instante(pedido.criada_em),
                situacao=situacao, decisao=decisao, recebimentos=recebimentos,
                pendencias=tuple(pendencias.values()), entregue=entregue,
                total=(entrega - _instante(pedido.criada_em)).total_seconds() / 60 if entregue else None,
                ativo=ativo_entrega if entregue and valido_entrega else None,
                motivo_ativo="sem_entrega" if not entregue else "intervalos_ausentes_ou_invalidos")


def _taxa(n, d):
    return dict(numerador=n, denominador=d, valor=n / d if d else None)


def _mediana(grupo, campo):
    valores = [p[campo] for p in grupo if p[campo] is not None]
    return dict(valor=float(median(valores)) if valores else None, quantidade_validos=len(valores),
                quantidade_excluidos=len(grupo) - len(valores), unidade="minutos")


def calcular_painel(base: BaseIndicadores, recorte: RecorteV1, *, gerados_em: datetime) -> PainelCalculado:
    """Função pura: nenhuma leitura, escrita, relógio ou estimativa de tempo ativo."""
    recorte = RecorteV1.model_validate(recorte.model_dump())
    inicio, fim, corte = map(_instante, (recorte.inicio, recorte.fim, recorte.corte))
    if corte <= inicio or (fim - inicio).days > 3660:
        raise HistoricoInsuficiente("recorte_invalido_ou_superior_dez_anos")
    _instante(gerados_em)
    pedidos = {}
    for pedido in base.pedidos:
        if pedido.protocolo in pedidos and pedidos[pedido.protocolo] != pedido:
            raise HistoricoInsuficiente("protocolo_duplicado_conflitante")
        pedidos[pedido.protocolo] = pedido
    selecionados = {p: v for p, v in pedidos.items() if inicio <= _instante(v.criada_em) < min(fim, corte)
                    and (recorte.categoria is None or v.categoria == recorte.categoria)}
    eventos, ids = defaultdict(list), {}
    for evento in base.eventos:
        if evento.protocolo not in selecionados or _instante(evento.instante) >= corte:
            continue
        if evento.id in ids:
            if ids[evento.id] != evento:
                raise HistoricoInsuficiente("evento_duplicado_conflitante")
            continue
        ids[evento.id] = evento
        eventos[evento.protocolo].append(evento)
    resumos, material = [], []
    for protocolo, pedido in sorted(selecionados.items()):
        historico = sorted(eventos[protocolo], key=lambda e: (_instante(e.instante), e.ordem, e.id))
        resumo = _resumir(pedido, historico)
        if recorte.situacao is None or resumo["situacao"] == recorte.situacao:
            resumos.append(resumo)
            material.append((asdict(pedido), [asdict(e) for e in historico]))
    # Hash somente dos fatos utilizados e recorte, sem gerados_em ou dados pessoais.
    serial = json.dumps(dict(motor="api09-v1", recorte=recorte.model_dump(mode="json"), fatos=material),
                        default=lambda v: _instante(v).isoformat() if isinstance(v, datetime) else str(v),
                        sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    versao = "api09-v1/" + sha256(serial.encode("utf-8")).hexdigest()
    fuso = ZoneInfo("America/Cuiaba")
    dia, ultimo = inicio.astimezone(fuso).date(), (fim - timedelta(microseconds=1)).astimezone(fuso).date()
    volume = Counter()
    while dia <= ultimo:
        volume[dia] = 0
        dia += timedelta(days=1)
    volume.update(p["criada_em"].astimezone(fuso).date() for p in resumos)
    servicos = Counter((p["categoria"], p["situacao"]) for p in resumos)
    decisoes = Counter({None: 0, **{d: 0 for d in DecisaoRevisao}})
    decisoes.update(p["decisao"] for p in resumos)
    pendencias = Counter(m for p in resumos for m in p["pendencias"])
    sed10 = [p for p in resumos if p["categoria"] == Categoria.SED10]
    categorias = sorted({p["categoria"] for p in resumos})
    exclusoes = Counter((str(p["categoria"]), "total_sem_entrega") for p in resumos if p["total"] is None)
    exclusoes.update((str(p["categoria"]), "ativo_" + p["motivo_ativo"]) for p in resumos if p["ativo"] is None)
    indicador = IndicadoresV1(
        versao_dados=versao, gerados_em=gerados_em, recorte=recorte,
        protocolos_distintos=len(resumos), recebimentos_incluindo_reenvio=sum(p["recebimentos"] for p in resumos),
        reenvios_idempotentes=sum(p["recebimentos"] - 1 for p in resumos),
        protocolos_entregues=sum(p["entregue"] for p in resumos),
        taxa_pendencia_documental_sed10=_taxa(sum("documental" in p["pendencias"] for p in sed10), len(sed10)),
        taxa_aprovacao_individual=_taxa(decisoes[DecisaoRevisao.APROVADA],
                                      decisoes[DecisaoRevisao.APROVADA] + decisoes[DecisaoRevisao.REPROVADA]),
        tempo_total=_mediana(resumos, "total"), tempo_ativo=_mediana(resumos, "ativo"),
        volume_por_dia=[dict(dia=d, quantidade=n) for d, n in sorted(volume.items())],
        servico_por_situacao=[dict(categoria=c, situacao=s, quantidade=n) for (c, s), n in sorted(servicos.items())],
        pendencias_por_motivo=[dict(motivo=m, quantidade=n) for m, n in sorted(pendencias.items())],
        decisoes_individuais=[dict(decisao=d, quantidade=n) for d, n in decisoes.items()],
        tempos_por_servico=[dict(categoria=c, total=_mediana([p for p in resumos if p["categoria"] == c], "total"),
                                ativo=_mediana([p for p in resumos if p["categoria"] == c], "ativo")) for c in categorias],
    )
    return PainelCalculado(indicador.model_dump_json(), tuple((c, m, n) for (c, m), n in sorted(exclusoes.items())))
