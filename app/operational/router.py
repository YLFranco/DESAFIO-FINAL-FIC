"""Rotas operacionais da API06, sem confiar em identidades da interface."""

from functools import partial
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, ValidationError
from starlette.concurrency import run_in_threadpool

from app.contracts.v1 import AnexoV1, SolicitacaoCriarV1, SolicitacaoV1
from app.contracts.v1.acompanhamento import ProtocoloCidadao
from app.contracts.v1.enums import FormatoEntrada, Perfil
from app.contracts.v1.base import Identificador, ModeloEstrito, Texto
from app.core.cadastro_origem import CABECALHO_ASSINATURA, CABECALHO_ORIGEM, origem_conferida
from app.persistence.models import Anexo
from app.persistence.repository import RepositorioOperacional
from . import auth
from .andamento import anexos_do_protocolo, consultar_andamento, projetar_pedido, resposta_liberada
from .dependencies import actor, database, recusar, token
from .files import LIMITE_BYTES, ArquivoInvalido, guardar_anexo
from .permissions import autorizar_solicitacao, listar_solicitacoes
from .router_workflow import registrar_atendimento_automatico, retomar_atendimento_automatico

router = APIRouter(prefix="/api/v1", tags=["Operacoes autenticadas"])


def agendamento_atendimento(request: Request, credencial: str, *, reenvio=False):
    if request.app.state.settings.n8n_chave_api is not None:
        registrar = retomar_atendimento_automatico if reenvio else registrar_atendimento_automatico
        return partial(registrar, credencial=credencial)
    return None


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    usuario_id: str = Field(min_length=1, max_length=128)
    senha: SecretStr


class CadastroCidadao(ModeloEstrito):
    usuario_id: Identificador
    nome: Texto
    senha: SecretStr = Field(min_length=12, max_length=1024)


class CadastroUsuario(CadastroCidadao):
    perfil: Literal[Perfil.CIDADAO, Perfil.REVISOR_INDIVIDUAL]
    estudante_maior_verificado: StrictBool = False


async def ler_corpo(request, limite):
    partes, total = [], 0
    async for parte in request.stream():
        total += len(parte)
        if total > limite:
            raise recusar(413, "O corpo da requisicao excede o limite permitido.")
        partes.append(parte)
    return b"".join(partes)


async def ler_json(request, contrato):
    if request.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise recusar(415, "Envie JSON com Content-Type application/json.")
    dados = await ler_corpo(request, 64 * 1024)
    try:
        return contrato.model_validate_json(dados)
    except (ValidationError, ValueError):
        raise recusar(422, "A entrada nao atende ao contrato da operacao.") from None


def identidade(pessoa):
    return dict(id=pessoa.id, nome=pessoa.nome, perfis=sorted(pessoa.perfis))


@router.post("/auth/login", openapi_extra={"requestBody": {"required": True, "content": {
    "application/json": {"schema": Login.model_json_schema()}}}})
async def login(request: Request, response: Response, db=Depends(database)):
    entrada = await ler_json(request, Login)
    senha = entrada.senha.get_secret_value()
    if not 1 <= len(senha) <= 1024:
        raise recusar(401, "Usuario ou senha invalidos.")
    valor, pessoa, expira = await run_in_threadpool(auth.entrar, db, entrada.usuario_id, senha,
                                                   request.client.host if request.client else "sem-origem")
    response.headers["Cache-Control"] = "no-store"
    return dict(access_token=valor, token_type="bearer", expira_em=expira, usuario=identidade(pessoa))


@router.get("/auth/me")
def minha_identidade(response: Response, pessoa=Depends(actor)):
    response.headers["Cache-Control"] = "no-store"
    return identidade(pessoa)


