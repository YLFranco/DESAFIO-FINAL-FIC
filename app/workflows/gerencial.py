"""Prepara um recorte verificável e gera texto a partir dos agregados da API09."""

from app.contracts.v1.enums import Perfil
from app.contracts.v1.models import IndicadoresV1, RelatorioGerencialV1
from app.indicators.sqlite import ler_painel_em_sessao
from app.operational.auth import autenticar_em_sessao
from app.persistence.models import Evento, PapelUsuario
from app.persistence.repository import ConflitoPersistencia, PermissaoPersistencia, RepositorioOperacional, agora

SOLICITADO = "minuta_gerencial_solicitada"


def relatorio_id(evento_id):
    return f"REL-WF-{evento_id}"


def solicitar(database, credencial, ator, comando):
    repositorio = RepositorioOperacional(database)

    def preparar(session):
        vigente = autenticar_em_sessao(session, credencial)
        if (vigente.id != ator.id or Perfil.GESTOR not in vigente.perfis
                or session.get(PapelUsuario, (ator.id, Perfil.GESTOR)) is None):
            raise PermissaoPersistencia("Perfil gestor necessário para solicitar minuta.")

    def gravar(session):
        indicadores = ler_painel_em_sessao(session, ator, comando.recorte, gerados_em=agora()).indicadores()
        if indicadores.versao_dados != comando.versao_dados:
            raise ConflitoPersistencia("Atualize o painel e confira a nova versão dos indicadores.")
        evento = Evento(
            tipo=SOLICITADO, ator_id=ator.id, instante=agora(),
            detalhes={"indicadores": indicadores.model_dump(mode="json")},
        )
        session.add(evento)
        session.flush()
        return {"evento_id": evento.id, "relatorio_id": relatorio_id(evento.id)}, False

    resultado = repositorio._idempotente(
        ator.id, SOLICITADO, comando.chave_idempotencia,
        comando.model_dump(mode="json", exclude={"chave_idempotencia"}), gravar, preparar=preparar,
    )
    return dict(resultado.dados, repetida=resultado.repetida)


def _taxa(taxa):
    if taxa.valor is None:
        return "não calculável (sem denominador)"
    valor = format(taxa.valor, ".2%").replace(".", ",")
    return f"{taxa.numerador} de {taxa.denominador} ({valor})"


def _mediana(mediana):
    if mediana.valor is None:
        return "não calculável (sem tempos válidos)"
    valor = format(mediana.valor, "g").replace(".", ",")
    return f"{valor} minutos ({mediana.quantidade_validos} válidos, {mediana.quantidade_excluidos} excluídos)"


def montar_relatorio(evento):
    ind = IndicadoresV1.model_validate(evento.detalhes["indicadores"])
    recorte = ind.recorte
    texto = [
        f"Período de abertura de {recorte.inicio.isoformat()} até {recorte.fim.isoformat()} (fim exclusivo).",
        f"Corte exclusivo em {recorte.corte.isoformat()}. Fuso {recorte.fuso}.",
        f"Serviço {recorte.categoria or 'todos'}, situação {recorte.situacao or 'todas'}.",
        f"Versão dos dados {ind.versao_dados}.",
        f"O recorte tem {ind.protocolos_distintos} protocolos distintos e {ind.protocolos_entregues} entregues.",
        f"Pendência documental SED10: {_taxa(ind.taxa_pendencia_documental_sed10)}.",
        f"Aprovação individual: {_taxa(ind.taxa_aprovacao_individual)}.",
        f"Mediana até a entrega: {_mediana(ind.tempo_total)}. Mediana de tempo ativo: {_mediana(ind.tempo_ativo)}.",
    ]
    if ind.protocolos_distintos == 0:
        texto.append("A amostra está vazia. Não há base para interpretação do atendimento neste período.")
    return RelatorioGerencialV1(
        id=relatorio_id(evento.id), versao=1, situacao="aguardando_revisao",
        criado_em=evento.instante, indicadores=ind, texto=" ".join(texto), revisao=None,
    )
