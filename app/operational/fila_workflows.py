"""Coordena disparos sobre os registros idempotentes da IA07 e da IA09."""

from contextlib import contextmanager
from datetime import timedelta
from hashlib import sha256
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_, select

from app.contracts.v1.base import DataHora, ModeloEstrito
from app.persistence.database import DatabaseBusy
from app.persistence.models import Idempotencia
from app.persistence.repository import ConflitoPersistencia, RegistroNaoEncontrado, agora, canonico
from .limites_workflow import FalhaTransitoria, LimitesWorkflow

ATENDIMENTOS = "ia07_registrar_workflow"
MINUTAS = "ia09_registrar_workflow"
GERACAO_MINUTA = "gerar_minuta_gerencial"
ETAPA_GERACAO_MINUTA = "gerar-minuta"
FLUXOS = {ATENDIMENTOS: "atendimentos", MINUTAS: "minutas-gerenciais"}
RECIBOS = {ATENDIMENTOS: ("ia07_atendimento", "evento"), MINUTAS: (GERACAO_MINUTA, "comando")}


class Despacho(ModeloEstrito):
    estado: Literal["pendente", "em_processamento", "concluida", "falha", "substituida"] = "pendente"
    tentativas: int = 0
    reservada_ate: DataHora | None = None
    motivo: Literal["sessao_encerrada", "versao_divergente", "limite_tentativas", "falha_workflow"] | None = None


class FalhaHTTPWorkflow(HTTPException):
    """Preserva a resposta da ferramenta e sinaliza falhas transitórias ao despachante."""

    def __init__(self, status_code, detail, *, transitoria=False):
        super().__init__(status_code, detail=detail)
        self.transitoria = transitoria


def buscar_registro(session, operacao, execucao_id: UUID):
    row = session.scalars(select(Idempotencia).where(
        Idempotencia.operacao == operacao,
        Idempotencia.resultado["execucao_id"].as_string() == str(execucao_id),
    )).one_or_none()
    if row is None:
        raise RegistroNaoEncontrado("Execução de workflow inexistente.")
    return row


def _identidade_recibo(row):
    operacao, campo = RECIBOS[row.operacao]
    dados = row.resultado[campo].copy()
    chave = dados.pop("chave_idempotencia")
    return operacao, chave, sha256(canonico(dados).encode()).hexdigest()


def recibo_gravado(session, row) -> dict | None:
    operacao, chave, hash_dados = _identidade_recibo(row)
    return session.scalar(select(Idempotencia.resultado).where(
        Idempotencia.titular_id == row.titular_id, Idempotencia.operacao == operacao,
        Idempotencia.chave == chave, Idempotencia.payload_sha256 == hash_dados,
    ))


def _registros_da_minuta(titular_id, chave):
    return select(Idempotencia).where(
        Idempotencia.operacao == MINUTAS,
        Idempotencia.titular_id == titular_id,
        Idempotencia.resultado["comando"]["chave_idempotencia"].as_string() == chave,
    ).order_by(Idempotencia.id)


def conferir_chave_minuta(session, titular_id, comando) -> bool:
    """Confere a entrada e indica se a geração já tem recibo para esta chave."""
    dados = comando.copy()
    chave = dados.pop("chave_idempotencia")
    registro = session.scalar(select(Idempotencia).where(
        Idempotencia.operacao == GERACAO_MINUTA,
        Idempotencia.titular_id == titular_id,
        Idempotencia.chave == chave,
    ))
    tem_recibo = registro is not None
    if not tem_recibo:
        registro = session.scalar(_registros_da_minuta(titular_id, chave).limit(1))
        dados = comando
    if registro is not None and registro.payload_sha256 != sha256(canonico(dados).encode()).hexdigest():
        raise ConflitoPersistencia("Chave de reenvio ja usada com outro conteudo")
    return tem_recibo


def execucoes_da_minuta(session, relatorio_id, versao) -> tuple[str, ...]:
    """Segue o recibo às referências de sessão com a mesma chave e entrada."""
    recibo = session.scalars(select(Idempotencia).where(
        Idempotencia.operacao == GERACAO_MINUTA,
        Idempotencia.resultado["id"].as_string() == relatorio_id,
        Idempotencia.resultado["versao"].as_integer() == versao,
    )).one_or_none()
    if recibo is None:
        return ()
    return tuple(
        registro.resultado["execucao_id"]
        for registro in session.scalars(_registros_da_minuta(recibo.titular_id, recibo.chave))
        if _identidade_recibo(registro)[2] == recibo.payload_sha256
    )