@router.post("/auth/cadastro-cidadao", status_code=201, openapi_extra={"requestBody": {
    "required": True, "content": {"application/json": {"schema": CadastroCidadao.model_json_schema()}},
}})
async def cadastrar_cidadao(request: Request, response: Response, db=Depends(database)):
    entrada = await ler_json(request, CadastroCidadao)
    chave = request.app.state.settings.cadastro_chave_origem
    origem = request.client.host if request.client else "sem-origem"
    if chave is not None:
        origem = origem_conferida(
            request.headers.get(CABECALHO_ORIGEM, ""),
            request.headers.get(CABECALHO_ASSINATURA, ""),
            chave.get_secret_value(),
        ) or origem
    pessoa = await run_in_threadpool(
        auth.cadastrar_cidadao, db, entrada.usuario_id, entrada.nome, entrada.senha.get_secret_value(), origem,
    )
    response.headers["Cache-Control"] = "no-store"
    return identidade(pessoa)


@router.post("/auth/logout", status_code=204)
def logout(request: Request, pessoa=Depends(actor), db=Depends(database)):
    auth.sair(db, token(request))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/usuarios", status_code=201, openapi_extra={"requestBody": {"required": True, "content": {
    "application/json": {"schema": CadastroUsuario.model_json_schema()}}}})
async def cadastrar_usuario(request: Request, response: Response, pessoa=Depends(actor), db=Depends(database)):
    if not pessoa.perfis.intersection(auth.PERFIL_QUE_CADASTRA.values()):
        raise recusar(403, "Seu perfil nao pode cadastrar usuarios.")
    entrada = await ler_json(request, CadastroUsuario)
    auth.autorizar_cadastro(pessoa, entrada.perfil)
    nova_conta = await run_in_threadpool(
        auth.cadastrar_usuario, db, token(request), entrada.usuario_id, entrada.nome, entrada.perfil,
        entrada.senha.get_secret_value(), estudante_maior_verificado=entrada.estudante_maior_verificado,
    )
    response.headers["Cache-Control"] = "no-store"
    return identidade(nova_conta)


@router.post("/solicitacoes", response_model=SolicitacaoV1, openapi_extra={"requestBody": {
    "required": True, "content": {"application/json": {"schema": SolicitacaoCriarV1.model_json_schema(
        ref_template="#/components/schemas/{model}")}}}})
async def criar_solicitacao(request: Request, response: Response, pessoa=Depends(actor), db=Depends(database)):
    entrada = await ler_json(request, SolicitacaoCriarV1)
    if Perfil.CIDADAO not in pessoa.perfis or entrada.solicitante_id != pessoa.id:
        raise recusar(403, "A solicitacao precisa ser registrada pela pessoa autenticada.")
    credencial = token(request)

    def autorizar_criacao(session, dados):
        atual = auth.autenticar_em_sessao(session, credencial)
        if Perfil.CIDADAO not in atual.perfis or dados.solicitante_id != atual.id:
            raise auth.AcessoRecusado("A solicitacao precisa ser registrada pela pessoa autenticada.", 403)

    repo = RepositorioOperacional(db, registrar_recebimentos=True, autorizar_criacao=autorizar_criacao,
                                  ao_criar_solicitacao=agendamento_atendimento(request, credencial))
    resultado = await run_in_threadpool(repo.criar_solicitacao, entrada)
    response.headers["Idempotency-Replayed"] = str(resultado.repetida).lower()
    response.headers["Cache-Control"] = "no-store"
    return resultado.dados


@router.get("/solicitacoes", response_model=list[SolicitacaoV1])
def minhas_solicitacoes(response: Response, como_cidadao: bool = False, pessoa=Depends(actor), db=Depends(database)):
    response.headers["Cache-Control"] = "no-store"
    repo = RepositorioOperacional(db)
    pedidos = [repo.obter_solicitacao(p) for p in listar_solicitacoes(db, pessoa, permitir_revisor=not como_cidadao)]
    if como_cidadao or Perfil.REVISOR_INDIVIDUAL not in pessoa.perfis:
        return [projetar_pedido(pedido) for pedido in pedidos]
    return pedidos


