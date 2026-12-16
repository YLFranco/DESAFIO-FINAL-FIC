"""Montagem explícita com as dependências autenticadas da API06 (#8)."""

from contextlib import contextmanager
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import ValidationError

from app.contracts.v1.enums import Categoria, ErroCodigo, Situacao
from app.contracts.v1.models import IndicadoresV1, RecorteV1
from app.persistence.database import DatabaseError
from app.persistence.repository import ConflitoPersistencia, PermissaoPersistencia
from .engine import HistoricoInsuficiente
from .minuta import ReciboMinuta, SolicitarMinuta, gerar_minuta
from .sqlite import ler_painel
from .views import montar_visoes


@contextmanager
def recusas_da_minuta():
    """Traduz as recusas da geração, pela rota do gestor ou pelo workflow."""
    try:
        yield
    except PermissaoPersistencia:
        raise HTTPException(403, detail={"codigo": ErroCodigo.VALIDACAO_CONTRATO,
                                        "mensagem": "Perfil gestor necessário para gerar minuta."}) from None
    except HistoricoInsuficiente as exc:
        raise HTTPException(409, detail={"codigo": ErroCodigo.EXTRACAO_INCOMPLETA,
                                        "mensagem": "Indicadores não calculados: " + exc.codigo}) from None
    except ConflitoPersistencia:
        raise HTTPException(409, detail={"codigo": ErroCodigo.VERSAO_DIVERGENTE,
                                        "mensagem": "Consulte a versão do recorte e a chave de reenvio."}) from None


def build_indicators_router(actor_dependency, database_dependency):
    """Não incluir sem resolver Actor e sessão no servidor; somente GET e GESTOR."""
    router = APIRouter(prefix="/api/v1/indicadores", tags=["Indicadores gerenciais"])

    def carregar(inicio: datetime, fim: datetime, corte: datetime,
                 categoria: Categoria | None = None, situacao: Situacao | None = None,
                 ator=Depends(actor_dependency), database=Depends(database_dependency)):
        try:
            recorte = RecorteV1(inicio=inicio, fim=fim, corte=corte, categoria=categoria, situacao=situacao)
            return ler_painel(database, ator, recorte, gerados_em=datetime.now(timezone.utc))
        except PermissaoPersistencia:
            raise HTTPException(403, detail={"codigo": ErroCodigo.VALIDACAO_CONTRATO,
                                            "mensagem": "Perfil gestor necessário para consultar indicadores."}) from None
        except ValidationError:
            raise HTTPException(422, detail={"codigo": ErroCodigo.VALIDACAO_CONTRATO,
                                            "mensagem": "Período e corte exigem datas com fuso e intervalo crescente."}) from None
        except HistoricoInsuficiente as exc:
            raise HTTPException(409, detail={"codigo": ErroCodigo.EXTRACAO_INCOMPLETA,
                                            "mensagem": "Indicadores não calculados: " + exc.codigo}) from None
        except DatabaseError:
            raise HTTPException(503, detail={"codigo": ErroCodigo.ERRO_INTERNO,
                                            "mensagem": "Persistência indisponível para leitura consistente."}) from None

    @router.get("", response_model=IndicadoresV1)
    def indicadores(response: Response, painel=Depends(carregar)):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Indicadores-Versao"] = painel.indicadores().versao_dados
        return painel.indicadores()

    @router.get("/visoes")
    def visoes(response: Response, painel=Depends(carregar)):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Indicadores-Versao"] = painel.indicadores().versao_dados
        return montar_visoes(painel)

    @router.post("/minutas", response_model=ReciboMinuta)
    def minutas(comando: SolicitarMinuta, response: Response,
                ator=Depends(actor_dependency), database=Depends(database_dependency)):
        with recusas_da_minuta():
            recibo = gerar_minuta(database, ator, comando)
        response.headers["Cache-Control"] = "no-store"
        return recibo

    return router
