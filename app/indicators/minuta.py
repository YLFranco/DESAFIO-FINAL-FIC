"""Geração de minuta gerencial sob demanda com a versão congelada da API09."""

from hashlib import sha256
import logging
from time import monotonic
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter, ValidationError

from app.contracts.v1.base import Identificador, ModeloEstrito, Texto, Versao
from app.contracts.v1.enums import Perfil
from app.contracts.v1.models import IndicadoresV1, MedianaV1, RecorteV1, RelatorioGerencialV1, TaxaV1
from app.operational.audit import EtapaEntrada, Referencia, ServicoAuditoria
from app.operational.fila_workflows import ETAPA_GERACAO_MINUTA, GERACAO_MINUTA
from app.operational.review import ServicoProcessamento
from app.persistence.database import DatabaseError
from app.persistence.repository import (
    ConflitoPersistencia, PermissaoPersistencia, PersistenciaError, RepositorioOperacional, agora, canonico,
)
from .sqlite import ler_painel_na_sessao

LOG = logging.getLogger(__name__)
REFERENCIA_ATOR = TypeAdapter(Referencia)


class SolicitarMinuta(ModeloEstrito):
    recorte: RecorteV1
    versao_dados: Identificador
    chave_idempotencia: Identificador


class ReciboMinuta(ModeloEstrito):
    id: Identificador
    versao: Versao
    versao_dados: Texto
    repetida: bool


def _taxa(nome: str, taxa: TaxaV1) -> str:
    base = f"{taxa.numerador}/{taxa.denominador} protocolos"
    if taxa.valor is None:
        return f"{nome} sem base para cálculo ({base})."
    return f"{nome} de {base}."


def _mediana(nome: str, mediana: MedianaV1) -> str:
    amostra = f"{mediana.quantidade_validos} válidos e {mediana.quantidade_excluidos} excluídos"
    if mediana.valor is None:
        return f"{nome} sem amostra válida ({amostra})."
    return f"{nome} de {mediana.valor} minutos ({amostra})."


def redigir_minuta(indicadores: IndicadoresV1) -> str:
    recorte = indicadores.recorte
    zona = ZoneInfo(recorte.fuso)
    inicio, fim, corte = (d.astimezone(zona).isoformat() for d in (recorte.inicio, recorte.fim, recorte.corte))
    corpo = [
        f"Período de {inicio} até {fim}, com fim exclusivo e corte em {corte} ({recorte.fuso}).",
        f"Serviço {recorte.categoria or 'sem filtro'}, situação {recorte.situacao or 'sem filtro'}.",
        f"Versão dos indicadores {indicadores.versao_dados}.",
        f"O recorte contém {indicadores.protocolos_distintos} protocolos distintos, "
        f"{indicadores.protocolos_entregues} entregues e {indicadores.reenvios_idempotentes} reenvios "
        f"em {indicadores.recebimentos_incluindo_reenvio} recebimentos.",
        _taxa("Pendência documental do serviço SED10", indicadores.taxa_pendencia_documental_sed10),
        _taxa("Aprovação individual", indicadores.taxa_aprovacao_individual),
        _mediana("Mediana do tempo total", indicadores.tempo_total),
        _mediana("Mediana do tempo ativo", indicadores.tempo_ativo),
    ]
    if indicadores.protocolos_distintos == 0:
        corpo.append("O período selecionado não tem solicitações para análise.")
    return "\n".join(corpo)


def conferir_versao(session, ator, comando: SolicitarMinuta, *, instante=None) -> IndicadoresV1:
    """Recalcula o recorte e recusa uma versão que não corresponde mais ao painel."""
    indicadores = ler_painel_na_sessao(session, ator, comando.recorte, gerados_em=instante or agora()).indicadores()
    if indicadores.versao_dados != comando.versao_dados:
        raise ConflitoPersistencia("A versão do painel mudou. Consulte o recorte novamente.")
    return indicadores


def gerar_minuta(
    database, ator, comando: SolicitarMinuta, *, retrato=None, conferir_sessao=None, execucao_id: UUID | None = None,
) -> ReciboMinuta:
    if Perfil.GESTOR not in ator.perfis:
        raise PermissaoPersistencia("Perfil gestor necessário para gerar minuta")
    repositorio = RepositorioOperacional(database)
    processamento = ServicoProcessamento(database)
    payload = comando.model_dump(mode="json", exclude={"chave_idempotencia"})
    # O workflow reserva o ID da minuta antes de escrevê-la. Uma tentativa
    # revertida e o reenvio bem-sucedido ficam na trilha da mesma versão.
    relatorio_id = str(execucao_id or uuid4())
    etapa = None
    if execucao_id is not None:
        try:
            ator_id = REFERENCIA_ATOR.validate_python(ator.id)
        except ValidationError:
            # O cadastro operacional também admite IDs fora do formato técnico da trilha.
            ator_id = None
        etapa = EtapaEntrada(
            execucao_id=str(execucao_id), etapa=ETAPA_GERACAO_MINUTA, ferramenta="geracao_minuta",
            entrada_sha256=sha256(canonico(payload).encode("utf-8")).hexdigest(),
            relatorio_id=relatorio_id, relatorio_versao=1, ator_id=ator_id,
        )
    auditoria = ServicoAuditoria(database)
    inicio = monotonic()

    def auditar(session, resultado):
        if etapa is not None:
            auditoria.registrar_resultado_na_sessao(
                session, etapa, duracao_ms=int((monotonic() - inicio) * 1000), resultado=resultado,
            )

    def conferir_papel(session):
        repositorio._usuario(session, ator.id, Perfil.GESTOR)
        if conferir_sessao is not None and conferir_sessao(session).id != ator.id:
            raise PermissaoPersistencia("A sessão não corresponde ao gestor da solicitação")

    def gravar(session):
        instante = agora()
        atualizados = conferir_versao(session, ator, comando, instante=instante)
        indicadores = retrato or atualizados
        if indicadores.recorte != comando.recorte or indicadores.versao_dados != comando.versao_dados:
            raise ConflitoPersistencia("O retrato não corresponde à versão solicitada do painel.")
        relatorio = RelatorioGerencialV1(id=relatorio_id, versao=1, situacao="aguardando_revisao",
                                        criado_em=instante, indicadores=indicadores,
                                        texto=redigir_minuta(indicadores), revisao=None)
        processamento.salvar_relatorio_na_sessao(session, relatorio)
        auditar(session, "concluida")
        return {"id": relatorio.id, "versao": relatorio.versao, "versao_dados": indicadores.versao_dados}, False

    try:
        operacao = repositorio._idempotente(
            ator.id, GERACAO_MINUTA, comando.chave_idempotencia, payload, gravar, preparar=conferir_papel,
        )
    except Exception:
        if etapa is not None:
            try:
                with database.transaction() as session:
                    auditar(session, "falha")
            except (DatabaseError, PersistenciaError):
                LOG.warning("Auditoria da falha indisponível para a execução %s.", etapa.execucao_id)
        raise
    return ReciboMinuta(**operacao.dados, repetida=operacao.repetida)
