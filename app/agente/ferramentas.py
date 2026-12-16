"""Ferramentas permitidas ao agente coordenador (#17).

O agente escolhe só o nome e os argumentos. O servidor monta o Contexto com a
credencial da sessão, que é conferida a cada chamada. Autorização, cálculos e
estados continuam nos serviços existentes. Só o encaminhamento grava, pela
operação montada no servidor, e termina em uma minuta que aguarda revisão humana.
"""

from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from pathlib import Path
import re
from time import monotonic
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.contracts.v1.enums import ErroCodigo, EstadoFonte, FormatoEntrada, Perfil, Situacao
from app.contracts.v1.models import AnexoV1, ErroV1, ExtracaoV1, IndicadoresV1, RecorteV1, RespostaRAGV1
from app.core.errors import validation_details
from app.indicators.engine import HistoricoInsuficiente
from app.indicators.sqlite import ler_painel
from app.operational.auth import AcessoRecusado, Actor, autenticar_em_sessao, autenticar_referencia_em_sessao
from app.operational.files import ArquivoInvalido, ArquivosPrivados
from app.operational.limites_workflow import FalhaTransitoria, LimiteWorkflow
from app.operational.permissions import autorizar_solicitacao
from app.persistence.database import Database, DatabaseBusy, DatabaseError
from app.persistence.models import Anexo
from app.persistence.repository import ConflitoPersistencia, PermissaoPersistencia, RepositorioOperacional
from app.services.documentos.adaptadores import adaptar_anexo
from app.services.documentos.pdf import FORMATOS_PDF, extrair_anexo
from app.services.estruturados import extrair_entrada
from app.services.estruturados.normalizacao import ALIASES

from .contratos import (
    AtendimentoEncaminhado, AtendimentoRegistrado, ConectorRAG, EntradaAnexo, EntradaIndicadores, EntradaSolicitacao, PerguntaRAG,
    RespostaFerramenta, ResultadoValidacao, ResumoCampo, ResumoSolicitacao,
)

logger = logging.getLogger(__name__)

# Etapas internas da revisão: o cidadão vê "em revisão" até a liberação
# (RN-G-06), como na UI03. Só o revisor individual recebe a situação exata.
ETAPAS_INTERNAS = frozenset({Situacao.APROVADA, Situacao.REPROVADA, Situacao.EM_CORRECAO})


@dataclass(frozen=True)
class Contexto:
    """Montado pelo servidor, nunca a partir de argumentos ou texto do agente."""

    database: Database
    arquivos: ArquivosPrivados
    credencial: str | None = field(repr=False)
    rag: ConectorRAG | None = None
    correlacao_id: UUID = field(default_factory=uuid4)
    extrair_docx: Callable[[Path, AnexoV1], ExtracaoV1] | None = None
    extrair_audio: Callable[[Path, AnexoV1], ExtracaoV1] | None = None
    prazo: float | None = None
    encaminhar: Callable[["Contexto", AtendimentoRegistrado], AtendimentoEncaminhado] | None = None
    referencia_sessao: str | None = field(default=None, repr=False)

    def autenticar_em(self, session) -> Actor:
        if self.referencia_sessao is not None:
            return autenticar_referencia_em_sessao(session, self.referencia_sessao)
        return autenticar_em_sessao(session, self.credencial)

    def autenticar(self) -> Actor:
        with self.database.session() as session:
            return self.autenticar_em(session)


class Recusa(Exception):
    def __init__(self, status, codigo, mensagem, detalhes=()):
        super().__init__(mensagem)
        self.status, self.codigo, self.mensagem, self.detalhes = status, codigo, mensagem, list(detalhes)


def consultar_solicitacao(contexto: Contexto, pessoa: Actor, entrada: EntradaSolicitacao) -> ResumoSolicitacao:
    with contexto.database.session() as session:
        pedido = RepositorioOperacional._solicitacao_contrato(
            autorizar_solicitacao(session, pessoa, entrada.protocolo))
    situacao = pedido.situacao
    if Perfil.REVISOR_INDIVIDUAL not in pessoa.perfis and situacao in ETAPAS_INTERNAS:
        situacao = Situacao.AGUARDANDO_REVISAO
    return ResumoSolicitacao(protocolo=pedido.protocolo, categoria=pedido.categoria, ano_letivo=pedido.ano_letivo,
                             situacao=situacao, criada_em=pedido.criada_em, atualizada_em=pedido.atualizada_em)


