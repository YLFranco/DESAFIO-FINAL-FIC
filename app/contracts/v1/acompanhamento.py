"""Projeção de acompanhamento que pode ser entregue ao cidadão."""

from typing import Literal, Self

from pydantic import model_validator

from .base import DataHora, Identificador, ModeloEstrito, Texto
from .enums import Situacao
from .models import AnexoV1, RespostaPublicaV1, SolicitacaoV1


class EventoCidadao(ModeloEstrito):
    instante: DataHora
    descricao: Texto
    referencia: Identificador | None = None


class PendenciaCidadao(ModeloEstrito):
    id: Identificador
    descricao: Texto
    anexo_id: Identificador | None = None
    situacao: Literal["aberta", "complemento_enviado", "resolvida"]


class ProtocoloCidadao(ModeloEstrito):
    solicitacao: SolicitacaoV1
    anexos: list[AnexoV1]
    historico: list[EventoCidadao]
    pendencias: list[PendenciaCidadao]
    resposta: RespostaPublicaV1 | None = None

    @model_validator(mode="after")
    def conferir_vinculos(self) -> Self:
        protocolo = self.solicitacao.protocolo
        if any(anexo.protocolo != protocolo for anexo in self.anexos):
            raise ValueError("anexo de outro protocolo")
        if self.resposta is not None and self.resposta.protocolo != protocolo:
            raise ValueError("resposta de outro protocolo")
        instantes = [evento.instante for evento in self.historico]
        if instantes != sorted(instantes):
            raise ValueError("histórico fora de ordem")
        return self

    @property
    def protocolo(self) -> str:
        return self.solicitacao.protocolo

    @property
    def aceita_complemento(self) -> bool:
        return (self.solicitacao.situacao == Situacao.AGUARDANDO_COMPLEMENTACAO
                and any(item.situacao == "aberta" for item in self.pendencias))

    @property
    def resposta_liberada(self) -> RespostaPublicaV1 | None:
        if self.resposta is not None and self.resposta.situacao == Situacao.RESPONDIDA:
            return self.resposta
        return None