@router.get("/solicitacoes/{protocolo}", response_model=SolicitacaoV1)
def obter_solicitacao(protocolo: str, response: Response, pessoa=Depends(actor), db=Depends(database)):
    with db.session() as session:
        pedido = autorizar_solicitacao(session, pessoa, protocolo)
        resultado = RepositorioOperacional._solicitacao_contrato(pedido)
    response.headers["Cache-Control"] = "no-store"
    return resultado if Perfil.REVISOR_INDIVIDUAL in pessoa.perfis else projetar_pedido(resultado)


@router.get("/solicitacoes/{protocolo}/andamento", response_model=ProtocoloCidadao)
def obter_andamento(protocolo: str, response: Response, pessoa=Depends(actor), db=Depends(database)):
    with db.session() as session:
        pedido = autorizar_solicitacao(session, pessoa, protocolo, permitir_revisor=False)
        resultado = consultar_andamento(session, pedido)
    response.headers["Cache-Control"] = "no-store"
    return resultado


@router.get("/solicitacoes/{protocolo}/anexos", response_model=list[AnexoV1])
def listar_anexos(protocolo: str, response: Response, pessoa=Depends(actor), db=Depends(database)):
    with db.session() as session:
        autorizar_solicitacao(session, pessoa, protocolo)
        resultado = anexos_do_protocolo(session, protocolo)
    response.headers["Cache-Control"] = "no-store"
    return resultado


@router.post("/solicitacoes/{protocolo}/anexos", response_model=AnexoV1)
async def upload_anexo(
    protocolo: str, nome: str, formato: FormatoEntrada, request: Request, response: Response,
    x_content_sha256: str = Header(min_length=64, max_length=64),
    idempotency_key: Identificador = Header(),
    pessoa=Depends(actor), db=Depends(database),
):
    # Autoriza antes de receber o arquivo. O perfil gestor nao le anexos individuais.
    with db.session() as session:
        autorizar_solicitacao(session, pessoa, protocolo, escrita=True)
    dados = await ler_corpo(request, LIMITE_BYTES)
    credencial = token(request)
    item, repetida = await run_in_threadpool(guardar_anexo, db, request.app.state.private_files, pessoa, protocolo,
                                            nome, formato, dados, x_content_sha256, idempotency_key,
                                            ao_registrar=agendamento_atendimento(request, credencial),
                                            ao_reenviar=agendamento_atendimento(request, credencial, reenvio=True))
    response.headers["Idempotency-Replayed"] = str(repetida).lower()
    response.headers["Cache-Control"] = "no-store"
    return item


def _anexo_autorizado(db, pessoa, anexo_id):
    with db.session() as session:
        row = session.get(Anexo, anexo_id)
        if row is None:
            raise recusar(404, "Recurso nao encontrado para este usuario.")
        autorizar_solicitacao(session, pessoa, row.protocolo)
        return AnexoV1.model_validate(row.payload)


@router.get("/anexos/{anexo_id}", response_model=AnexoV1)
def obter_anexo(anexo_id: str, response: Response, pessoa=Depends(actor), db=Depends(database)):
    response.headers["Cache-Control"] = "no-store"
    return _anexo_autorizado(db, pessoa, anexo_id)


@router.get("/anexos/{anexo_id}/conteudo")
def baixar_anexo(anexo_id: str, request: Request, pessoa=Depends(actor), db=Depends(database)):
    anexo = _anexo_autorizado(db, pessoa, anexo_id)
    dados = request.app.state.private_files.ler(anexo)
    return Response(dados, media_type="application/octet-stream", headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(anexo.nome_original, safe=""),
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Content-SHA256": anexo.sha256,
    })


@router.get("/solicitacoes/{protocolo}/resposta")
def obter_resposta(protocolo: str, response: Response, pessoa=Depends(actor), db=Depends(database)):
    if Perfil.CIDADAO not in pessoa.perfis:
        raise recusar(403, "Esta consulta e destinada ao titular ou representante verificado.")
    with db.session() as session:
        pedido = autorizar_solicitacao(session, pessoa, protocolo, permitir_revisor=False)
        resposta = resposta_liberada(session, pedido)
        if resposta is None:
            raise recusar(404, "Nao ha resposta liberada para este protocolo.")
    response.headers["Cache-Control"] = "no-store"
    return resposta
