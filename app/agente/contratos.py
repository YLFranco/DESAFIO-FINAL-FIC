"""Entradas e saídas das ferramentas. Não integram os contratos públicos v1.

Nenhuma entrada aceita identidade, perfil, titular ou token: campos extras são
recusados e a identidade vem da sessão conferida no servidor.
"""

from typing import Annotated, Literal, Protocol, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from app.contracts.v1.base import (
    AnoLetivo, Contagem, DataHora, Identificador, ModeloEstrito, Protocolo, Texto, Versao,
)
from app.contracts.v1.enums import Categoria, EstadoCampo, FormatoEntrada, Situacao
from app.contracts.v1.models import DetalheErroV1, ErroV1, ExtracaoV1, IndicadoresV1, RecorteV1, RespostaRAGV1


class EntradaSolicitacao(ModeloEstrito):
    protocolo: Protocolo


class ResumoSolicitacao(ModeloEstrito):
    """Projeção mínima: sem mensagem, titular, solicitante, versão ou chave de reenvio."""

    protocolo: Protocolo
    categoria: Categoria
    ano_letivo: AnoLetivo | None
    situacao: Situacao
    criada_em: DataHora
    atualizada_em: DataHora


class EntradaAnexo(ModeloEstrito):
    anexo_id: Identificador


class ResumoCampo(ModeloEstrito):
    campo: Texto
    estados: dict[EstadoCampo, Contagem]


class ResultadoValidacao(ModeloEstrito):
    """Diagnóstico da DAT01 sem os valores lidos, que são dados particulares."""

    anexo_id: Identificador
    protocolo: Protocolo
    formato: FormatoEntrada
    estado: Literal["concluida", "parcial", "falha"]
    registros: Contagem
    campos: list[ResumoCampo]
    diagnosticos: list[DetalheErroV1]
    alertas: list[Texto]
    requer_revisao: bool


class EntradaIndicadores(RecorteV1):
    """Mesmo recorte e invariantes da API09; filtros omitidos equivalem a null."""

    categoria: Categoria | None = None
    situacao: Situacao | None = None


class PerguntaRAG(ModeloEstrito):
    """Pergunta de orientação geral. Não leva protocolo, anexo nem identidade."""

    pergunta: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=2000)]
    categoria: Categoria
    ano_letivo: AnoLetivo | None


class ConectorRAG(Protocol):
    """Ponto de conexão da IA05 (#16)."""

    def responder(self, pergunta: PerguntaRAG) -> RespostaRAGV1: ...


LIMITE_ANEXOS_ATENDIMENTO = 8


# Estes dois modelos também aparecem no OpenAPI da IA07. Um docstring mudaria o contrato exportado.
class AtendimentoRegistrado(ModeloEstrito):
    # Versão de um pedido já registrado. Não leva decisão, texto da minuta nem identidade.
    protocolo: Protocolo
    versao_solicitacao: Versao
    chave_idempotencia: Identificador
    anexos: list[Identificador] = Field(default_factory=list, max_length=LIMITE_ANEXOS_ATENDIMENTO)
    pergunta_geral: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1,
                                                     max_length=2000)] | None = None

    @model_validator(mode="after")
    def conferir_caminho(self) -> Self:
        if len(set(self.anexos)) != len(self.anexos) or bool(self.anexos) == bool(self.pergunta_geral):
            raise ValueError("Informe anexos distintos ou uma pergunta geral para o atendimento.")
        return self


class AtendimentoEncaminhado(ModeloEstrito):
    # Recibo da minuta que aguarda decisão humana.
    protocolo: Protocolo
    minuta_id: Identificador
    versao_minuta: Versao
    repetida: bool


class RespostaFerramenta(ModeloEstrito):
    """Envelope único. `status` segue os códigos HTTP das rotas equivalentes."""

    ferramenta: Texto | None = Field(description="null quando o nome pedido não existe.")
    status: int
    dados: (ResumoSolicitacao | ResultadoValidacao | ExtracaoV1 | IndicadoresV1 | RespostaRAGV1
            | AtendimentoEncaminhado | None) = None
    erro: ErroV1 | None = None
    correlacao_id: UUID

    @model_validator(mode="after")
    def conferir_resultado(self) -> Self:
        if (self.dados is None) == (self.erro is None) or (self.status == 200) != (self.erro is None):
            raise ValueError("resposta exige dados com status 200 ou erro com outro status")
        return self
