"""API08: somente leitura humana, com dependencias autenticadas da API06."""

from fastapi import APIRouter, Depends, HTTPException, Query

from app.contracts.v1.enums import ErroCodigo
from app.persistence.database import DatabaseBusy
from app.persistence.repository import PermissaoPersistencia, RegistroNaoEncontrado
from .audit import ServicoAuditoria


def build_audit_router(actor_dependency, database_dependency):
    router = APIRouter(prefix="/api/v1/auditoria", tags=["Auditoria restrita"])

    def consultar(ator, db, **kwargs):
        try:
            return {"eventos": ServicoAuditoria(db).listar(ator, **kwargs)}
        except PermissaoPersistencia:
            raise HTTPException(403, detail={"codigo": ErroCodigo.VALIDACAO_CONTRATO,
                                            "mensagem": "Perfil sem acesso a esta auditoria."}) from None
        except RegistroNaoEncontrado:
            raise HTTPException(404, detail={"codigo": ErroCodigo.ROTA_NAO_ENCONTRADA,
                                            "mensagem": "Recurso nao encontrado."}) from None
        except DatabaseBusy:
            raise HTTPException(503, detail={"codigo": ErroCodigo.ERRO_INTERNO,
                                            "mensagem": "Banco ocupado; tente novamente."},
                                headers={"Retry-After": "1"}) from None

    @router.get("/solicitacoes/{protocolo}")
    def individual(protocolo: str, apos_id: int = Query(0, ge=0), limite: int = Query(100, ge=1, le=100),
                   ator=Depends(actor_dependency), database=Depends(database_dependency)):
        return consultar(ator, database, protocolo=protocolo, apos_id=apos_id, limite=limite)

    @router.get("/relatorios/{relatorio_id}/{versao}")
    def gerencial(relatorio_id: str, versao: int, apos_id: int = Query(0, ge=0), limite: int = Query(100, ge=1, le=100),
                  ator=Depends(actor_dependency), database=Depends(database_dependency)):
        return consultar(ator, database, relatorio_id=relatorio_id, relatorio_versao=versao,
                         apos_id=apos_id, limite=limite)

    return router