def _sem_nome_da_aba(detalhe):
    # O título da aba é texto livre do arquivo: pode ter dado pessoal ou instrução.
    local = ["(nome omitido)" if i and detalhe.local[i - 1] == "aba" else parte
             for i, parte in enumerate(detalhe.local)]
    return detalhe.model_copy(update={"local": local})


def _ler_anexo(contexto: Contexto, pessoa: Actor, entrada: EntradaAnexo) -> tuple[Path, AnexoV1]:
    with contexto.database.session() as session:
        row = session.get(Anexo, entrada.anexo_id)
        # Anexo inexistente e anexo de outra pessoa têm a mesma resposta.
        autorizar_solicitacao(session, pessoa, row.protocolo if row is not None else "")
        anexo = AnexoV1.model_validate(row.payload)
    contexto.arquivos.ler(anexo)  # API06: recusa link, original ausente ou bytes divergentes.
    return contexto.arquivos.caminho_anexo(anexo.id), anexo


def extrair_entrada_autorizada(contexto: Contexto, pessoa: Actor, entrada: EntradaAnexo) -> ExtracaoV1:
    caminho, anexo = _ler_anexo(contexto, pessoa, entrada)
    if anexo.formato in FORMATOS_PDF:
        return adaptar_anexo(extrair_anexo(caminho, anexo, prazo=contexto.prazo), anexo)
    conectores = {FormatoEntrada.DOCX: contexto.extrair_docx, FormatoEntrada.AUDIO: contexto.extrair_audio}
    if anexo.formato not in conectores:
        return extrair_entrada(caminho, anexo)
    conector = conectores[anexo.formato]
    if conector is None:
        raise Recusa(503, ErroCodigo.EXTRACAO_INCOMPLETA, "O extrator deste formato ainda não está disponível.")
    resultado = ExtracaoV1.model_validate(conector(caminho, anexo).model_dump())
    if (resultado.anexo_id, resultado.formato) != (anexo.id, anexo.formato):
        raise Recusa(503, ErroCodigo.EXTRACAO_INCOMPLETA, "A origem do resultado da extração não confere.")
    return resultado


def validar_entrada(contexto: Contexto, pessoa: Actor, entrada: EntradaAnexo) -> ResultadoValidacao:
    caminho, anexo = _ler_anexo(contexto, pessoa, entrada)
    extracao = extrair_entrada(caminho, anexo)
    diagnosticos = extracao.erro.detalhes if extracao.erro else []
    if any(d.tipo == "formato_nao_suportado" for d in diagnosticos):
        raise Recusa(422, ErroCodigo.VALIDACAO_CONTRATO,
                     "Esta ferramenta valida texto, JSON, CSV e XLSX. Outros formatos dependem da extração.")
    registros, campos = set(), defaultdict(Counter)
    for campo in extracao.campos:
        partes = re.fullmatch(r"(r[0-9]{6,})_(.+)", campo.nome)
        if partes:
            registros.add(partes[1])
            campos[partes[2] if partes[2] in ALIASES else "outros"][campo.estado] += 1
    return ResultadoValidacao(
        anexo_id=anexo.id, protocolo=anexo.protocolo, formato=anexo.formato, estado=extracao.estado,
        registros=len(registros), campos=[ResumoCampo(campo=c, estados=dict(e)) for c, e in campos.items()],
        diagnosticos=[_sem_nome_da_aba(d) for d in diagnosticos], alertas=extracao.alertas,
        requer_revisao=extracao.estado != "concluida")


def consultar_indicadores(contexto: Contexto, pessoa: Actor, entrada: EntradaIndicadores):
    recorte = RecorteV1.model_validate(entrada.model_dump())
    return ler_painel(contexto.database, pessoa, recorte, gerados_em=datetime.now(timezone.utc)).indicadores()


