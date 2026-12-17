"""Minuta gerencial pelo n8n, ligada ao gestor autenticado que fez a solicitação (IA09).

Segue o desenho da IA07: a sessão humana registra o pedido e o workflow recebe só uma referência.
"""

from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field, model_validator

from app.contracts.v1.base import HashSHA256, Identificador, ModeloEstrito
from app.contracts.v1.enums import Perfil
from app.contracts.v1.models import IndicadoresV1
from app.operational.auth import autenticar_em_sessao, autenticar_referencia_em_sessao, referencia_sessao
from app.operational.dependencies import actor, database, token
from app.operational.fila_workflows import (
    MINUTAS, Despacho, buscar_registro, conferir_chave_minuta, executar_registro, progresso, recibo_gravado,
    situacao_despacho,
)
from app.operational.limites_workflow import LimitesWorkflow
from app.operational.router_workflow import conferir_servico
from app.persistence.repository import PermissaoPersistencia, RegistroNaoEncontrado, RepositorioOperacional, agora
from .minuta import ReciboMinuta, SolicitarMinuta, conferir_versao, gerar_minuta
from .router import recusas_da_minuta

OPERACAO_REGISTRO = MINUTAS


class ReferenciaMinuta(ModeloEstrito):
    execucao_id: UUID


class ReciboMinutaWorkflow(ReferenciaMinuta):
    minuta: ReciboMinuta


class RegistroMinuta(ReferenciaMinuta):
    sessao: HashSHA256
    comando: SolicitarMinuta
    retrato: IndicadoresV1 | None = None
    despacho: Despacho = Field(default_factory=Despacho)


class SituacaoSolicitacaoMinuta(ReferenciaMinuta):
    estado: Literal["pendente", "em_processamento", "aguardando_revisao", "falha"]
    versao_dados: Identificador
    minuta: ReciboMinuta | None = None
    motivo: Literal["sessao_encerrada", "versao_divergente", "limite_tentativas", "falha_workflow"] | None = None

    @model_validator(mode="after")
    def validar_minuta(self):
        if (self.estado == "aguardando_revisao") != (self.minuta is not None):
            raise ValueError("A minuta deve acompanhar o estado aguardando revisão.")
        if self.minuta is not None and self.minuta.versao_dados != self.versao_dados:
            raise ValueError("A minuta precisa usar a versão de dados da solicitação.")
        return self


def _chave_configurada(request: Request) -> str:
    chave = request.app.state.settings.n8n_chave_api
    if chave is None:
        raise HTTPException(503, "Integração da minuta gerencial indisponível.")
    return chave.get_secret_value()


def executar_minuta(db, execucao_id, *, automatico=False):
    with executar_registro(db, MINUTAS, execucao_id, automatico=automatico) as dados:
        registro = RegistroMinuta.model_validate(dados)

        def conferir_sessao(session):
            return autenticar_referencia_em_sessao(session, registro.sessao)

        with db.session() as session:
            pessoa = conferir_sessao(session)
        with recusas_da_minuta():
            minuta = gerar_minuta(
                db, pessoa, registro.comando, retrato=registro.retrato, conferir_sessao=conferir_sessao,
                execucao_id=registro.execucao_id,
            )
        return ReciboMinutaWorkflow(execucao_id=execucao_id, minuta=minuta)


def build_minuta_workflow_router():
    router = APIRouter(prefix="/api/v1", tags=["Minuta gerencial por workflow"])

    @router.post("/workflows/minutas-gerenciais", status_code=202, response_model=ReferenciaMinuta)
    def registrar(comando: SolicitarMinuta, request: Request, response: Response,
                  credencial: str = Depends(token), db=Depends(database)):
        _chave_configurada(request)
        sessao = referencia_sessao(credencial)
        chave = sha256(f"{sessao}:{comando.chave_idempotencia}".encode()).hexdigest()
        payload = comando.model_dump(mode="json")

        def gestor(session):
            pessoa = autenticar_em_sessao(session, credencial)
            if Perfil.GESTOR not in pessoa.perfis:
                raise PermissaoPersistencia("Perfil gestor necessário para gerar minuta")
            return pessoa

        def registrar_referencia(session):
            pessoa = gestor(session)
            tem_recibo = conferir_chave_minuta(session, pessoa.id, payload)
            retrato = None if tem_recibo else conferir_versao(session, pessoa, comando)
            registro = RegistroMinuta(execucao_id=uuid4(), sessao=sessao, comando=comando, retrato=retrato)
            return registro.model_dump(mode="json"), False

        with recusas_da_minuta():
            with db.session() as session:
                pessoa = gestor(session)
            resultado = RepositorioOperacional(db)._idempotente(
                pessoa.id, OPERACAO_REGISTRO, chave, payload, registrar_referencia, preparar=gestor)
        response.headers["Cache-Control"] = "no-store"
        return ReferenciaMinuta(execucao_id=resultado.dados["execucao_id"])

    @router.get("/workflows/minutas-gerenciais/{execucao_id}", response_model=SituacaoSolicitacaoMinuta)
    def consultar(execucao_id: UUID, response: Response, pessoa=Depends(actor), db=Depends(database)):
        if Perfil.GESTOR not in pessoa.perfis:
            raise HTTPException(403, "Perfil gestor necessário para consultar a solicitação.")
        with db.session() as session:
            linha = buscar_registro(session, MINUTAS, execucao_id)
            if linha.titular_id != pessoa.id:
                raise RegistroNaoEncontrado("Solicitação indisponível para o gestor.")
            registro = RegistroMinuta.model_validate(linha.resultado)
            recibo = recibo_gravado(session, linha)
            situacao = situacao_despacho(progresso(linha), LimitesWorkflow.do_ambiente(), agora())
        response.headers["Cache-Control"] = "no-store"
        estado = situacao.estado if situacao.estado in {"pendente", "em_processamento"} else "falha"
        return SituacaoSolicitacaoMinuta(
            execucao_id=execucao_id, versao_dados=registro.comando.versao_dados,
            estado="aguardando_revisao" if recibo is not None else estado,
            minuta=ReciboMinuta(**recibo, repetida=False) if recibo is not None else None,
            motivo=situacao.motivo if recibo is None else None,
        )

    @router.post("/interno/workflows/minutas-gerenciais", response_model=ReciboMinutaWorkflow,
                 dependencies=[Depends(conferir_servico)])
    def executar(referencia: ReferenciaMinuta, response: Response, db=Depends(database)):
        response.headers["Cache-Control"] = "no-store"
        return executar_minuta(db, referencia.execucao_id)

    return router
