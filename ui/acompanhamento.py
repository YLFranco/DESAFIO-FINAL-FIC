"""UI03 (#20): consulta e complemento autenticados, com demonstração local da QA01."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import MutableMapping, Protocol
from urllib.parse import quote

from pydantic import TypeAdapter

from app.contracts.v1 import AnexoV1, SolicitacaoV1
from app.contracts.v1.acompanhamento import ProtocoloCidadao, PendenciaCidadao
from app.contracts.v1.enums import FormatoEntrada, Situacao
from ui.conexao import ClienteAPI, FalhaConexao
from ui.sessao import CHAVE_SESSAO_API, SessaoAPI
from ui.solicitacao import AnexoEnvio

# Cuiaba nao adota horario de verao; o offset fixo evita depender de tzdata no Windows.
FUSO_CUIABA = timezone(timedelta(hours=-4))

ROTULO_SITUACAO = {
    Situacao.RECEBIDA: "Recebida",
    Situacao.EM_PROCESSAMENTO: "Em processamento",
    Situacao.AGUARDANDO_COMPLEMENTACAO: "Aguardando complemento",
    Situacao.AGUARDANDO_REVISAO: "Em revisão",
    Situacao.APROVADA: "Em revisão",
    Situacao.REPROVADA: "Em revisão",
    Situacao.EM_CORRECAO: "Em revisão",
    Situacao.RESPONDIDA: "Respondida",
    Situacao.ERRO_PROCESSAMENTO: "Erro no processamento",
}
# Aprovada, reprovada e em correcao sao etapas internas da revisao individual:
# para o cidadao, a resposta so existe quando a API a libera (situacao respondida).

ROTULO_PENDENCIA = {
    "aberta": "Aberta",
    "complemento_enviado": "Complemento enviado · aguardando conferência",
    "resolvida": "Resolvida",
}
# Depois do complemento, a tela deixa de pedir o documento e orienta a aguardar.
ORIENTACAO_PENDENCIA = {
    "complemento_enviado": "Recebemos o documento enviado. Aguarde a conferência; não é preciso enviar de novo. "
                           "Se algo ainda faltar, uma nova pendência aparecerá aqui.",
    "resolvida": "O documento foi conferido e esta pendência foi encerrada.",
}


def do_cidadao(itens: list[ProtocoloCidadao], usuario_id: str) -> list[ProtocoloCidadao]:
    """Defesa da interface: descarta protocolos de outra pessoa, mesmo que cheguem na resposta."""
    return [item for item in itens if usuario_id in {item.solicitacao.solicitante_id, item.solicitacao.titular_id}]


def _identidade(anexo: AnexoV1 | AnexoEnvio) -> tuple:
    return (anexo.nome_original, FormatoEntrada(anexo.formato), anexo.tipo_mime, anexo.tamanho_bytes, anexo.sha256)


def _conferir_preservacao(antes: ProtocoloCidadao, depois: ProtocoloCidadao) -> None:
    if depois.protocolo != antes.protocolo:
        raise ValueError("O complemento voltou associado a outro protocolo.")
    if depois.solicitacao.solicitante_id != antes.solicitacao.solicitante_id:
        raise ValueError("O complemento voltou associado a outra pessoa.")
    if depois.solicitacao.titular_id != antes.solicitacao.titular_id:
        raise ValueError("O complemento voltou associado a outro estudante.")
    if depois.solicitacao.vinculo != antes.solicitacao.vinculo:
        raise ValueError("O complemento voltou com outro vínculo com o estudante.")
    anteriores = {anexo.id: anexo for anexo in depois.anexos}
    if any(anteriores.get(anexo.id) != anexo for anexo in antes.anexos):
        raise ValueError("Os anexos anteriores não foram preservados.")
    if depois.historico[:len(antes.historico)] != antes.historico:
        raise ValueError("O histórico anterior não foi preservado.")


def confirmar_complemento(
    antes: ProtocoloCidadao, resposta: object, enviados: list[AnexoEnvio],
) -> ProtocoloCidadao:
    """Aceita o retorno somente se mantem o protocolo e inclui os arquivos novos."""
    depois = resposta if isinstance(resposta, ProtocoloCidadao) else ProtocoloCidadao.model_validate(resposta)
    _conferir_preservacao(antes, depois)
    # Cada arquivo enviado precisa de um anexo novo proprio: um ID ja existente no protocolo nao
    # confirma nada, e um mesmo ID novo repetido na resposta conta uma unica vez.
    ids_anteriores = {anexo.id for anexo in antes.anexos}
    novos: dict[str, tuple] = {}
    for anexo in depois.anexos:
        if anexo.id in ids_anteriores:
            continue
        chave = _identidade(anexo)
        if novos.setdefault(anexo.id, chave) != chave:
            raise ValueError("A resposta traz dados divergentes para o mesmo anexo.")
    if Counter(_identidade(item) for item in enviados) - Counter(novos.values()):
        raise ValueError("A resposta não confirma todos os arquivos enviados.")
    return depois


class ConsultaIndisponivel(Exception):
    """Não há sessão autorizada para a consulta operacional."""


class AcessoNegado(Exception):
    """Protocolo inexistente ou de outra pessoa; a mensagem nao distingue os dois casos."""


class ConsultaProtocolos(Protocol):
    def listar(self, usuario_id: str) -> list[ProtocoloCidadao]:
        """Protocolos que a API autoriza para o usuario da sessao."""

    def complementar(
        self, protocolo: str, usuario_id: str, anexos: list[AnexoEnvio], chave_idempotencia: str,
    ) -> ProtocoloCidadao:
        """Anexa arquivos ao mesmo protocolo e devolve o estado confirmado."""


class ConsultaPendente:
    def listar(self, usuario_id: str) -> list[ProtocoloCidadao]:
        raise ConsultaIndisponivel("Entre com uma sessão de cidadão para consultar seus protocolos.")

    def complementar(self, protocolo, usuario_id, anexos, chave_idempotencia) -> ProtocoloCidadao:
        raise ConsultaIndisponivel("Entre com uma sessão de cidadão para enviar o complemento.")


def pendencia_de_complemento(item: ProtocoloCidadao) -> PendenciaCidadao | None:
    if item.solicitacao.situacao != Situacao.AGUARDANDO_COMPLEMENTACAO:
        return None
    return next((p for p in reversed(item.pendencias) if p.situacao != "resolvida"), None)


class ConsultaAPI:
    def __init__(self, cliente: ClienteAPI, sessao: SessaoAPI):
        self.cliente, self.sessao = cliente, sessao

    def _autorizar_usuario(self, usuario_id: str) -> None:
        if usuario_id != self.sessao.usuario_id:
            raise AcessoNegado("A sessão pertence a outra pessoa.")

    def listar(self, usuario_id: str) -> list[ProtocoloCidadao]:
        self._autorizar_usuario(usuario_id)
        resposta = self.cliente.obter_lista_json("/api/v1/solicitacoes?como_cidadao=true", token=self.sessao.token)
        pedidos = TypeAdapter(list[SolicitacaoV1]).validate_python(resposta)
        return [ProtocoloCidadao(solicitacao=pedido, anexos=[], historico=[], pendencias=[]) for pedido in pedidos]

    def detalhar(self, protocolo: str, usuario_id: str) -> ProtocoloCidadao:
        self._autorizar_usuario(usuario_id)
        rota = f"/api/v1/solicitacoes/{quote(protocolo, safe='')}/andamento"
        try:
            dados = self.cliente.obter_json(rota, token=self.sessao.token)
        except FalhaConexao as erro:
            if erro.status_http == 404:
                raise AcessoNegado("Este protocolo não está disponível para o seu usuário.") from None
            raise
        item = ProtocoloCidadao.model_validate(dados)
        if item.protocolo != protocolo or not do_cidadao([item], usuario_id):
            raise AcessoNegado("Este protocolo não está disponível para o seu usuário.")
        return item

    def complementar(
        self, protocolo: str, usuario_id: str, anexos: list[AnexoEnvio], chave_idempotencia: str,
    ) -> ProtocoloCidadao:
        antes = self.detalhar(protocolo, usuario_id)
        pendencia = pendencia_de_complemento(antes)
        if pendencia is None or not anexos:
            raise ValueError("O protocolo precisa de uma pendência de complemento e de arquivos selecionados.")
        ocorrencias = Counter()
        confirmados = {}
        for anexo in anexos:
            identidade = _identidade(anexo)
            ocorrencias[identidade] += 1
            escopo = f"complemento:{pendencia.id}:{ocorrencias[identidade]}"
            recebido = self.cliente.enviar_anexo(protocolo, anexo, token=self.sessao.token, escopo_reenvio=escopo)
            confirmados[recebido.id] = recebido
        depois = self.detalhar(protocolo, usuario_id)
        _conferir_preservacao(antes, depois)
        registrados = {anexo.id: anexo for anexo in depois.anexos}
        if len(confirmados) != len(anexos) or any(registrados.get(id_anexo) != item for id_anexo, item in confirmados.items()):
            raise ValueError("A API não confirmou todos os arquivos deste complemento.")
        return depois


# --- Simulacao local com os casos ficticios da QA01 -----------------------------------------
# Recorte de 11/12/2026 antes das 09h00 (America/Cuiaba): QA-PROT-A aguarda o complemento
# (QA-EVT-05 ainda nao ocorreu) e QA-PROT-B aguarda documentos. QA-PROT-C e QA-PROT-D foram
# abertos depois desse instante (QA-ENV-04 e QA-ENV-05) e por isso nao aparecem.
# Os protocolos LAB-EDU-* seguem o padrao do contrato; a referencia QA-PROT-* fica ao lado.
CORTE_SIMULACAO = "2026-12-11T08:59:00-04:00"
REFERENCIA_QA = {"LAB-EDU-0001": "QA-PROT-A", "LAB-EDU-0002": "QA-PROT-B"}
FICTICIO = "DADO FICTÍCIO — SEM VALIDADE."


def casos_qa01() -> list[ProtocoloCidadao]:
    """Cria uma copia nova dos casos (cada sessao simulada tem o seu estado)."""
    caso_a = {
        "solicitacao": {
            "titular_id": "EST-TESTE-001", "solicitante_id": "QA-ATOR-A", "vinculo": "responsavel_legal",
            "mensagem": f"{FICTICIO} Solicito conferência dos documentos para matrícula no ciclo 2027.",
            "categoria": "SED10", "ano_letivo": 2027, "chave_idempotencia": "QA-REC-A",
            "protocolo": "LAB-EDU-0001", "situacao": "aguardando_complementacao", "versao": 1,
            "criada_em": "2026-12-11T08:00:00-04:00", "atualizada_em": "2026-12-11T08:15:00-04:00",
        },
        "anexos": [{
            "id": "QA-ENT-09", "protocolo": "LAB-EDU-0001", "formato": "pdf_digitalizado",
            "nome_original": "QA-ENT-09_pdf_digitalizado_ilegivel.pdf", "tipo_mime": "application/pdf",
            "tamanho_bytes": 70964,
            "sha256": "6cfd70f5fd75a68a84f03aba5d1dbca5f657120ab7df67774afe32c5483f19cd",
            "recebido_em": "2026-12-11T08:00:00-04:00",
        }],
        "historico": [
            {"instante": "2026-12-11T08:00:00-04:00", "referencia": "QA-ENV-01",
             "descricao": "Solicitação recebida com 1 anexo."},
            {"instante": "2026-12-11T08:05:00-04:00", "referencia": "QA-EVT-01",
             "descricao": "Conferência preliminar iniciada."},
            {"instante": "2026-12-11T08:08:00-04:00", "referencia": "QA-ENV-02",
             "descricao": "Reenvio reconhecido: o mesmo protocolo foi mantido, sem duplicar o pedido."},
            {"instante": "2026-12-11T08:15:00-04:00", "referencia": "QA-EVT-02",
             "descricao": "Conferência preliminar concluída."},
            {"instante": "2026-12-11T08:15:00-04:00", "referencia": "QA-EVT-03",
             "descricao": "Pendência documental aberta."},
        ],
        "pendencias": [{
            "id": "QA-PEND-A", "anexo_id": "QA-ENT-09", "situacao": "aberta",
            "descricao": "O endereço no PDF digitalizado QA-ENT-09 está ilegível (página 1). "
                         "Envie uma cópia legível do documento neste mesmo protocolo.",
        }],
    }
    caso_b = {
        "solicitacao": {
            "titular_id": "EST-TESTE-002", "solicitante_id": "QA-ATOR-B", "vinculo": "responsavel_legal",
            "mensagem": f"{FICTICIO} Solicito conferência dos documentos para matrícula no ciclo 2027.",
            "categoria": "SED10", "ano_letivo": 2027, "chave_idempotencia": "QA-REC-B",
            "protocolo": "LAB-EDU-0002", "situacao": "aguardando_complementacao", "versao": 1,
            "criada_em": "2026-12-11T08:30:00-04:00", "atualizada_em": "2026-12-11T08:45:00-04:00",
        },
        "anexos": [],
        "historico": [
            {"instante": "2026-12-11T08:30:00-04:00", "referencia": "QA-ENV-03",
             "descricao": "Solicitação recebida sem anexos."},
            {"instante": "2026-12-11T08:45:00-04:00", "referencia": "QA-EVT-04",
             "descricao": "Pendência documental aberta."},
        ],
        "pendencias": [{
            "id": "QA-PEND-B", "situacao": "aberta",
            "descricao": "Faltam os documentos para a conferência da matrícula de 2027. "
                         "Envie-os neste mesmo protocolo.",
        }],
    }
    return [ProtocoloCidadao.model_validate(caso) for caso in (caso_a, caso_b)]


class SimulacaoLocal:
    """Imita as respostas esperadas da API em memoria. Nao persiste nem autoriza nada de fato."""

    def __init__(self, agora=lambda: datetime.now(FUSO_CUIABA)):
        self._casos = {item.protocolo: item for item in casos_qa01()}
        self._chaves: dict[tuple[str, str], ProtocoloCidadao] = {}
        self._agora = agora

    def listar(self, usuario_id: str) -> list[ProtocoloCidadao]:
        return [item.model_copy(deep=True) for item in do_cidadao(list(self._casos.values()), usuario_id)]

    def complementar(
        self, protocolo: str, usuario_id: str, anexos: list[AnexoEnvio], chave_idempotencia: str,
    ) -> ProtocoloCidadao:
        atual = self._casos.get(protocolo)
        if atual is None or atual.solicitacao.solicitante_id != usuario_id:
            raise AcessoNegado("Protocolo não encontrado para este usuário.")
        repetido = self._chaves.get((protocolo, chave_idempotencia))
        if repetido is not None:  # D12: repeticao devolve o mesmo resultado, sem duplicar anexos
            return repetido.model_copy(deep=True)
        if not atual.aceita_complemento:
            raise ValueError("Este protocolo não aguarda complemento.")
        if not anexos:
            raise ValueError("Selecione ao menos um arquivo.")
        instante = max(self._agora(), atual.historico[-1].instante)
        novos = [
            AnexoV1(
                id=f"SIM-{protocolo}-{len(atual.anexos) + indice:02d}", protocolo=protocolo, formato=item.formato,
                nome_original=item.nome_original, tipo_mime=item.tipo_mime, tamanho_bytes=item.tamanho_bytes,
                sha256=item.sha256, recebido_em=instante,
            )
            for indice, item in enumerate(anexos, start=1)
        ]
        nomes = ", ".join(item.nome_original for item in anexos)
        dados = atual.model_dump()
        dados["anexos"] += [item.model_dump() for item in novos]
        dados["historico"].append({"instante": instante, "descricao": f"Complemento recebido (simulação): {nomes}."})
        dados["solicitacao"]["atualizada_em"] = instante
        for pendencia in dados["pendencias"]:
            if pendencia["situacao"] == "aberta":
                pendencia["situacao"] = "complemento_enviado"
        # A situacao do protocolo so muda quando a API confirmar o processamento do complemento.
        depois = ProtocoloCidadao.model_validate(dados)
        self._casos[protocolo] = depois
        self._chaves[(protocolo, chave_idempotencia)] = depois
        return depois.model_copy(deep=True)


CHAVE_SIMULACAO = "ui03_simulacao"


def criar_consulta(config, usuario, estado: MutableMapping) -> ConsultaProtocolos:
    """Seleciona a consulta da sessão autenticada ou da demonstração local."""
    if usuario.origem == "demo" and config.perfis_demo and config.app_env == "local":
        simulacao = estado.get(CHAVE_SIMULACAO)
        if not isinstance(simulacao, SimulacaoLocal):
            simulacao = estado[CHAVE_SIMULACAO] = SimulacaoLocal()
        return simulacao
    sessao = estado.get(CHAVE_SESSAO_API)
    if (usuario.origem == "api" and usuario.area == "cidadao" and isinstance(sessao, SessaoAPI)
            and sessao.usuario_id == usuario.id and sessao.base_url == config.api_url):
        return ConsultaAPI(ClienteAPI(config.api_url, config.api_timeout), sessao)
    return ConsultaPendente()