def consultar_rag(contexto: Contexto, pessoa: Actor, entrada: PerguntaRAG) -> RespostaRAGV1:
    if contexto.rag is None:
        raise Recusa(503, ErroCodigo.FONTE_INDISPONIVEL, "A consulta ao acervo ainda não está disponível.")
    # O conector recebe só a pergunta: identidade e dados do protocolo ficam de fora.
    com_prazo = getattr(contexto.rag, "responder_com_prazo", None)
    if contexto.prazo is not None and com_prazo is not None:
        resposta = com_prazo(entrada, contexto.prazo)
    else:
        resposta = contexto.rag.responder(entrada)
    resposta = RespostaRAGV1.model_validate(
        resposta.model_dump() if isinstance(resposta, RespostaRAGV1) else resposta)
    # RespostaRAGV1 admite fonte não aprovada em conflitos; o texto pode reproduzi-la.
    if any(fonte.estado != EstadoFonte.APROVADO for fonte in resposta.fontes):
        raise Recusa(503, ErroCodigo.FONTE_INDISPONIVEL, "A resposta citou fonte não autorizada e foi recusada.")
    return resposta


def encaminhar_atendimento(contexto: Contexto, pessoa: Actor, entrada: AtendimentoRegistrado) -> AtendimentoEncaminhado:
    if contexto.encaminhar is None:
        raise Recusa(503, ErroCodigo.ERRO_INTERNO, "O encaminhamento à revisão ainda não está disponível.")
    with contexto.database.session() as session:
        autorizar_solicitacao(session, pessoa, entrada.protocolo)
    recibo = AtendimentoEncaminhado.model_validate(contexto.encaminhar(contexto, entrada).model_dump())
    if recibo.protocolo != entrada.protocolo:
        raise Recusa(503, ErroCodigo.ERRO_INTERNO, "O recibo do encaminhamento não confere com o pedido.")
    return recibo


@dataclass(frozen=True)
class Ferramenta:
    descricao: str
    entrada: type
    saida: type
    perfis: frozenset[Perfil]
    funcao: Callable


FERRAMENTAS = {
    "consulta_solicitacao": Ferramenta(
        "Consulta serviço, ciclo e situação de um protocolo que a pessoa da sessão pode acessar.",
        EntradaSolicitacao, ResumoSolicitacao, frozenset({Perfil.CIDADAO, Perfil.REVISOR_INDIVIDUAL}),
        consultar_solicitacao),
    "validacao": Ferramenta(
        "Confere a estrutura de um anexo de texto, JSON, CSV ou XLSX, sem devolver os valores lidos.",
        EntradaAnexo, ResultadoValidacao, frozenset({Perfil.CIDADAO, Perfil.REVISOR_INDIVIDUAL}),
        validar_entrada),
    "extracao": Ferramenta(
        "Extrai um anexo do pedido que a pessoa da sessão pode acessar e mantém sua origem privada.",
        EntradaAnexo, ExtracaoV1, frozenset({Perfil.CIDADAO, Perfil.REVISOR_INDIVIDUAL}),
        extrair_entrada_autorizada),
    "indicadores": Ferramenta(
        "Lê os indicadores agregados que o código calculou para um período e um corte.",
        EntradaIndicadores, IndicadoresV1, frozenset({Perfil.GESTOR}), consultar_indicadores),
    "rag": Ferramenta(
        "Orientação geral com fontes do acervo autorizado. Não decide pedidos individuais.",
        PerguntaRAG, RespostaRAGV1, frozenset(Perfil), consultar_rag),
    "encaminhamento": Ferramenta(
        "Prepara a minuta de uma versão registrada e a envia à fila de revisão humana. Não aprova nem libera.",
        AtendimentoRegistrado, AtendimentoEncaminhado, frozenset({Perfil.CIDADAO, Perfil.REVISOR_INDIVIDUAL}),
        encaminhar_atendimento),
}


def _detalhes_da_entrada(erro, contrato):
    """Mantém só nomes do contrato: um nome extra é texto livre de quem chamou."""
    return [dict(detalhe, local=[parte if parte in contrato.model_fields else "(campo desconhecido)"
                                 for parte in detalhe["local"]])
            for detalhe in validation_details(erro)]


