"""Revisão gerencial na API07 e demonstração local com prévias fictícias."""

from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
import json
from threading import Lock
from typing import MutableMapping
from urllib.parse import quote

from pydantic import ValidationError

from app.contracts.v1 import IndicadoresV1, RelatorioGerencialV1, RevisaoGerencialV1
from app.contracts.v1.consulta_gerencial import (
    HistoricoRelatorioGerencial, LeituraVersaoGerencial, ListaRelatoriosGerenciais, ResumoRelatorioGerencial,
)
from app.contracts.v1.enums import DecisaoRevisao, Perfil
from ui import dashboard as painel
from ui.acompanhamento import FICTICIO, FUSO_CUIABA
from ui.conexao import ClienteAPI
from ui.config import UISettings
from ui.sessao import CHAVE_SESSAO_API, SessaoAPI, Usuario

CHAVE_FILA = "ui07_fila_gerencial"
ROTA_GERENCIAL = "/api/v1/revisoes/gerencial"
EXEMPLO_RELATORIO = painel.ARQUIVO_GERAL.with_name("relatorio_gerencial.json")
ESTADO_DECISAO = {
    DecisaoRevisao.APROVADA: "aprovada",
    DecisaoRevisao.REPROVADA: "reprovada",
    DecisaoRevisao.SOLICITAR_CORRECAO: "em_correcao",
}
ROTULO_ESTADO = {
    "aguardando_revisao": "Aguardando revisão",
    "aprovada": "Aprovada",
    "reprovada": "Reprovada",
    "em_correcao": "Em correção",
    "publicada": "Publicada",
}
# Serializa as operações locais sobre cada histórico. Os dados ficam na sessão.
_ATUALIZACAO = Lock()


class RevisaoGerencialErro(ValueError):
    """Ação recusada sem alteração no relatório."""


class SessaoGerencialInvalida(RevisaoGerencialErro):
    """A fila exige uma sessão gerencial válida."""


@dataclass(frozen=True)
class EdicaoGerencial:
    editor_id: str
    justificativa: str | None


@dataclass(frozen=True)
class VersaoGerencial:
    relatorio: RelatorioGerencialV1
    fonte_indicadores: str
    referencia_inicial: str
    edicao: EdicaoGerencial | None = None
    publicada_em: datetime | None = None
    publicada_por: str | None = None
    sha256: str | None = None

    def copiar(self) -> "VersaoGerencial":
        return replace(self, relatorio=self.relatorio.model_copy(deep=True))


def _filtros_conferidos(ind: IndicadoresV1) -> painel.Filtros:
    filtros = painel.filtros_do_recorte(ind)
    try:
        painel.conferir_recorte(ind, filtros)
    except painel.FalhaCarga as erro:
        raise RevisaoGerencialErro(
            "Os horários da prévia não correspondem ao período solicitado. "
            "Crie uma nova solicitação de minuta no Dashboard."
        ) from erro
    return filtros


def texto_simulado(ind: IndicadoresV1) -> str:
    recorte = painel.filtros_do_recorte(ind)
    return (
        f"{FICTICIO} No recorte {recorte.descrever()}, foram registrados "
        f"{ind.protocolos_distintos} protocolos distintos e {ind.protocolos_entregues} entregues. "
        f"Pendência documental SED10: {painel.formatar_taxa(ind.taxa_pendencia_documental_sed10)}. "
        f"Aprovação individual: {painel.formatar_taxa(ind.taxa_aprovacao_individual)}. "
        f"Mediana até a entrega: {painel.formatar_mediana(ind.tempo_total)}. "
        f"Mediana do tempo ativo: {painel.formatar_mediana(ind.tempo_ativo)}. "
        "O recorte descreve a amostra fictícia."
    )


