"""Limites compartilhados pelas chamadas de uma execução do atendente."""

from dataclasses import dataclass
from os import getenv
from time import monotonic
from typing import Annotated, Literal

from pydantic import Field

from app.contracts.v1.base import ModeloEstrito


class LimitesWorkflow(ModeloEstrito):
    chamadas: Annotated[int, Field(strict=True, ge=1, le=100)] = 24
    duracao_s: Annotated[float, Field(strict=True, gt=0, le=600)] = 240.0
    tentativas: Annotated[int, Field(strict=True, ge=1, le=5)] = 2

    @classmethod
    def do_ambiente(cls):
        return cls(chamadas=int(getenv("EDUORIENTA_WORKFLOW_CHAMADAS", "24")),
                   duracao_s=float(getenv("EDUORIENTA_WORKFLOW_DURACAO_S", "240")),
                   tentativas=int(getenv("EDUORIENTA_WORKFLOW_TENTATIVAS", "2")))


class LimiteWorkflow(RuntimeError):
    pass


class FalhaTransitoria(RuntimeError):
    def __init__(self, codigo: Literal["banco_ocupado", "timeout", "limite_provedor"]):
        if codigo not in {"banco_ocupado", "timeout", "limite_provedor"}:
            raise ValueError("Código de repetição não reconhecido.")
        self.codigo = codigo
        super().__init__(codigo)


@dataclass(frozen=True)
class TentativaWorkflow:
    ferramenta: str
    chamada: int
    tentativa: int
    duracao_ms: int
    resultado: Literal["concluida", "falha"]
    erro: str | None = None


class OrcamentoWorkflow:
    def __init__(self, limites: LimitesWorkflow, *, observar, relogio=monotonic):
        self.limites = limites
        self.observar = observar
        self.relogio = relogio
        self.inicio = relogio()
        self.chamadas = 0

    def tempo_restante(self) -> float:
        restante = self.limites.duracao_s - (self.relogio() - self.inicio)
        if restante <= 0:
            raise LimiteWorkflow("prazo_excedido")
        return restante

    def chamar(self, ferramenta, operacao, *, idempotente=False):
        for tentativa in range(1, self.limites.tentativas + 1):
            restante = self.tempo_restante()
            if self.chamadas >= self.limites.chamadas:
                raise LimiteWorkflow("chamadas_excedidas")
            self.chamadas += 1
            inicio = self.relogio()
            try:
                valor = operacao(restante)
                self.tempo_restante()
            except FalhaTransitoria as erro:
                self._medir(ferramenta, tentativa, inicio, "falha", erro.codigo, None)
                if not idempotente or tentativa == self.limites.tentativas:
                    raise
            except LimiteWorkflow:
                self._medir(ferramenta, tentativa, inicio, "falha", "prazo_excedido", None)
                raise
            except Exception:
                self._medir(ferramenta, tentativa, inicio, "falha", "falha_permanente", None)
                raise
            else:
                self._medir(ferramenta, tentativa, inicio, "concluida", None, valor)
                return valor

    def _medir(self, ferramenta, tentativa, inicio, resultado, erro, valor):
        medicao = TentativaWorkflow(ferramenta, self.chamadas, tentativa,
                                   int((self.relogio() - inicio) * 1000), resultado, erro)
        self.observar(medicao, valor)
