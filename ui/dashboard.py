"""UI06 (#26): dados do Dashboard gerencial, sem dependencia do Streamlit.

O gestor autenticado (UI01/API06) consulta GET /api/v1/indicadores (API09, #25)
com o token da sessao. Apenas o perfil ficticio em demonstracao local usa os
valores ja calculados de QA-IND-01 (app/examples/v1/indicadores.json) e os
recortes transcritos do gabarito da QA01 (ui/dados/ui06_recortes.json).

A interface nao calcula indicadores: ela apenas escolhe, rotula e formata os
valores do contrato IndicadoresV1. Taxas usam o `valor` do contrato; medianas
usam o `valor` e as quantidades informadas pelo contrato.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
import json
from pathlib import Path
from typing import Literal, MutableMapping, Protocol
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from app.contracts.v1 import IndicadoresV1
from app.contracts.v1.enums import Categoria, DecisaoRevisao, Perfil, Situacao
from app.contracts.v1.models import MedianaV1, TaxaV1
from app.indicators.router_workflow import ReferenciaMinuta, SituacaoSolicitacaoMinuta
from ui.conexao import ClienteAPI, FalhaConexao
from ui.sessao import CHAVE_SESSAO_API, SessaoAPI

FUSO_CUIABA = ZoneInfo("America/Cuiaba")
RAIZ = Path(__file__).resolve().parents[1]
ARQUIVO_GERAL = RAIZ / "app" / "examples" / "v1" / "indicadores.json"
ARQUIVO_RECORTES = Path(__file__).resolve().parent / "dados" / "ui06_recortes.json"

ROTULO_SITUACAO_GESTOR = {
    Situacao.RECEBIDA: "Recebida",
    Situacao.EM_PROCESSAMENTO: "Em processamento",
    Situacao.AGUARDANDO_COMPLEMENTACAO: "Aguarda complemento documental",
    Situacao.AGUARDANDO_REVISAO: "Aguarda revisão individual",
    Situacao.APROVADA: "Aprovada",
    Situacao.REPROVADA: "Reprovada",
    Situacao.EM_CORRECAO: "Em correção",
    Situacao.RESPONDIDA: "Respondida",
    Situacao.ERRO_PROCESSAMENTO: "Erro no processamento",
}
ROTULO_DECISAO = {
    DecisaoRevisao.APROVADA: "Aprovada",
    DecisaoRevisao.REPROVADA: "Reprovada",
    DecisaoRevisao.SOLICITAR_CORRECAO: "Pedido de correção",
    DecisaoRevisao.SOLICITAR_COMPLEMENTACAO: "Pedido de complemento",
    None: "Sem decisão",
}
ROTULO_MOTIVO = {"documental": "Documental"}


# --- Filtros ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class Filtros:
    """Recorte pedido pelo gestor. `fim` e exclusivo, como no contrato (RecorteV1)."""

    inicio: date
    fim: date
    categoria: Categoria | None = None
    situacao: Situacao | None = None

    @classmethod
    def por_dias(cls, primeiro: date, ultimo: date, categoria=None, situacao=None) -> "Filtros":
        """Converte o intervalo de dias exibido na tela (ultimo inclusivo) para o recorte do contrato."""
        if ultimo < primeiro:
            raise ValueError("O último dia do período não pode ser anterior ao primeiro.")
        return cls(primeiro, ultimo + timedelta(days=1), categoria, situacao)

    @property
    def ultimo_dia(self) -> date:
        return self.fim - timedelta(days=1)

    def instantes(self) -> tuple[datetime, datetime, datetime]:
        """Inicio inclusivo, fim exclusivo e corte (igual ao fim) a meia-noite de America/Cuiaba."""
        inicio, fim = (datetime.combine(dia, time.min, FUSO_CUIABA) for dia in (self.inicio, self.fim))
        return inicio, fim, fim

    def parametros(self) -> dict[str, str]:
        """Query de GET /api/v1/indicadores: um unico recorte em ISO 8601 com o fuso de Cuiaba."""
        inicio, fim, corte = self.instantes()
        parametros = {"inicio": inicio.isoformat(), "fim": fim.isoformat(), "corte": corte.isoformat()}
        if self.categoria:
            parametros["categoria"] = self.categoria.value
        if self.situacao:
            parametros["situacao"] = self.situacao.value
        return parametros

    def descrever(self) -> str:
        periodo = (f"{self.inicio:%d/%m/%Y}" if self.inicio == self.ultimo_dia
                   else f"{self.inicio:%d/%m/%Y} a {self.ultimo_dia:%d/%m/%Y}")
        servico = self.categoria.value if self.categoria else "todos os serviços"
        situacao = ROTULO_SITUACAO_GESTOR[self.situacao] if self.situacao else "todas as situações"
        return f"{periodo} · {servico} · {situacao}"

    def como_dict(self) -> dict:
        return {
            "inicio": self.inicio.isoformat(),
            "fim_exclusivo": self.fim.isoformat(),
            "categoria": self.categoria.value if self.categoria else None,
            "situacao": self.situacao.value if self.situacao else None,
        }


def filtros_do_recorte(indicadores: IndicadoresV1) -> Filtros:
    recorte = indicadores.recorte
    return Filtros(
        recorte.inicio.astimezone(FUSO_CUIABA).date(), recorte.fim.astimezone(FUSO_CUIABA).date(),
        recorte.categoria, recorte.situacao,
    )


# --- Fontes de indicadores ------------------------------------------------------------------

def periodo_recente(hoje: date | None = None) -> tuple[date, date]:
    """Ultimos sete dias, inclusive hoje, no calendario de Cuiaba."""
    hoje = hoje or datetime.now(FUSO_CUIABA).date()
    return hoje - timedelta(days=6), hoje


class IndicadoresIndisponiveis(Exception):
    """Nao ha sessao valida da API para consultar os indicadores; nada foi consultado."""


class ProcessamentoPendente(FalhaConexao):
    """A API09 respondeu 409: os indicadores do recorte ainda nao podem ser calculados."""


class RecorteNaoSimulado(Exception):
    """O filtro escolhido nao corresponde a nenhum recorte conferido com o gabarito."""


class FalhaCarga(Exception):
    """Os indicadores nao puderam ser lidos ou nao correspondem ao recorte pedido."""


def conferir_recorte(indicadores: IndicadoresV1, filtros: Filtros) -> None:
    """Confere os instantes completos de inicio, fim e corte, o fuso e os dois filtros pedidos.

    A comparacao e por instante: o retorno pode expressar os mesmos limites em UTC.
    """
    recorte = indicadores.recorte
    # Comparar em UTC também trata a meia-noite na transição do horário de verão.
    esperado = tuple(instante.astimezone(UTC) for instante in filtros.instantes())
    recebido = tuple(instante.astimezone(UTC) for instante in (recorte.inicio, recorte.fim, recorte.corte))
    if (recebido != esperado or recorte.fuso != FUSO_CUIABA.key
            or (recorte.categoria, recorte.situacao) != (filtros.categoria, filtros.situacao)):
        raise FalhaCarga("Os indicadores recebidos são de outro recorte. Confira o período e os filtros solicitados.")


class FonteIndicadores(Protocol):
    def consultar(self, filtros: Filtros) -> IndicadoresV1 | dict:
        """Indicadores ja calculados pela API para o recorte pedido."""


class SemSessaoAPI:
    """Sem sessao da API valida para o gestor: nenhum dado e consultado nem simulado."""

    def consultar(self, filtros: Filtros) -> IndicadoresV1:
        raise IndicadoresIndisponiveis(
            "Os indicadores gerenciais exigem uma sessão válida de gestor na API. Entre novamente com "
            "usuário e senha. Nenhum dado foi consultado."
        )


CAMINHO_INDICADORES = "/api/v1/indicadores"
CAMINHO_MINUTAS = "/api/v1/workflows/minutas-gerenciais"


class IndicadoresAPI:
    """GET /api/v1/indicadores (API09, #25) com o token da sessao aberta na UI01."""

    def __init__(self, cliente: ClienteAPI, sessao: SessaoAPI):
        self._cliente = cliente
        self._sessao = sessao

    def consultar(self, filtros: Filtros) -> dict:
        caminho = CAMINHO_INDICADORES + "?" + urlencode(filtros.parametros())
        try:
            return self._cliente.obter_json(caminho, token=self._sessao.token)
        except FalhaConexao as erro:
            if erro.status_http == 409:
                raise ProcessamentoPendente(
                    "A API ainda não consegue calcular os indicadores deste recorte (processamento ou histórico "
                    "incompleto). Tente mais tarde ou escolha outro período. Nenhum valor foi exibido.",
                    erro.correlacao_id, erro.status_http,
                ) from None
            if erro.status_http == 422:
                raise FalhaConexao(
                    "A API recusou o período, o corte ou os filtros pedidos (validação). Nenhum valor foi exibido.",
                    erro.correlacao_id, erro.status_http,
                ) from None
            raise

    def _conferir_previa(self, previa: SolicitacaoMinuta) -> None:
        if previa.simulacao or previa.solicitante_id != self._sessao.usuario_id:
            raise FalhaConexao("A prévia precisa pertencer à sessão atual do gestor na API.")

    def enviar_minuta(self, previa: SolicitacaoMinuta) -> ReferenciaMinuta:
        self._conferir_previa(previa)
        try:
            resposta = self._cliente.enviar_json(
                CAMINHO_MINUTAS,
                {"recorte": previa.indicadores["recorte"], "versao_dados": previa.versao_dados,
                 "chave_idempotencia": previa.chave_envio},
                token=self._sessao.token, status_esperado=202,
            )
            return ReferenciaMinuta.model_validate(resposta)
        except FalhaConexao as erro:
            if erro.status_http == 409:
                raise FalhaConexao(
                    "A API recusou esta versão do recorte. Atualize o painel e confira uma nova prévia.",
                    erro.correlacao_id, erro.status_http,
                ) from None
            raise
        except ValidationError:
            raise FalhaConexao("A API retornou uma confirmação de solicitação inválida.") from None

    def consultar_minuta(self, previa: SolicitacaoMinuta, referencia: ReferenciaMinuta) -> SituacaoSolicitacaoMinuta:
        self._conferir_previa(previa)
        try:
            resposta = self._cliente.obter_json(f"{CAMINHO_MINUTAS}/{referencia.execucao_id}", token=self._sessao.token)
            andamento = SituacaoSolicitacaoMinuta.model_validate(resposta)
        except ValidationError:
            raise FalhaConexao("A API retornou um andamento inválido para a minuta.") from None
        if andamento.execucao_id != referencia.execucao_id or andamento.versao_dados != previa.versao_dados:
            raise FalhaConexao("O andamento recebido não corresponde à execução e à versão desta prévia.")
        return andamento


def _ler_json(caminho: Path):
    return json.loads(caminho.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class CenarioSimulado:
    id: str
    descricao: str
    indicadores: IndicadoresV1

    @property
    def filtros(self) -> Filtros:
        return filtros_do_recorte(self.indicadores)


def carregar_cenarios(arquivo_geral: Path = ARQUIVO_GERAL, arquivo_recortes: Path = ARQUIVO_RECORTES,
                      ) -> list[CenarioSimulado]:
    """Recorte geral de QA-IND-01 e recortes de conferencia, todos validados pelo contrato."""
    try:
        cenarios = [CenarioSimulado("QA-IND-01", "Recorte geral, todos os serviços e situações",
                                    IndicadoresV1.model_validate(_ler_json(arquivo_geral)))]
        for item in _ler_json(arquivo_recortes)["recortes"]:
            cenarios.append(CenarioSimulado(item["id"], item["descricao"],
                                            IndicadoresV1.model_validate(item["indicadores"])))
    except (OSError, ValueError, KeyError, TypeError, ValidationError) as erro:
        raise FalhaCarga("Os indicadores simulados não puderam ser carregados.") from erro
    return cenarios


class SimulacaoIndicadores:
    """Devolve os indicadores conferidos com o gabarito; nao calcula nem interpola nada."""

    def __init__(self, carregar=carregar_cenarios):
        self._carregar = carregar

    def cenarios(self) -> list[CenarioSimulado]:
        return self._carregar()

    def consultar(self, filtros: Filtros) -> IndicadoresV1:
        for cenario in self.cenarios():
            if cenario.filtros == filtros:
                return cenario.indicadores.model_copy(deep=True)
        raise RecorteNaoSimulado(
            f"O recorte {filtros.descrever()} está fora dos cenários simulados. "
            "Escolha um dos recortes conferidos com o gabarito; os demais dependem da API09 (#25)."
        )


def consultar(fonte: FonteIndicadores, filtros: Filtros) -> IndicadoresV1:
    """Confere o retorno da fonte: contrato valido e mesmo recorte pedido."""
    try:
        resposta = fonte.consultar(filtros)
        indicadores = (resposta if isinstance(resposta, IndicadoresV1)
                       else IndicadoresV1.model_validate(resposta))
    except ValidationError as erro:
        raise FalhaCarga("Os indicadores recebidos não seguem o contrato IndicadoresV1.") from erro
    conferir_recorte(indicadores, filtros)
    return indicadores


CHAVE_SIMULACAO = "ui06_simulacao"


def criar_fonte(config, usuario, estado: MutableMapping) -> FonteIndicadores:
    """Simulacao so com perfil ficticio em ambiente local; API09 so com sessao do mesmo gestor e mesma API."""
    if usuario.perfil != Perfil.GESTOR:
        return SemSessaoAPI()
    if usuario.origem == "demo" and config.perfis_demo and config.app_env == "local":
        simulacao = estado.get(CHAVE_SIMULACAO)
        if not isinstance(simulacao, SimulacaoIndicadores):
            simulacao = estado[CHAVE_SIMULACAO] = SimulacaoIndicadores()
        return simulacao
    sessao = estado.get(CHAVE_SESSAO_API)
    if (usuario.origem == "api" and isinstance(sessao, SessaoAPI)
            and sessao.usuario_id == usuario.id and sessao.base_url == config.api_url):
        return IndicadoresAPI(ClienteAPI(config.api_url, config.api_timeout), sessao)
    return SemSessaoAPI()


# --- Formatacao (sem recalculo) -------------------------------------------------------------

NAO_CALCULAVEL = "não calculável"


def numero(valor: float, casas: int = 1) -> str:
    texto = f"{valor:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return texto.rstrip("0").rstrip(",") if "," in texto else texto


def valor_taxa(taxa: TaxaV1) -> str:
    """Usa o `valor` do contrato; denominador zero aparece como nao calculavel."""
    return NAO_CALCULAVEL if taxa.valor is None else f"{numero(taxa.valor * 100, 2)}%"


def formatar_taxa(taxa: TaxaV1) -> str:
    base = f"{taxa.numerador} de {taxa.denominador}"
    if taxa.valor is None:
        return f"{NAO_CALCULAVEL} ({base}; denominador zero)"
    return f"{valor_taxa(taxa)} ({base})"


def formatar_minutos(valor: float | None) -> str:
    return NAO_CALCULAVEL if valor is None else f"{numero(valor)} min"


def formatar_mediana(mediana: MedianaV1) -> str:
    amostra = f"{mediana.quantidade_validos} válido(s), {mediana.quantidade_excluidos} excluído(s)"
    if mediana.valor is None:
        return f"{NAO_CALCULAVEL} (sem amostra válida; {amostra})"
    return f"{formatar_minutos(mediana.valor)} ({amostra})"


# --- As cinco visoes ------------------------------------------------------------------------

Estado = Literal["dados", "zero", "sem_dados", "nao_calculavel"]

AVISO_ESTADO = {
    "zero": "Há dados no recorte e todas as quantidades desta visão são zero.",
    "sem_dados": "Sem dados nesta visão para o recorte: nenhuma solicitação atende aos filtros.",
    "nao_calculavel": "Medianas não calculáveis: nenhum protocolo do recorte tem tempo válido (sem entrega).",
}


@dataclass
class Visao:
    """Um par tabela/grafico. `linhas` alimenta os dois, com os mesmos valores do contrato."""

    id: str
    titulo: str
    grafico: str
    unidade: str
    denominador: str
    colunas: dict[str, str]
    linhas: list[dict] = field(default_factory=list)
    estado: Estado = "dados"

    @property
    def aviso(self) -> str | None:
        return AVISO_ESTADO.get(self.estado)


def _estado_contagem(linhas: list[dict], chave: str = "quantidade") -> Estado:
    if not linhas:
        return "sem_dados"
    return "zero" if all(linha[chave] == 0 for linha in linhas) else "dados"


def visao_volume(ind: IndicadoresV1) -> Visao:
    linhas = [{"dia": item.dia.strftime("%d/%m/%Y"), "data": item.dia.isoformat(), "quantidade": item.quantidade}
              for item in ind.volume_por_dia]
    return Visao(
        "volume_por_dia", "Volume por dia", "Linha", "protocolos distintos abertos no dia",
        f"Total do recorte: {ind.protocolos_distintos} protocolo(s) distinto(s), em "
        f"{ind.recebimentos_incluindo_reenvio} recebimento(s); {ind.reenvios_idempotentes} reenvio(s) "
        "idempotente(s) não somam protocolo.",
        {"dia": "Dia", "quantidade": "Protocolos"}, linhas, _estado_contagem(linhas),
    )


def visao_servico_situacao(ind: IndicadoresV1) -> Visao:
    linhas = [{"servico": item.categoria.value, "situacao": ROTULO_SITUACAO_GESTOR[item.situacao],
               "codigo_situacao": item.situacao.value, "quantidade": item.quantidade}
              for item in ind.servico_por_situacao]
    return Visao(
        "servico_por_situacao", "Serviço por situação", "Barras empilhadas", "protocolos na situação no corte",
        f"Base: {ind.protocolos_distintos} protocolo(s) distinto(s) do recorte, na situação do corte.",
        {"servico": "Serviço", "situacao": "Situação", "quantidade": "Protocolos"},
        linhas, _estado_contagem(linhas),
    )


def visao_pendencias(ind: IndicadoresV1) -> Visao:
    linhas = [{"motivo": ROTULO_MOTIVO.get(item.motivo, item.motivo), "quantidade": item.quantidade}
              for item in ind.pendencias_por_motivo]
    estado = _estado_contagem(linhas)
    if estado == "sem_dados" and ind.protocolos_distintos:
        # Ha protocolos no recorte, mas nenhum motivo com pendencia aberta: e zero, nao ausencia.
        estado = "zero"
    taxa = ind.taxa_pendencia_documental_sed10
    return Visao(
        "pendencias_por_motivo", "Motivos de pendência", "Barras horizontais", "pendências abertas no corte",
        f"Taxa de pendência documental SED10: {formatar_taxa(taxa)} — numerador: pendências documentais "
        f"abertas; denominador: protocolos SED10 do recorte.",
        {"motivo": "Motivo", "quantidade": "Pendências abertas"}, linhas, estado,
    )


def visao_decisoes(ind: IndicadoresV1) -> Visao:
    linhas = [{"decisao": ROTULO_DECISAO[item.decisao], "quantidade": item.quantidade}
              for item in ind.decisoes_individuais]
    return Visao(
        "decisoes_individuais", "Decisões individuais", "Barras por decisão",
        "protocolos pela última decisão individual",
        f"Taxa de aprovação individual: {formatar_taxa(ind.taxa_aprovacao_individual)} — numerador: "
        "aprovadas; denominador: últimas decisões aprovadas ou reprovadas. Sem decisão fica fora do denominador.",
        {"decisao": "Última decisão", "quantidade": "Protocolos"}, linhas, _estado_contagem(linhas),
    )


def visao_tempos(ind: IndicadoresV1) -> Visao:
    linhas = [{
        "servico": item.categoria.value,
        "total_min": item.total.valor, "total": formatar_minutos(item.total.valor),
        "ativo_min": item.ativo.valor, "ativo": formatar_minutos(item.ativo.valor),
        "validos": item.total.quantidade_validos, "excluidos": item.total.quantidade_excluidos,
    } for item in ind.tempos_por_servico]
    if not linhas:
        estado: Estado = "sem_dados"
    elif all(linha["total_min"] is None and linha["ativo_min"] is None for linha in linhas):
        estado = "nao_calculavel"
    else:
        estado = "dados"
    return Visao(
        "tempos_por_servico", "Tempos por serviço", "Colunas de medianas", "minutos (mediana)",
        f"Geral: até a entrega {formatar_mediana(ind.tempo_total)}; tempo ativo {formatar_mediana(ind.tempo_ativo)}. "
        "Base: protocolos entregues; os sem entrega são excluídos da mediana.",
        {"servico": "Serviço", "total": "Mediana até a entrega", "ativo": "Mediana do tempo ativo",
         "validos": "Protocolos válidos", "excluidos": "Excluídos (sem entrega)"},
        linhas, estado,
    )


def visoes(ind: IndicadoresV1) -> list[Visao]:
    return [visao_volume(ind), visao_servico_situacao(ind), visao_pendencias(ind),
            visao_decisoes(ind), visao_tempos(ind)]


def resumo(ind: IndicadoresV1) -> list[tuple[str, str, str]]:
    """Cartoes do topo: (rotulo, valor, explicacao do denominador)."""
    return [
        ("Protocolos distintos", str(ind.protocolos_distintos),
         f"{ind.recebimentos_incluindo_reenvio} recebimentos, {ind.reenvios_idempotentes} reenvio(s) idempotente(s)"),
        ("Protocolos entregues", str(ind.protocolos_entregues), "situação respondida no corte"),
        ("Pendência documental SED10", valor_taxa(ind.taxa_pendencia_documental_sed10),
         f"{ind.taxa_pendencia_documental_sed10.numerador} de {ind.taxa_pendencia_documental_sed10.denominador} "
         "protocolos SED10"),
        ("Aprovação individual", valor_taxa(ind.taxa_aprovacao_individual),
         f"{ind.taxa_aprovacao_individual.numerador} de {ind.taxa_aprovacao_individual.denominador} decisões binárias"),
    ]


# --- Solicitacao de minuta gerencial (previa local) ----------------------------------------

@dataclass(frozen=True)
class SolicitacaoMinuta:
    """Copia congelada do que estava na tela; nao muda quando os filtros mudam depois."""

    numero: int
    solicitada_em: datetime
    solicitante_id: str
    filtros: dict
    descricao_recorte: str
    corte: datetime
    versao_dados: str
    indicadores: dict
    simulacao: bool = True

    @property
    def origem(self) -> str:
        return "fictícia (QA-IND-01, simulação local)" if self.simulacao else "API09 (GET /api/v1/indicadores)"

    @property
    def rotulo(self) -> str:
        return "SIMULAÇÃO LOCAL" if self.simulacao else "DADOS DA API09"

    @property
    def situacao_envio(self) -> str:
        if self.simulacao:
            return ("Simulação local · não enviada. "
                    "Para conferir a prévia, abra Revisão do relatório (#28).")
        return "Prévia guardada nesta sessão. Confira os dados antes de enviar."

    @property
    def chave_envio(self) -> str:
        congelado = [self.solicitante_id, self.indicadores["recorte"], self.versao_dados]
        return sha256(json.dumps(congelado, sort_keys=True).encode()).hexdigest()


CHAVE_SOLICITACOES = "ui06_solicitacoes"
CHAVE_ENVIOS = "ui06_solicitacoes_enviadas"


def solicitar_minuta(estado: MutableMapping, usuario_id: str, filtros: Filtros, ind: IndicadoresV1,
                     agora=lambda: datetime.now(FUSO_CUIABA), simulacao: bool = True) -> SolicitacaoMinuta:
    """Registra a previa na sessao com copias profundas dos filtros e dos indicadores exibidos."""
    conferir_recorte(ind, filtros)
    anteriores = list(estado.get(CHAVE_SOLICITACOES, []))
    item = SolicitacaoMinuta(
        numero=len(anteriores) + 1, solicitada_em=agora(), solicitante_id=usuario_id,
        filtros=deepcopy(filtros.como_dict()), descricao_recorte=filtros.descrever(),
        corte=ind.recorte.corte, versao_dados=ind.versao_dados,
        indicadores=ind.model_dump(mode="json"), simulacao=simulacao,
    )
    if not simulacao:
        anterior = next((i for i in anteriores if not i.simulacao and i.chave_envio == item.chave_envio), None)
        if anterior is not None:
            return anterior
    estado[CHAVE_SOLICITACOES] = anteriores + [item]
    return item