class FilaGerencial:
    """Histórico local por prévia da UI06, com decisão e publicação por versão."""

    def __init__(self, gestor_id: str, agora=lambda: datetime.now(FUSO_CUIABA)):
        self.gestor_id = gestor_id
        self._agora = agora
        self._series: dict[int, tuple[VersaoGerencial, ...]] = {}

    def versoes(self, numero: int) -> tuple[VersaoGerencial, ...]:
        historico = self._series.get(numero, ())
        if historico:
            _filtros_conferidos(historico[-1].relatorio.indicadores)
        return tuple(item.copiar() for item in historico)

    def abrir(self, previa: painel.SolicitacaoMinuta) -> VersaoGerencial:
        if previa.solicitante_id != self.gestor_id or not previa.simulacao:
            raise PermissionError("Esta prévia não pertence à sua sessão de teste.")
        with _ATUALIZACAO:
            if previa.numero in self._series:
                atual = self._series[previa.numero][-1]
                _filtros_conferidos(atual.relatorio.indicadores)
                return atual.copiar()
            try:
                ind = IndicadoresV1.model_validate(previa.indicadores)
                exemplo = RelatorioGerencialV1.model_validate_json(EXEMPLO_RELATORIO.read_text(encoding="utf-8"))
            except (OSError, ValidationError) as erro:
                raise RevisaoGerencialErro("A prévia ou o exemplo da minuta não pôde ser conferido.") from erro
            if (_filtros_conferidos(ind).como_dict(), ind.recorte.corte, ind.versao_dados) != (
                previa.filtros, previa.corte, previa.versao_dados
            ):
                raise RevisaoGerencialErro("Os indicadores não correspondem aos filtros, ao corte ou à versão da prévia.")
            if ind == exemplo.indicadores:
                texto = exemplo.texto
                fonte = "QA-IND-01 · app/examples/v1/indicadores.json"
                referencia = "QA-REL-01 · app/examples/v1/relatorio_gerencial.json"
            else:
                texto = texto_simulado(ind)
                fonte = "Recorte simulado QA01 · ui/dados/ui06_recortes.json"
                referencia = "Minuta de teste redigida a partir dos indicadores da prévia"
            relatorio = RelatorioGerencialV1(
                id=f"QA-REL-{previa.numero:02d}", versao=1, situacao="aguardando_revisao",
                criado_em=self._agora(), indicadores=ind, texto=texto, revisao=None,
            )
            item = VersaoGerencial(relatorio, fonte, referencia)
            self._series[previa.numero] = (item,)
            return item.copiar()

    def _vigente(self, numero: int, versao: int) -> VersaoGerencial:
        historico = self._series.get(numero)
        if not historico:
            raise RevisaoGerencialErro("A minuta desta prévia ainda não foi carregada.")
        atual = historico[-1]
        if type(versao) is not int or versao != atual.relatorio.versao:
            raise RevisaoGerencialErro(
                f"A versão {versao} está desatualizada. Abra a versão {atual.relatorio.versao} para continuar."
            )
        _filtros_conferidos(atual.relatorio.indicadores)
        return atual

    def editar(self, numero: int, versao: int, texto: str, justificativa: str) -> VersaoGerencial:
        with _ATUALIZACAO:
            atual = self._vigente(numero, versao)
            texto = texto.strip()
            if not texto:
                raise RevisaoGerencialErro("Escreva o texto da nova versão.")
            if texto == atual.relatorio.texto:
                raise RevisaoGerencialErro("Altere o texto antes de salvar uma nova versão.")
            if not justificativa.strip():
                raise RevisaoGerencialErro("Informe o motivo da edição.")
            nova = RelatorioGerencialV1.model_validate({
                **atual.relatorio.model_dump(),
                "versao": versao + 1, "situacao": "aguardando_revisao", "criado_em": self._agora(),
                "texto": texto, "revisao": None,
            })
            item = replace(
                atual, relatorio=nova, edicao=EdicaoGerencial(self.gestor_id, justificativa.strip()),
                publicada_em=None, publicada_por=None,
            )
            self._series[numero] += (item,)
            return item.copiar()

    def decidir(
        self, numero: int, versao: int, decisao: DecisaoRevisao, justificativa: str,
    ) -> VersaoGerencial:
        with _ATUALIZACAO:
            atual = self._vigente(numero, versao)
            relatorio = atual.relatorio
            if relatorio.revisao is not None:
                raise RevisaoGerencialErro("A decisão desta versão já foi registrada. Salve uma nova versão para revisar.")
            if decisao not in ESTADO_DECISAO:
                raise RevisaoGerencialErro("Selecione Aprovar, Reprovar ou Pedir correção.")
            if not justificativa.strip():
                raise RevisaoGerencialErro("Informe a justificativa da decisão.")
            revisao = RevisaoGerencialV1(
                artefato_id=relatorio.id, versao=versao, decisao=decisao, revisor_id=self.gestor_id,
                instante=self._agora(), justificativa=justificativa,
            )
            decidido = RelatorioGerencialV1.model_validate({
                **relatorio.model_dump(), "revisao": revisao, "situacao": ESTADO_DECISAO[decisao],
            })
            item = replace(atual, relatorio=decidido)
            self._series[numero] = (*self._series[numero][:-1], item)
            return item.copiar()

    def publicar(self, numero: int, versao: int) -> VersaoGerencial:
        with _ATUALIZACAO:
            atual = self._vigente(numero, versao)
            relatorio = atual.relatorio
            if relatorio.situacao == "publicada":
                return atual.copiar()
            if relatorio.situacao != "aprovada":
                raise RevisaoGerencialErro("A publicação exige aprovação da versão atual.")
            instante = self._agora()
            if instante < relatorio.revisao.instante:
                raise RevisaoGerencialErro("O instante da publicação deve ser posterior ao da aprovação.")
            publicado = RelatorioGerencialV1.model_validate({**relatorio.model_dump(), "situacao": "publicada"})
            item = replace(atual, relatorio=publicado, publicada_em=instante, publicada_por=self.gestor_id)
            self._series[numero] = (*self._series[numero][:-1], item)
            return item.copiar()


