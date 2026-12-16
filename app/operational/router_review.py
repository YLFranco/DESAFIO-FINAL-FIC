"""Montagem explicita: incluir somente com dependencias de sessao autenticada."""

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import ValidationError

from app.contracts.v1.base import HashSHA256, Identificador, ModeloEstrito, Texto, Versao
from app.contracts.v1.consulta_gerencial import HistoricoRelatorioGerencial, ListaRelatoriosGerenciais
from app.contracts.v1.consulta_individual import ConsultaRevisaoIndividual, ListaRevisaoIndividual
from app.contracts.v1.enums import DecisaoRevisao, ErroCodigo, Situacao
from app.persistence.database import DatabaseBusy
from app.persistence.repository import (
    ConflitoPersistencia, PermissaoPersistencia, RegistroNaoEncontrado,
)
from .review import ServicoRevisao


class ComandoVersao(ModeloEstrito):
    esperado_sha256: HashSHA256
    chave_idempotencia: Identificador


class Decidir(ComandoVersao):
    decisao: DecisaoRevisao
    justificativa: Texto


class Editar(ComandoVersao):
    texto: Texto


class EditarGerencial(Editar):
    justificativa: Texto | None = None


class Transicionar(ModeloEstrito):
    versao_solicitacao: Versao
    destino: Situacao
    justificativa: Texto
    chave_idempotencia: Identificador


def build_review_router(actor_dependency, database_dependency):
    """Injecao permite integrar #8 sem abrir uma rota anonima nesta branch."""
    router = APIRouter(prefix="/api/v1/revisoes", tags=["Revisao humana"])

    def service(ator=Depends(actor_dependency), database=Depends(database_dependency)):
        return ServicoRevisao(database, ator)

    def executar(function, *args, **kwargs):
        try:
            result = function(*args, **kwargs)
            if hasattr(result, "repetida"):
                return {"dados": result.dados, "repetida": result.repetida}
            return result
        except PermissaoPersistencia:
            raise HTTPException(403, detail={"codigo": ErroCodigo.VALIDACAO_CONTRATO,
                                            "mensagem": "Perfil sem acesso a esta operacao."}) from None
        except RegistroNaoEncontrado:
            raise HTTPException(404, detail={"codigo": ErroCodigo.ROTA_NAO_ENCONTRADA,
                                            "mensagem": "Artefato nao encontrado."}) from None
        except ConflitoPersistencia:
            raise HTTPException(409, detail={"codigo": ErroCodigo.VERSAO_DIVERGENTE,
                                            "mensagem": "Estado, versao ou conteudo incompativel; consulte novamente."}) from None
        except ValidationError:
            raise HTTPException(422, detail={"codigo": ErroCodigo.VALIDACAO_CONTRATO,
                                            "mensagem": "Comando incompativel com o contrato."}) from None
        except DatabaseBusy:
            raise HTTPException(503, detail={"codigo": ErroCodigo.ERRO_INTERNO,
                                            "mensagem": "Banco ocupado; reenvie com a mesma chave."},
                                headers={"Retry-After": "1"}) from None

    @router.post("/solicitacoes/{protocolo}/situacao")
    def transicionar(protocolo: str, body: Transicionar, srv=Depends(service)):
        return executar(srv.transicionar, protocolo, body.versao_solicitacao,
                        body.destino, body.justificativa, body.chave_idempotencia)

    @router.get("/individual", response_model=ListaRevisaoIndividual)
    def listar_individuais(response: Response, srv=Depends(service)):
        response.headers["Cache-Control"] = "no-store"
        return executar(srv.listar_individuais)

    @router.get("/individual/{protocolo}", response_model=ConsultaRevisaoIndividual)
    def contexto_individual(protocolo: str, response: Response, srv=Depends(service)):
        response.headers["Cache-Control"] = "no-store"
        return executar(srv.consultar_individual, protocolo)

    @router.get("/individual/{protocolo}/{artefato_id}/{versao}")
    def consultar_individual(protocolo: str, artefato_id: str, versao: int, srv=Depends(service)):
        return executar(srv.consultar, artefato_id, versao, protocolo=protocolo)

    @router.get("/gerencial", response_model=ListaRelatoriosGerenciais)
    def listar_gerenciais(response: Response, srv=Depends(service)):
        response.headers["Cache-Control"] = "no-store"
        return executar(srv.listar_gerenciais)

    @router.get("/gerencial/{artefato_id}", response_model=HistoricoRelatorioGerencial)
    def historico_gerencial(artefato_id: str, response: Response, srv=Depends(service)):
        response.headers["Cache-Control"] = "no-store"
        return executar(srv.historico_gerencial, artefato_id)

    @router.get("/gerencial/{artefato_id}/{versao}")
    def consultar_gerencial(artefato_id: str, versao: int, srv=Depends(service)):
        return executar(srv.consultar, artefato_id, versao, gerencial=True)

    @router.post("/individual/{protocolo}/{artefato_id}/{versao}/decisao")
    def decidir_individual(protocolo: str, artefato_id: str, versao: int, body: Decidir, srv=Depends(service)):
        return executar(srv.revisar, artefato_id, versao, body.decisao, body.justificativa,
                        body.esperado_sha256, body.chave_idempotencia, protocolo=protocolo)

    @router.post("/gerencial/{artefato_id}/{versao}/decisao")
    def decidir_gerencial(artefato_id: str, versao: int, body: Decidir, srv=Depends(service)):
        return executar(srv.revisar, artefato_id, versao, body.decisao, body.justificativa,
                        body.esperado_sha256, body.chave_idempotencia, gerencial=True)

    @router.post("/individual/{protocolo}/{artefato_id}/{versao}/edicao")
    def editar_individual(protocolo: str, artefato_id: str, versao: int, body: Editar, srv=Depends(service)):
        return executar(srv.editar, artefato_id, versao, body.texto, body.esperado_sha256,
                        body.chave_idempotencia, protocolo=protocolo)

    @router.post("/gerencial/{artefato_id}/{versao}/edicao")
    def editar_gerencial(artefato_id: str, versao: int, body: EditarGerencial, srv=Depends(service)):
        return executar(srv.editar, artefato_id, versao, body.texto, body.esperado_sha256,
                        body.chave_idempotencia, gerencial=True, justificativa=body.justificativa)

    @router.post("/individual/{protocolo}/{artefato_id}/{versao}/liberacao")
    def liberar_individual(protocolo: str, artefato_id: str, versao: int, body: ComandoVersao, srv=Depends(service)):
        return executar(srv.liberar, artefato_id, versao, body.esperado_sha256,
                        body.chave_idempotencia, protocolo=protocolo)

    @router.post("/gerencial/{artefato_id}/{versao}/liberacao")
    def liberar_gerencial(artefato_id: str, versao: int, body: ComandoVersao, srv=Depends(service)):
        return executar(srv.liberar, artefato_id, versao, body.esperado_sha256,
                        body.chave_idempotencia, gerencial=True)

    return router
