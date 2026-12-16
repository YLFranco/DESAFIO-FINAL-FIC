"""Geração de minuta gerencial sob demanda com a versão congelada da API09."""

from uuid import uuid4
from zoneinfo import ZoneInfo

from app.contracts.v1.base import Identificador, ModeloEstrito, Texto, Versao
from app.contracts.v1.enums import Perfil
from app.contracts.v1.models import IndicadoresV1, MedianaV1, RecorteV1, RelatorioGerencialV1, TaxaV1
from app.operational.review import ServicoProcessamento
from app.persistence.repository import ConflitoPersistencia, PermissaoPersistencia, RepositorioOperacional, agora
from .sqlite import ler_painel_na_sessao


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


def gerar_minuta(database, ator, comando: SolicitarMinuta, *, retrato=None, conferir_sessao=None) -> ReciboMinuta:
    if Perfil.GESTOR not in ator.perfis:
        raise PermissaoPersistencia("Perfil gestor necessário para gerar minuta")
    repositorio = RepositorioOperacional(database)
    processamento = ServicoProcessamento(database)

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
        relatorio = RelatorioGerencialV1(id=str(uuid4()), versao=1, situacao="aguardando_revisao",
                                        criado_em=instante, indicadores=indicadores,
                                        texto=redigir_minuta(indicadores), revisao=None)
        processamento.salvar_relatorio_na_sessao(session, relatorio)
        return {"id": relatorio.id, "versao": relatorio.versao, "versao_dados": indicadores.versao_dados}, False

    operacao = repositorio._idempotente(ator.id, "gerar_minuta_gerencial", comando.chave_idempotencia,
                                       comando.model_dump(mode="json", exclude={"chave_idempotencia"}), gravar,
                                       preparar=conferir_papel)
    return ReciboMinuta(**operacao.dados, repetida=operacao.repetida)