def progresso(row) -> Despacho:
    return Despacho.model_validate(row.resultado.get("despacho") or {})


def registrar_progresso(row, despacho: Despacho) -> None:
    row.resultado = {**row.resultado, "despacho": despacho.model_dump(mode="json")}


def situacao_despacho(despacho, limites, instante) -> Despacho:
    if despacho.estado != "em_processamento":
        return despacho
    if despacho.reservada_ate is not None and despacho.reservada_ate > instante:
        return despacho
    if despacho.tentativas >= limites.tentativas:
        return Despacho(estado="falha", tentativas=despacho.tentativas, motivo="limite_tentativas")
    return Despacho(tentativas=despacho.tentativas)


def referencias_pendentes(database, *, limite, limites):
    detalhe = Idempotencia.resultado["despacho"]["estado"].as_string()
    with database.session() as session:
        consulta = select(Idempotencia).where(
            Idempotencia.operacao.in_(FLUXOS),
            or_(detalhe.is_(None), detalhe.in_(("pendente", "em_processamento"))),
        ).order_by(Idempotencia.id)
        instante = agora()
        pendentes = []
        for row in session.scalars(consulta):
            despacho = situacao_despacho(progresso(row), limites, instante)
            if (despacho.estado == "pendente" and despacho.tentativas < limites.tentativas
                    and recibo_gravado(session, row) is None):
                pendentes.append((row.concluida_em, FLUXOS[row.operacao], row.resultado["execucao_id"]))
                if len(pendentes) == limite:
                    break
        return pendentes


def _classificar_falha(erro):
    status = getattr(erro, "status_code", getattr(erro, "status", None))
    if status in (401, 403):
        return "sessao_encerrada", False
    if status == 409 or isinstance(erro, ConflitoPersistencia):
        return "versao_divergente", False
    transitoria = isinstance(erro, (DatabaseBusy, FalhaTransitoria)) or getattr(erro, "transitoria", False) or status == 429
    return "falha_workflow", transitoria


def _terminar(database, operacao, execucao_id, tentativa, estado, motivo=None):
    with database.transaction() as session:
        row = buscar_registro(session, operacao, execucao_id)
        atual = progresso(row)
        if atual.estado == "em_processamento" and atual.tentativas == tentativa:
            registrar_progresso(row, Despacho(estado=estado, tentativas=tentativa, motivo=motivo))


@contextmanager
def executar_registro(database, operacao, execucao_id, *, automatico=False):
    limites = LimitesWorkflow.do_ambiente()
    tentativa = None
    with database.transaction() as session:
        row = buscar_registro(session, operacao, execucao_id)
        instante = agora()
        despacho = situacao_despacho(progresso(row), limites, instante)
        if recibo_gravado(session, row) is None:
            if despacho.estado in {"substituida", "em_processamento"}:
                raise ConflitoPersistencia("O registro foi substituído ou já está em processamento.")
            if automatico and (despacho.estado == "falha" or despacho.tentativas >= limites.tentativas):
                raise ConflitoPersistencia("A execução exige conferência para novo disparo.")
            tentativa = despacho.tentativas + 1
            registrar_progresso(row, Despacho(
                estado="em_processamento", tentativas=tentativa,
                reservada_ate=instante + timedelta(seconds=limites.duracao_s + 30),
            ))
        dados = row.resultado.copy()
    try:
        yield dados
    except Exception as erro:
        if tentativa is not None:
            motivo, transitoria = _classificar_falha(erro)
            retentar = transitoria and tentativa < limites.tentativas
            try:
                _terminar(database, operacao, execucao_id, tentativa, "pendente" if retentar else "falha",
                          "limite_tentativas" if transitoria and not retentar else motivo)
            except DatabaseBusy:
                # A reserva expira se o banco ainda estiver ocupado.
                pass
        raise
    else:
        if tentativa is not None:
            _terminar(database, operacao, execucao_id, tentativa, "concluida")
