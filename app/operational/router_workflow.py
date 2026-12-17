"""Recebe a referência de uma execução autorizada pela sessão que registrou o evento."""

from functools import partial
from hashlib import sha256
from hmac import compare_digest
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, Security
from fastapi.security import APIKeyHeader
from pydantic import Field
from sqlalchemy import select

from app.agente import AtendimentoEncaminhado, AtendimentoRegistrado, Contexto, executar as executar_ferramenta
from app.agente.contratos import LIMITE_ANEXOS_ATENDIMENTO
from app.contracts.v1.base import HashSHA256, Identificador, ModeloEstrito, Protocolo, Versao
from app.contracts.v1.enums import Categoria, Situacao
from app.operational.auth import AcessoRecusado, autenticar_em_sessao, autenticar_referencia_em_sessao, referencia_sessao
from app.operational.dependencies import database, token
from app.persistence.models import Anexo, Idempotencia
from app.persistence.repository import ConflitoPersistencia, RepositorioOperacional, canonico
from app.services.documentos.audio import PoliticaProcessamentoExterno, adaptar_anexo_audio, transcrever_anexo
from app.services.documentos.docx import extrair_docx_para_revisao
from .atendimento import OPERACAO, _conferir_pedido, preparar_atendimento
from .fila_workflows import (
    ATENDIMENTOS, Despacho, FalhaHTTPWorkflow, buscar_registro, executar_registro, progresso, recibo_gravado,
    registrar_progresso,
)
from .permissions import autorizar_solicitacao
from .retomada import ReciboRetomada, decisoes_pendentes, retomar
from .review import ServicoProcessamento, TRANSICOES_OPERACIONAIS, pode_reprocessar_anexo


OPERACAO_REGISTRO = ATENDIMENTOS
chave_workflow = APIKeyHeader(name="X-EduOrienta-Workflow-Key", auto_error=False)


class ReferenciaWorkflow(ModeloEstrito):
    execucao_id: UUID


class InicioSemDocumentos(ModeloEstrito):
    protocolo: Protocolo
    versao_solicitacao: Versao
    chave_idempotencia: Identificador
    solicitar_documentos: Literal[True]


class ComplementoPendente(ModeloEstrito):
    protocolo: Protocolo
    situacao: Literal["aguardando_complementacao"] = "aguardando_complementacao"
    repetida: bool


class ReciboWorkflow(ReferenciaWorkflow):
    encaminhamento: AtendimentoEncaminhado | ComplementoPendente


class RegistroWorkflow(ReferenciaWorkflow):
    sessao: HashSHA256
    evento: AtendimentoRegistrado | InicioSemDocumentos
    automatico: bool = False
    anexo_novo: Identificador | None = None
    anexos_excedentes: bool = False
    despacho: Despacho = Field(default_factory=Despacho)


class ReferenciaDecisao(ModeloEstrito):
    evento_id: Annotated[int, Field(strict=True, ge=1)]


class DecisoesPendentes(ModeloEstrito):
    eventos: list[ReferenciaDecisao]


def _configurada(request):
    chave = request.app.state.settings.n8n_chave_api
    if chave is None:
        raise HTTPException(503, "Integração de atendimento indisponível.")
    return chave.get_secret_value()


def conferir_servico(request: Request, chave: str | None = Security(chave_workflow)):
    esperada = _configurada(request)
    if chave is None or len(chave) > 128 or not compare_digest(chave.encode(), esperada.encode()):
        raise HTTPException(403, "Credencial do workflow recusada.")


def _ultimo_atendimento_automatico(session, protocolo):
    return session.scalar(select(Idempotencia).where(
        Idempotencia.operacao == ATENDIMENTOS,
        Idempotencia.resultado["automatico"].as_boolean().is_(True),
        Idempotencia.resultado["evento"]["protocolo"].as_string() == protocolo,
    ).order_by(Idempotencia.id.desc()).limit(1))


def _gravar_atendimento_automatico(session, pessoa_id, registro):
    payload = registro.evento.model_dump(mode="json")
    session.add(Idempotencia(
        titular_id=pessoa_id, operacao=ATENDIMENTOS, chave=f"AUTO-{registro.execucao_id}",
        payload_sha256=sha256(canonico(payload).encode()).hexdigest(), resultado=registro.model_dump(mode="json"),
    ))


