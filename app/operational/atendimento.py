"""Coordena o processamento de uma versão já registrada e prepara revisão humana."""

from typing import Annotated, Self
from uuid import uuid4

from pydantic import Field, StringConstraints, model_validator
from sqlalchemy import select

from app.agente import Contexto, executar
from app.contracts.v1.base import Identificador, ModeloEstrito, Protocolo, Versao
from app.contracts.v1.enums import Situacao
from app.contracts.v1.models import ExtracaoV1, MinutaIndividualV1, VerificacaoDocumentoV1
from app.persistence.models import Anexo, Extracao, Idempotencia, VersaoIndividual
from app.persistence.repository import ConflitoPersistencia, RepositorioOperacional, agora
from .auth import AcessoRecusado, autenticar
from .permissions import autorizar_solicitacao
from .review import ServicoProcessamento, TRANSICOES_OPERACIONAIS


OPERACAO = "ia07_atendimento"


class AtendimentoRegistrado(ModeloEstrito):
    protocolo: Protocolo
    versao_solicitacao: Versao
    chave_idempotencia: Identificador
    anexos: list[Identificador] = Field(default_factory=list, max_length=8)
    pergunta_geral: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1,
                                                     max_length=2000)] | None = None

    @model_validator(mode="after")
    def conferir_caminho(self) -> Self:
        if len(set(self.anexos)) != len(self.anexos) or bool(self.anexos) == bool(self.pergunta_geral):
            raise ValueError("Informe anexos distintos ou uma pergunta geral para o atendimento.")
        return self


class AtendimentoEncaminhado(ModeloEstrito):
    protocolo: Protocolo
    minuta_id: Identificador
    versao_minuta: Versao
    repetida: bool


class FalhaFerramenta(RuntimeError):
    def __init__(self, resposta):
        super().__init__(resposta.erro.mensagem)
        self.status = resposta.status
        self.codigo = resposta.erro.codigo


def _chamar(nome, argumentos, contexto):
    resposta = executar(nome, argumentos, contexto)
    if resposta.erro is not None:
        raise FalhaFerramenta(resposta)
    return resposta.dados


def _conferir_pedido(session, pedido, evento):
    destinos = TRANSICOES_OPERACIONAIS.get(pedido.situacao, ())
    if (pedido.versao != evento.versao_solicitacao
            or (pedido.situacao != Situacao.EM_PROCESSAMENTO and Situacao.EM_PROCESSAMENTO not in destinos)):
        raise ConflitoPersistencia("Estado ou versão do atendimento mudou.")
    anexos = [session.get(Anexo, anexo_id) for anexo_id in evento.anexos]
    if any(anexo is None or anexo.protocolo != pedido.protocolo for anexo in anexos):
        raise AcessoRecusado("Recurso não encontrado para este usuário.", 404)
    if pedido.situacao == Situacao.AGUARDANDO_COMPLEMENTACAO and not any(
        anexo.recebido_em >= pedido.atualizada_em for anexo in anexos
    ):
        raise ConflitoPersistencia("O complemento exige um anexo posterior à pendência.")


def preparar_atendimento(contexto: Contexto, evento: AtendimentoRegistrado) -> AtendimentoEncaminhado:
    """Recebe contexto montado no servidor. Grava extrações, minuta e recibo atomicamente."""
    db = contexto.database
    pessoa = autenticar(db, contexto.credencial)
    repo = RepositorioOperacional(db)
    processamento = ServicoProcessamento(db)

    def autorizar(session):
        return autorizar_solicitacao(session, pessoa, evento.protocolo)

    with db.session() as session:
        pedido = autorizar(session)
        recibo = session.scalar(select(Idempotencia).where(Idempotencia.titular_id == pessoa.id,
                                 Idempotencia.operacao == OPERACAO, Idempotencia.chave == evento.chave_idempotencia))
        repetida = recibo is not None
        if not repetida:
            _conferir_pedido(session, pedido, evento)
        categoria, ciclo = pedido.categoria, pedido.ano_letivo
        prontas = {}
        for anexo_id in (() if repetida else evento.anexos):
            anterior = session.scalar(select(Extracao).where(Extracao.anexo_id == anexo_id)
                                      .order_by(Extracao.versao.desc()).limit(1))
            if anterior is not None:
                prontas[anexo_id] = ExtracaoV1.model_validate(anterior.payload)

    extracoes = []
    orientacao = None
    # Chamadas externas ou OCR ficam fora da transação SQLite. Nenhum efeito é publicado aqui.
    if not repetida:
        if evento.pergunta_geral:
            orientacao = _chamar("rag", {"pergunta": evento.pergunta_geral, "categoria": categoria,
                                        "ano_letivo": ciclo}, contexto)
        else:
            extracoes = [prontas.get(i) or _chamar("extracao", {"anexo_id": i}, contexto) for i in evento.anexos]

    def encaminhar(session):
        pedido = autorizar(session)
        _conferir_pedido(session, pedido, evento)
        if pedido.situacao != Situacao.EM_PROCESSAMENTO:
            processamento.transicionar_na_sessao(session, pedido.protocolo, pedido.versao, Situacao.EM_PROCESSAMENTO)
        for extracao in extracoes:
            if extracao.anexo_id not in prontas:
                repo.salvar_extracao_na_sessao(session, extracao)
        ultima = session.scalar(select(VersaoIndividual).where(VersaoIndividual.protocolo == evento.protocolo)
                               .order_by(VersaoIndividual.versao.desc()).limit(1))
        texto = "A documentação foi processada. Confira os campos e suas origens na revisão."
        pendencias = [f"A extração do anexo {e.anexo_id} requer conferência." for e in extracoes if e.estado != "concluida"]
        if orientacao is not None:
            texto = orientacao.texto
            pendencias = ["O acervo exige esclarecimento ou revisão da orientação."] if orientacao.requer_revisao else []
        minuta = MinutaIndividualV1(id=ultima.id if ultima else str(uuid4()), protocolo=evento.protocolo,
                                   versao=ultima.versao + 1 if ultima else 1, situacao="aguardando_revisao",
                                   categoria=pedido.categoria, ano_letivo=pedido.ano_letivo, texto=texto,
                                   fontes=orientacao.fontes if orientacao else [], pendencias=pendencias,
                                   verificacoes=[VerificacaoDocumentoV1(codigo=campo.nome, estado=campo.estado,
                                                                       justificativa="Campo lido na extração privada.",
                                                                       origens=[campo.origem])
                                                 for e in extracoes for campo in e.campos if campo.origem is not None],
                                   criada_em=agora(), revisao=None)
        processamento.salvar_minuta_na_sessao(session, minuta)
        return {"protocolo": minuta.protocolo, "minuta_id": minuta.id, "versao_minuta": minuta.versao}, False

    resultado = repo._idempotente(pessoa.id, OPERACAO, evento.chave_idempotencia,
                                 evento.model_dump(mode="json", exclude={"chave_idempotencia"}), encaminhar,
                                 preparar=autorizar)
    return AtendimentoEncaminhado(**resultado.dados, repetida=resultado.repetida)