class FilaGerencialAPI:
    def __init__(self, cliente: ClienteAPI, sessao: SessaoAPI):
        self._cliente = cliente
        self._token = sessao.token

    def listar(self) -> list[ResumoRelatorioGerencial]:
        resposta = self._cliente.obter_json(ROTA_GERENCIAL, token=self._token)
        return ListaRelatoriosGerenciais.model_validate(resposta).relatorios

    def versoes(self, identificador: str) -> tuple[VersaoGerencial, ...]:
        resposta = self._cliente.obter_json(
            f"{ROTA_GERENCIAL}/{quote(identificador, safe='')}", token=self._token,
        )
        registros = HistoricoRelatorioGerencial.model_validate(resposta).versoes
        if any(registro.artefato.id != identificador for registro in registros):
            raise RevisaoGerencialErro("O histórico retornado pertence a outro relatório.")
        return tuple(
            VersaoGerencial(
                registro.artefato, "API09 · instantâneo registrado na minuta", "Workflow gerencial",
                edicao=EdicaoGerencial(registro.editor_id, registro.justificativa_edicao) if registro.editor_id else None,
                publicada_em=registro.publicada_em, publicada_por=registro.publicada_por, sha256=registro.sha256,
            )
            for registro in registros
        )

    def _comando(self, acao: str, item: VersaoGerencial, **campos) -> dict:
        rel = item.relatorio
        rota = f"{ROTA_GERENCIAL}/{quote(rel.id, safe='')}/{rel.versao}/{acao}"
        dados = dict(campos, esperado_sha256=item.sha256)
        # O mesmo comando pode ser reenviado após uma interrupção da conexão.
        chave = sha256(json.dumps([rota, dados], sort_keys=True).encode("utf-8")).hexdigest()
        resposta = self._cliente.enviar_json(
            rota, dict(dados, chave_idempotencia=chave), token=self._token, status_esperado=200,
        )
        confirmacao = resposta.get("dados")
        if not isinstance(confirmacao, dict):
            raise RevisaoGerencialErro("A API não confirmou o comando. Consulte a versão antes de repetir.")
        return confirmacao

    def editar(self, item: VersaoGerencial, texto: str, justificativa: str) -> int:
        if not texto.strip() or not justificativa.strip():
            raise RevisaoGerencialErro("Informe o texto e o motivo da edição.")
        resposta = self._comando("edicao", item, texto=texto.strip(), justificativa=justificativa.strip())
        versao = LeituraVersaoGerencial.model_validate(resposta).artefato
        if (versao.id, versao.versao) != (item.relatorio.id, item.relatorio.versao + 1):
            raise RevisaoGerencialErro("A API devolveu outra versão. Confira o histórico.")
        return versao.versao

    def decidir(self, item: VersaoGerencial, decisao: DecisaoRevisao | None, justificativa: str) -> int:
        if decisao not in ESTADO_DECISAO or not justificativa.strip():
            raise RevisaoGerencialErro("Selecione uma decisão e informe a justificativa.")
        resposta = self._comando("decisao", item, decisao=decisao, justificativa=justificativa.strip())
        revisao = RevisaoGerencialV1.model_validate(resposta)
        if (revisao.artefato_id, revisao.versao, revisao.decisao) != (item.relatorio.id, item.relatorio.versao, decisao):
            raise RevisaoGerencialErro("A API devolveu outra decisão. Confira o histórico.")
        return revisao.versao

    def publicar(self, item: VersaoGerencial) -> int:
        resposta = self._comando("liberacao", item)
        publicada = RelatorioGerencialV1.model_validate(resposta.get("relatorio"))
        if (publicada.id, publicada.versao, publicada.situacao) != (item.relatorio.id, item.relatorio.versao, "publicada"):
            raise RevisaoGerencialErro("A API devolveu outra publicação. Confira o histórico.")
        return publicada.versao


def fila_da_sessao(
    config: UISettings | None, usuario: Usuario | None, estado: MutableMapping,
) -> FilaGerencial | FilaGerencialAPI:
    if usuario is None or usuario.perfil != Perfil.GESTOR:
        raise PermissionError("A revisão gerencial está disponível para o perfil gestor.")
    sessao = estado.get(CHAVE_SESSAO_API)
    if (usuario.origem == "api" and config is not None and isinstance(sessao, SessaoAPI)
            and sessao.usuario_id == usuario.id and sessao.base_url == config.api_url):
        return FilaGerencialAPI(ClienteAPI(config.api_url, config.api_timeout), sessao)
    if usuario.origem != "demo" or config is None or not config.perfis_demo or config.app_env != "local":
        raise SessaoGerencialInvalida("Entre com uma sessão válida de gestor para abrir a fila gerencial.")
    fila = estado.get(CHAVE_FILA)
    if not isinstance(fila, FilaGerencial) or fila.gestor_id != usuario.id:
        fila = estado[CHAVE_FILA] = FilaGerencial(usuario.id)
    return fila