def _despachar(nome, argumentos, contexto):
    pessoa = contexto.autenticar()
    if nome is None:
        raise Recusa(404, ErroCodigo.ROTA_NAO_ENCONTRADA, "Ferramenta não disponível para o agente.")
    ferramenta = FERRAMENTAS[nome]
    if not ferramenta.perfis & pessoa.perfis:
        raise Recusa(403, ErroCodigo.VALIDACAO_CONTRATO, "Perfil sem acesso a esta ferramenta.")
    try:
        entrada = ferramenta.entrada.model_validate(argumentos)
    except ValidationError as erro:
        raise Recusa(422, ErroCodigo.VALIDACAO_CONTRATO, "A entrada não atende ao contrato da ferramenta.",
                     _detalhes_da_entrada(erro, ferramenta.entrada)) from None
    return ferramenta.funcao(contexto, pessoa, entrada)


def executar(nome: str, argumentos: dict, contexto: Contexto) -> RespostaFerramenta:
    """Única entrada do agente. Falhas viram ErroV1, sem exceção nem dado interno."""
    conhecida = nome if isinstance(nome, str) and nome in FERRAMENTAS else None
    detalhes = []
    try:
        if contexto.prazo is not None and monotonic() >= contexto.prazo:
            raise TimeoutError()
        return RespostaFerramenta(ferramenta=conhecida, status=200, correlacao_id=contexto.correlacao_id,
                                  dados=_despachar(conhecida, argumentos, contexto))
    except Recusa as erro:
        status, codigo, mensagem, detalhes = erro.status, erro.codigo, erro.mensagem, erro.detalhes
    except AcessoRecusado as erro:
        status, codigo, mensagem = erro.status, ErroCodigo.VALIDACAO_CONTRATO, str(erro)
    except PermissaoPersistencia:
        status, codigo, mensagem = 403, ErroCodigo.VALIDACAO_CONTRATO, "Perfil sem acesso a esta ferramenta."
    except ConflitoPersistencia:
        status, codigo = 409, ErroCodigo.VERSAO_DIVERGENTE
        mensagem = "A versão ou a situação do pedido mudou. Consulte o pedido antes de encaminhar."
    except ArquivoInvalido as erro:
        status, codigo, mensagem = 422, ErroCodigo.ARQUIVO_INVALIDO, str(erro)
    except HistoricoInsuficiente as erro:
        status, codigo = 409, ErroCodigo.EXTRACAO_INCOMPLETA
        mensagem = "Indicadores não calculados: " + erro.codigo
    except TimeoutError:
        status, codigo, mensagem = 503, ErroCodigo.ERRO_INTERNO, "Prazo da ferramenta excedido."
        detalhes = [{"local": ["workflow"], "tipo": "prazo_excedido", "mensagem": mensagem}]
    except FalhaTransitoria as erro:
        status, codigo, mensagem = 503, ErroCodigo.ERRO_INTERNO, "Atendimento interrompido durante o processamento."
        detalhes = [{"local": ["workflow"], "tipo": erro.codigo, "mensagem": mensagem}]
    except LimiteWorkflow:
        status, codigo, mensagem = 503, ErroCodigo.ERRO_INTERNO, "Atendimento interrompido durante o processamento."
    except DatabaseBusy:
        status, codigo, mensagem = 503, ErroCodigo.ERRO_INTERNO, "O serviço operacional está ocupado."
        detalhes = [{"local": ["banco"], "tipo": "banco_ocupado", "mensagem": "A operação pode ser repetida."}]
    except DatabaseError:
        status, codigo, mensagem = 503, ErroCodigo.ERRO_INTERNO, "O serviço operacional não está disponível."
    except Exception as erro:
        # Só o tipo: mensagem e traceback podem conter dados particulares.
        logger.error("Falha na ferramenta %s (%s), correlação %s", conhecida, type(erro).__name__,
                     contexto.correlacao_id)
        status, codigo, mensagem = 500, ErroCodigo.ERRO_INTERNO, "Falha interna da aplicação."
    return RespostaFerramenta(ferramenta=conhecida, status=status, correlacao_id=contexto.correlacao_id,
                              erro=ErroV1(codigo=codigo, mensagem=mensagem, detalhes=detalhes,
                                          correlacao_id=contexto.correlacao_id))
