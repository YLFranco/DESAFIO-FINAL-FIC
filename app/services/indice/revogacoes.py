"""Registro persistente de retiradas, consultado em toda busca e toda indexação.

Fica ao lado do Chroma, e não dentro dele, para sobreviver à reconstrução. Só acrescenta
eventos: restaurar não apaga o histórico da retirada.
"""

import fcntl
import json
import os
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, TypeAdapter, ValidationError

from app.contracts.v1.base import Identificador, Texto
from app.services.documentos.modelos import ModeloInterno

from .modelos import ErroAutorizacao


class Evento(ModeloInterno):
    fonte_id: Identificador
    acao: Literal["revogada", "restaurada"]
    responsavel: Texto
    justificativa: Texto
    em: AwareDatetime


_EVENTOS = TypeAdapter(list[Evento])


@contextmanager
def trava(caminho: Path, *, aguardar: bool):
    """Exclusão mútua entre processos do mesmo host, liberada mesmo se o processo cair."""
    with caminho.open("a") as arquivo:
        fcntl.flock(arquivo, fcntl.LOCK_EX | (0 if aguardar else fcntl.LOCK_NB))
        yield


class Revogacoes:
    def __init__(self, pasta: Path):
        self.caminho = pasta / "revogacoes.json"

    def eventos(self) -> list[Evento]:
        try:
            return _EVENTOS.validate_json(self.caminho.read_bytes())
        except FileNotFoundError:
            return []
        except (OSError, ValidationError):
            raise ErroAutorizacao("Registro de revogações ilegível; busca e indexação bloqueadas.") from None

    def ativas(self) -> set[str]:
        return {i for i, acao in {e.fonte_id: e.acao for e in self.eventos()}.items() if acao == "revogada"}

    def registrar(self, fonte_id, acao, responsavel, justificativa) -> bool:
        """Grava a decisão de forma atômica. Devolve False quando o estado já era esse."""
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,127}", fonte_id):
            raise ValueError("Identificador de fonte inválido.")
        evento = Evento(fonte_id=fonte_id, acao=acao, responsavel=responsavel, justificativa=justificativa,
                        em=datetime.now().astimezone())
        with trava(self.caminho.with_suffix(".lock"), aguardar=True):
            if (fonte_id in self.ativas()) == (acao == "revogada"):
                return False
            dados = _EVENTOS.dump_python([*self.eventos(), evento], mode="json")
            temporario = self.caminho.with_suffix(".tmp")
            with temporario.open("w", encoding="utf-8") as f:
                json.dump(dados, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            temporario.replace(self.caminho)
        return True
