"""Registro persistente de retiradas, consultado em toda busca e toda indexação.

Fica ao lado do Chroma, e não dentro dele, para sobreviver à reconstrução. Só acrescenta
eventos: restaurar não apaga o histórico da retirada.
"""

import fcntl
import hashlib
import json
import os
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, ValidationError

from app.contracts.v1.base import Identificador, Texto
from app.services.documentos.modelos import ModeloInterno

from .modelos import ErroAutorizacao


class Evento(ModeloInterno):
    fonte_id: Identificador
    acao: Literal["revogada", "restaurada"]
    responsavel: Texto
    justificativa: Texto
    em: AwareDatetime


class MarcoRevogacoes(ModeloInterno):
    registro_id: UUID
    total: int
    sha256: str


class RegistroRevogacoes(ModeloInterno):
    id: UUID
    eventos: list[Evento]

    def ativas(self) -> set[str]:
        return {i for i, acao in {e.fonte_id: e.acao for e in self.eventos}.items() if acao == "revogada"}

    def marco(self, total=None) -> MarcoRevogacoes:
        total = len(self.eventos) if total is None else total
        eventos = [e.model_dump(mode="json") for e in self.eventos[:total]]
        digest = hashlib.sha256(json.dumps(eventos, sort_keys=True).encode()).hexdigest()
        return MarcoRevogacoes(registro_id=self.id, total=total, sha256=digest)

    def conferir(self, marco: MarcoRevogacoes):
        if (marco.registro_id != self.id or not 0 <= marco.total <= len(self.eventos)
                or self.marco(marco.total) != marco):
            raise ErroAutorizacao("Registro de revogações incompatível com o índice; confira o backup.")


@contextmanager
def trava(caminho: Path, *, aguardar: bool):
    """Exclusão mútua entre processos do mesmo host, liberada mesmo se o processo cair."""
    with caminho.open("a") as arquivo:
        fcntl.flock(arquivo, fcntl.LOCK_EX | (0 if aguardar else fcntl.LOCK_NB))
        yield


def gravar_json_atomico(caminho: Path, dados: str):
    """Escreve o arquivo completo antes de tornar a nova versão visível."""
    temporario = caminho.with_suffix(".tmp")
    diretorio = os.open(caminho.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with temporario.open("w", encoding="utf-8") as arquivo:
            arquivo.write(dados + "\n")
            arquivo.flush()
            os.fsync(arquivo.fileno())
        temporario.replace(caminho)
        os.fsync(diretorio)
    except BaseException:
        temporario.unlink(missing_ok=True)
        raise
    finally:
        os.close(diretorio)


class Revogacoes:
    def __init__(self, pasta: Path):
        self.caminho = pasta / "revogacoes.json"

    def travada(self):
        return trava(self.caminho.with_suffix(".lock"), aguardar=True)

    def iniciar(self) -> RegistroRevogacoes:
        """Cria um registro vazio sob a trava, para um índice sem dados anteriores."""
        registro = RegistroRevogacoes(id=uuid4(), eventos=[])
        gravar_json_atomico(self.caminho, registro.model_dump_json(indent=2))
        return registro

    def ler(self) -> RegistroRevogacoes:
        try:
            return RegistroRevogacoes.model_validate_json(self.caminho.read_bytes())
        except (OSError, ValidationError):
            raise ErroAutorizacao("Registro de revogações ausente ou ilegível; operação bloqueada.") from None

    def eventos(self) -> list[Evento]:
        return self.ler().eventos

    def ativas(self) -> set[str]:
        return self.ler().ativas()

    def registrar(self, registro, fonte_id, acao, responsavel, justificativa) -> bool:
        """Acrescenta o evento enquanto o chamador mantém a trava do registro."""
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,127}", fonte_id):
            raise ValueError("Identificador de fonte inválido.")
        evento = Evento(fonte_id=fonte_id, acao=acao, responsavel=responsavel, justificativa=justificativa,
                        em=datetime.now().astimezone())
        if (fonte_id in registro.ativas()) == (acao == "revogada"):
            return False
        registro.eventos.append(evento)
        gravar_json_atomico(self.caminho, registro.model_dump_json(indent=2))
        return True
