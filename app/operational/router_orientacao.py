"""Consulta geral do cidadão via n8n e consulta do acervo pelo workflow."""

import asyncio
from time import monotonic

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from app.agente.contratos import ConectorRAG, PerguntaRAG
from app.agente.ferramentas import Recusa
from app.contracts.v1.enums import ANO_LETIVO_ATIVO, ErroCodigo, Perfil
from app.contracts.v1.models import RespostaRAGV1
from app.contracts.v1.portal_seduc import PerguntaPortalSeduc, RespostaPortalSeducV1
from app.contracts.v1.rag_publico import validar_rag
from app.services.portal_seduc import PortalSeduc
from app.services.rag import pergunta_individual
from .dependencies import actor
from .router_workflow import conferir_servico

ROTA_ORIENTACAO = "/api/v1/assistente/orientacoes"
PRAZO_ACERVO_S = 4
PRAZO_N8N_S = 7


def _indisponivel(mensagem: str) -> HTTPException:
    return HTTPException(503, detail={"codigo": ErroCodigo.FONTE_INDISPONIVEL, "mensagem": mensagem})


def _resposta_conferida(valor: object, entrada: PerguntaRAG) -> RespostaRAGV1:
    resposta = validar_rag(valor)
    if resposta.ano_letivo != entrada.ano_letivo or any(
        fonte.ano_letivo not in (None, entrada.ano_letivo) for fonte in resposta.fontes
    ):
        raise ValueError("Ciclo da orientação diverge da pergunta.")
    return resposta


def _limite_orientacao(entrada: PerguntaRAG) -> RespostaRAGV1 | None:
    if pergunta_individual(entrada.pergunta):
        texto = "Envie uma pergunta geral sem dados pessoais. Para consultar um pedido, use o protocolo."
    elif entrada.ano_letivo != ANO_LETIVO_ATIVO:
        texto = f"A orientação do MVP usa o ciclo {ANO_LETIVO_ATIVO}. A dúvida precisa de análise humana."
    else:
        return None
    return RespostaRAGV1(resultado="sem_evidencia", texto=texto, ano_letivo=entrada.ano_letivo,
                         fontes=[], requer_revisao=True)


def _exigir_cidadao(pessoa) -> None:
    if Perfil.CIDADAO not in pessoa.perfis:
        raise HTTPException(403, detail={
            "codigo": ErroCodigo.VALIDACAO_CONTRATO,
            "mensagem": "A orientação do assistente está disponível no perfil de cidadão.",
        })


def build_orientacao_router(conector: ConectorRAG) -> APIRouter:
    router = APIRouter(tags=["Assistente virtual"])
    portal_seduc = PortalSeduc()

    @router.post(ROTA_ORIENTACAO, response_model=RespostaRAGV1)
    async def orientar(entrada: PerguntaRAG, request: Request, pessoa=Depends(actor)):
        _exigir_cidadao(pessoa)
        limite = _limite_orientacao(entrada)
        if limite is not None:
            return limite
        config = request.app.state.settings
        if config.n8n_orientacao_url is None or config.n8n_chave_evento is None:
            raise _indisponivel("A orientação geral ainda não está configurada neste ambiente.")
        try:
            async with asyncio.timeout(PRAZO_N8N_S), httpx.AsyncClient(
                timeout=PRAZO_N8N_S, follow_redirects=False, trust_env=False,
            ) as cliente:
                retorno = await cliente.post(
                    str(config.n8n_orientacao_url), json=entrada.model_dump(mode="json"),
                    headers={"X-EduOrienta-Evento": config.n8n_chave_evento.get_secret_value()},
                )
                retorno.raise_for_status()
                return _resposta_conferida(retorno.json(), entrada)
        except (httpx.HTTPError, TimeoutError):
            raise _indisponivel("O serviço de orientação geral está indisponível. Tente novamente em instantes.") from None
        except ValueError:
            raise _indisponivel("A resposta do acervo não pôde ser conferida.") from None

    @router.post("/api/v1/assistente/editais", response_model=RespostaPortalSeducV1)
    async def consultar_editais(entrada: PerguntaPortalSeduc, pessoa=Depends(actor)):
        _exigir_cidadao(pessoa)
        if pergunta_individual(entrada.pergunta):
            raise HTTPException(422, detail={
                "codigo": ErroCodigo.VALIDACAO_CONTRATO,
                "mensagem": "Envie uma pergunta geral sobre editais, sem dados pessoais ou de protocolo.",
            })
        return await portal_seduc.consultar(entrada.pergunta)

    @router.post("/api/v1/interno/workflows/orientacoes", response_model=RespostaRAGV1,
                 dependencies=[Depends(conferir_servico)])
    def orientar_por_workflow(entrada: PerguntaRAG):
        limite = _limite_orientacao(entrada)
        if limite is not None:
            return limite
        try:
            com_prazo = getattr(conector, "responder_com_prazo", None)
            resposta = (com_prazo(entrada, monotonic() + PRAZO_ACERVO_S) if com_prazo is not None
                        else conector.responder(entrada))
            return _resposta_conferida(resposta, entrada)
        except (Recusa, TimeoutError, ValueError):
            raise _indisponivel("A consulta ao acervo não está disponível.") from None

    return router