def registrar_atendimento_automatico(session, pedido, anexo_novo=None, *, credencial):
    pode_processar = (
        pedido.situacao == Situacao.EM_PROCESSAMENTO
        or Situacao.EM_PROCESSAMENTO in TRANSICOES_OPERACIONAIS.get(pedido.situacao, ())
        or pode_reprocessar_anexo(session, pedido, anexo_novo)
    )
    if not pode_processar:
        return
    pessoa = autenticar_em_sessao(session, credencial)
    autorizar_solicitacao(session, pessoa, pedido.protocolo, escrita=True)
    execucao_id = uuid4()
    dados = dict(protocolo=pedido.protocolo, versao_solicitacao=pedido.versao, chave_idempotencia=f"AUTO-{execucao_id}")
    anexos = list(session.scalars(select(Anexo.id).where(Anexo.protocolo == pedido.protocolo)
                                 .order_by(Anexo.recebido_em.desc(), Anexo.id.desc())
                                 .limit(LIMITE_ANEXOS_ATENDIMENTO + 1)))
    if anexos:
        evento = AtendimentoRegistrado(**dados, anexos=list(reversed(anexos[:LIMITE_ANEXOS_ATENDIMENTO])))
    elif pedido.categoria == Categoria.SED10:
        evento = InicioSemDocumentos(**dados, solicitar_documentos=True)
    else:
        # A consulta usa o código de serviço e o ciclo, sem a mensagem privada do pedido.
        evento = AtendimentoRegistrado(
            **dados, pergunta_geral=f"Quais são as orientações gerais para o serviço {pedido.categoria.value}?",
        )
    anterior = _ultimo_atendimento_automatico(session, pedido.protocolo)
    if anterior is not None and progresso(anterior).estado != "concluida":
        registrar_progresso(anterior, Despacho(estado="substituida"))
    registro = RegistroWorkflow(
        execucao_id=execucao_id, sessao=referencia_sessao(credencial), evento=evento,
        automatico=True, anexo_novo=anexo_novo, anexos_excedentes=len(anexos) > LIMITE_ANEXOS_ATENDIMENTO,
    )
    _gravar_atendimento_automatico(session, pessoa.id, registro)


def retomar_atendimento_automatico(session, pedido, anexo_id, *, credencial):
    """Reagenda um upload confirmado quando a sessão do despacho anterior se encerrou."""
    pessoa = autenticar_em_sessao(session, credencial)
    pedido = autorizar_solicitacao(session, pessoa, pedido.protocolo, escrita=True)
    anterior = _ultimo_atendimento_automatico(session, pedido.protocolo)
    if anterior is None or anterior.titular_id != pessoa.id:
        return
    registro = RegistroWorkflow.model_validate(anterior.resultado)
    despacho = registro.despacho
    if (not isinstance(registro.evento, AtendimentoRegistrado) or anexo_id not in registro.evento.anexos
            or registro.evento.versao_solicitacao != pedido.versao
            or despacho.estado in {"concluida", "substituida"}
            or (despacho.estado == "falha" and despacho.motivo != "sessao_encerrada")
            or recibo_gravado(session, anterior) is not None):
        return
    try:
        autenticar_referencia_em_sessao(session, registro.sessao)
    except AcessoRecusado:
        pass
    else:
        return

    registrar_progresso(anterior, despacho.model_copy(update={"estado": "substituida", "reservada_ate": None}))
    # O novo despacho usa a sessão atual e preserva a chave que protege a gravação da minuta.
    retomada = registro.model_copy(update={
        "execucao_id": uuid4(), "sessao": referencia_sessao(credencial), "despacho": Despacho(),
    })
    _gravar_atendimento_automatico(session, pessoa.id, retomada)


def _solicitar_documentos(contexto, evento, conferir_registro):
    repositorio = RepositorioOperacional(contexto.database)
    processamento = ServicoProcessamento(contexto.database)

    def autorizar(session):
        return autorizar_solicitacao(session, contexto.autenticar_em(session), evento.protocolo, escrita=True)

    def abrir_pendencia(session):
        conferir_registro(session)
        pedido = autorizar(session)
        existe_anexo = session.scalar(select(Anexo.id).where(Anexo.protocolo == pedido.protocolo).limit(1))
        if (pedido.categoria != Categoria.SED10 or pedido.versao != evento.versao_solicitacao
                or pedido.situacao != Situacao.RECEBIDA or existe_anexo is not None):
            raise ConflitoPersistencia("O protocolo precisa ser reavaliado com os documentos atuais.")
        atual = processamento.transicionar_na_sessao(
            session, pedido.protocolo, pedido.versao, Situacao.EM_PROCESSAMENTO,
        )
        processamento.transicionar_na_sessao(session, atual.protocolo, atual.versao, Situacao.AGUARDANDO_COMPLEMENTACAO)
        return {"protocolo": pedido.protocolo, "situacao": Situacao.AGUARDANDO_COMPLEMENTACAO.value}, False

    resultado = repositorio._idempotente(
        contexto.autenticar().id, OPERACAO, evento.chave_idempotencia,
        evento.model_dump(mode="json", exclude={"chave_idempotencia"}), abrir_pendencia, preparar=autorizar,
    )
    return ComplementoPendente(**resultado.dados, repetida=resultado.repetida)


