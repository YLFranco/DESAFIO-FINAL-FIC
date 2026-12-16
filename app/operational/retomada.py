"""Retoma o atendimento em uma execução nova, a partir da decisão humana já persistida (IA08).

O n8n não espera a revisão. Cada decisão gravada pela API07 é um evento, e a execução que o
atende só lê e confere. Decidir, editar e liberar continuam nas rotas humanas.
"""

from collections import Counter
from hashlib import sha256
from itertools import islice

from sqlalchemy import func, select

from app.contracts.v1.base import Identificador, ModeloEstrito, Protocolo, Texto, Versao
from app.contracts.v1.enums import DecisaoRevisao
from app.persistence.models import (
    Evento, RevisaoGerencial, RevisaoIndividual, Solicitacao, VersaoGerencial, VersaoIndividual,
)
from app.persistence.repository import ConflitoPersistencia, RegistroNaoEncontrado, canonico
from .audit import TIPO_EVENTO, EtapaEntrada, FalhaEtapa, ServicoAuditoria
from .review import fingerprint

ETAPA = "conferir-decisao"
REGISTROS = {
    "decisao_humana_individual": (VersaoIndividual, RevisaoIndividual),
    "decisao_humana_gerencial": (VersaoGerencial, RevisaoGerencial),
}


class ReciboRetomada(ModeloEstrito):
    # Sem docstring: ela entraria no contrato exportado. Não leva texto, justificativa nem revisor.
    execucao_id: Identificador
    evento_id: int
    protocolo: Protocolo | None
    artefato_id: Identificador
    versao: Versao
    decisao: DecisaoRevisao
    situacao: Texto
    versao_vigente: bool
    repetida: bool


def execucao_da_retomada(evento_id: int) -> str:
    return f"RETOMADA-{evento_id}"


def decisoes_pendentes(database, *, tentativas: int, limite: int) -> list[int]:
    """Decisões sem conferência concluída. As que já falharam ``tentativas`` vezes saem do disparo automático."""
    detalhe = Evento.detalhes
    with database.session() as session:
        concluidas, falhas = set(), Counter()
        for execucao, resultado in session.execute(
                select(detalhe["execucao_id"].as_string(), detalhe["resultado"].as_string())
                .where(Evento.tipo == TIPO_EVENTO, detalhe["etapa"].as_string() == ETAPA)):
            if resultado == "concluida":
                concluidas.add(execucao)
            else:
                falhas[execucao] += 1
        ids = session.scalars(select(Evento.id).where(Evento.tipo.in_(REGISTROS)).order_by(Evento.id))
        return list(islice((i for i in ids if execucao_da_retomada(i) not in concluidas
                            and falhas[execucao_da_retomada(i)] < tentativas), limite))


def _conferir(session, evento):
    """Evento, revisão e versão precisam descrever a mesma decisão sobre o mesmo conteúdo."""
    classe_versao, classe_revisao = REGISTROS[evento.tipo]
    detalhes = evento.detalhes
    chave = (detalhes["artefato_id"], detalhes["versao"])
    versao, revisao = session.get(classe_versao, chave), session.get(classe_revisao, chave)
    individual = evento.protocolo is not None
    if (versao is None or revisao is None or (individual and versao.protocolo != evento.protocolo)
            or versao.payload["revisao"] != revisao.payload
            or (revisao.decisao, revisao.revisor_id) != (detalhes["decisao"], evento.ator_id)
            or fingerprint(versao.payload) != detalhes["sha256"]):
        raise ConflitoPersistencia("A decisão e a versão persistidas divergem do evento.")
    serie = classe_versao.protocolo == evento.protocolo if individual else classe_versao.id == chave[0]
    return {
        "protocolo": evento.protocolo, "artefato_id": chave[0], "versao": chave[1], "decisao": revisao.decisao,
        "situacao": session.get(Solicitacao, evento.protocolo).situacao if individual else versao.payload["situacao"],
        "versao_vigente": session.scalar(select(func.max(classe_versao.versao)).where(serie)) == chave[1],
    }


def retomar(database, evento_id: int) -> ReciboRetomada:
    with database.session() as session:
        evento = session.get(Evento, evento_id)
        if evento is None or evento.tipo not in REGISTROS:
            raise RegistroNaoEncontrado("Evento de decisão não encontrado.")
        detalhes, individual = evento.detalhes, evento.protocolo is not None
        entrada = EtapaEntrada(
            execucao_id=execucao_da_retomada(evento_id), etapa=ETAPA, ferramenta="validacao",
            entrada_sha256=sha256(canonico({k: detalhes[k] for k in ("artefato_id", "versao", "decisao", "sha256")})
                                  .encode()).hexdigest(),
            protocolo=evento.protocolo, relatorio_id=None if individual else detalhes["artefato_id"],
            relatorio_versao=None if individual else detalhes["versao"])
    try:
        etapa = ServicoAuditoria(database).executar_etapa(
            entrada, lambda session: _conferir(session, session.get(Evento, evento_id)))
    except FalhaEtapa:
        raise ConflitoPersistencia("A decisão e a versão persistidas divergem do evento.") from None
    # O reenvio também relê o banco: a resposta descreve o estado atual, não o da primeira conferência.
    with database.session() as session:
        return ReciboRetomada(execucao_id=etapa.execucao_id, evento_id=evento_id, repetida=etapa.repetida,
                              **_conferir(session, session.get(Evento, evento_id)))
