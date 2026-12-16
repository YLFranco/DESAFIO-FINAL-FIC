"""Orçamento por execução, com repetição apenas para timeout de leitura."""

from subprocess import TimeoutExpired
from time import monotonic

from app.persistence.database import DatabaseBusy


class LimiteWorkflow(RuntimeError):
    pass


class IntegracaoPendente(RuntimeError):
    pass


class Orcamento:
    def __init__(self, settings, *, relogio=monotonic):
        self._relogio = relogio
        self._fim = relogio() + settings.workflow_duracao_s
        self._max_chamadas = settings.workflow_chamadas
        self._max_tentativas = settings.workflow_tentativas
        self._timeout = settings.workflow_timeout_s
        self.chamadas = 0

    def restante(self):
        segundos = self._fim - self._relogio()
        if segundos <= 0:
            raise LimiteWorkflow("Duração do workflow atingida.")
        return segundos

    def chamar(self, operacao):
        """O conector recebe o timeout e deve respeitá-lo. Cada tentativa conta."""
        for tentativa in range(1, self._max_tentativas + 1):
            restante = self.restante()
            if self.chamadas >= self._max_chamadas:
                raise LimiteWorkflow("Limite de chamadas atingido.")
            self.chamadas += 1
            try:
                valor = operacao(min(restante, self._timeout))
            except (TimeoutExpired, TimeoutError, DatabaseBusy):
                if tentativa == self._max_tentativas:
                    raise LimiteWorkflow("Tentativas transitórias esgotadas.") from None
            else:
                self.restante()
                return valor, tentativa
        raise AssertionError("Configuração de tentativas inválida.")