def _validar_audio_privado(caminho, anexo):
    doc = transcrever_anexo(caminho, anexo, politica=PoliticaProcessamentoExterno(), ambiente={})
    return adaptar_anexo_audio(doc, anexo)


def executar_atendimento(db, arquivos, execucao_id, conector_rag, *, automatico=False):
    with executar_registro(db, ATENDIMENTOS, execucao_id, automatico=automatico) as dados:
        registro = RegistroWorkflow.model_validate(dados)

        def conferir_registro(session):
            if progresso(buscar_registro(session, ATENDIMENTOS, execucao_id)).estado == "substituida":
                raise ConflitoPersistencia("Um novo documento substituiu este disparo.")

        contexto = Contexto(
            db, arquivos, None, rag=conector_rag, correlacao_id=registro.execucao_id,
            extrair_docx=extrair_docx_para_revisao, extrair_audio=_validar_audio_privado,
            referencia_sessao=registro.sessao,
            encaminhar=partial(
                preparar_atendimento, conferir_registro=conferir_registro, anexo_novo=registro.anexo_novo,
                anexos_excedentes=registro.anexos_excedentes, fundamentar_documentacao=registro.automatico,
            ),
        )
        if isinstance(registro.evento, InicioSemDocumentos):
            recibo = _solicitar_documentos(contexto, registro.evento, conferir_registro)
        else:
            resposta = executar_ferramenta("encaminhamento", registro.evento.model_dump(), contexto)
            if resposta.erro is not None:
                tipos = {detalhe.tipo for detalhe in resposta.erro.detalhes}
                raise FalhaHTTPWorkflow(
                    resposta.status, {"codigo": resposta.erro.codigo, "mensagem": resposta.erro.mensagem},
                    transitoria=bool(tipos & {"banco_ocupado", "timeout", "limite_provedor"}),
                )
            recibo = resposta.dados
        return ReciboWorkflow(execucao_id=execucao_id, encaminhamento=recibo)


def build_workflow_router(conector_rag=None):
    router = APIRouter(prefix="/api/v1", tags=["Atendimento por workflow"])

    @router.post("/workflows/atendimentos", status_code=202, response_model=ReferenciaWorkflow)
    def registrar(evento: AtendimentoRegistrado, request: Request, response: Response,
                  credencial: str = Depends(token), db=Depends(database)):
        _configurada(request)
        contexto = Contexto(db, request.app.state.private_files, credencial)
        pessoa = contexto.autenticar()
        sessao = referencia_sessao(credencial)
        chave = sha256(f"{sessao}:{evento.chave_idempotencia}".encode()).hexdigest()
        repo = RepositorioOperacional(db)

        def autorizar(session):
            return autorizar_solicitacao(session, contexto.autenticar_em(session), evento.protocolo)

        def registrar_referencia(session):
            _conferir_pedido(session, autorizar(session), evento)
            registro = RegistroWorkflow(execucao_id=uuid4(), sessao=sessao, evento=evento)
            return registro.model_dump(mode="json"), False

        resultado = repo._idempotente(pessoa.id, OPERACAO_REGISTRO, chave, evento.model_dump(mode="json"),
                                     registrar_referencia, preparar=autorizar)
        response.headers["Cache-Control"] = "no-store"
        return ReferenciaWorkflow(execucao_id=resultado.dados["execucao_id"])

    @router.post("/interno/workflows/atendimentos", response_model=ReciboWorkflow,
                 dependencies=[Depends(conferir_servico)])
    def executar(referencia: ReferenciaWorkflow, request: Request, response: Response, db=Depends(database)):
        response.headers["Cache-Control"] = "no-store"
        return executar_atendimento(db, request.app.state.private_files, referencia.execucao_id, conector_rag)

    @router.get("/interno/workflows/retomadas", response_model=DecisoesPendentes,
                dependencies=[Depends(conferir_servico)])
    def listar_retomadas(response: Response, limite: Annotated[int, Query(ge=1, le=20)] = 10, db=Depends(database)):
        ids = decisoes_pendentes(db, limite=limite)
        response.headers["Cache-Control"] = "no-store"
        return DecisoesPendentes(eventos=[ReferenciaDecisao(evento_id=i) for i in ids])

    @router.post("/interno/workflows/retomadas", response_model=ReciboRetomada,
                 dependencies=[Depends(conferir_servico)])
    def executar_retomada(referencia: ReferenciaDecisao, response: Response, db=Depends(database)):
        recibo = retomar(db, referencia.evento_id)
        response.headers["Cache-Control"] = "no-store"
        return recibo

    return router
