"""Provedores de embedding reaproveitados do desafio de IA Generativa (RF17)."""

import hashlib
import json
import math
import os
import re
import time
import unicodedata
import weakref
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass

import httpx

from .modelos import ErroIndice

ENDPOINT = "https://api.openai.com/v1/embeddings"
LIMITE_ENVIO_S = 5.0  # A autorização fica retida durante a escrita do corpo; um envio parado não pode segurá-la.


@dataclass
class UsoEmbeddings:
    modelo: str | None = None
    tokens: int | None = None


_uso_atual: ContextVar[UsoEmbeddings | None] = ContextVar("uso_embeddings", default=None)


@contextmanager
def observar_embeddings():
    """Isola a medição de cada tentativa, mesmo quando o provedor é compartilhado."""
    uso = UsoEmbeddings()
    anterior = _uso_atual.set(uso)
    try:
        yield uso
    finally:
        _uso_atual.reset(anterior)


def _registrar_modelo(modelo):
    uso = _uso_atual.get()
    if uso is not None:
        uso.modelo = modelo


class ErroEmbedding(ErroIndice):
    """Falha ao gerar vetores, sem expor credencial nem corpo da resposta."""


def _normalizar(vetor):
    norma = math.sqrt(sum(v * v for v in vetor))
    return [v / norma for v in vetor] if norma else vetor


class _Envio:
    """Corpo da requisição, entregue ao cliente HTTP somente sob a autorização vigente.

    A conexão acontece antes e a espera pela resposta depois: a autorização cobre só a escrita do corpo.
    """

    def __init__(self, dados, autorizar):
        self._dados, self._autorizar = dados, autorizar
        self._envio = None

    def _enviar(self):
        with self._autorizar():
            yield self._dados

    def __iter__(self):
        envio = self._enviar()
        # Referência fraca: se o cliente abandona a escrita e segue para a resposta, a trava sai na hora.
        self._envio = weakref.ref(envio)
        return envio

    def fechar(self):
        """Libera a autorização mesmo que uma exceção ainda retenha a escrita interrompida."""
        envio = self._envio and self._envio()
        if envio is not None:
            envio.close()


def conferir_prazo(prazo):
    if prazo is not None and time.monotonic() >= prazo:
        raise TimeoutError("Prazo da consulta ao acervo excedido.")


class EmbeddingOpenAI:
    """POST /v1/embeddings com timeout e no máximo uma nova tentativa em falha transitória."""

    simulado = False

    def __init__(self, modelo="text-embedding-3-small", dimensao=1536, *, timeout_s=60.0, lote=100,
                 espera_s=2.0, transporte=None):
        self.modelo, self.dimensao = modelo, dimensao
        self.timeout_s, self.lote, self.espera_s = timeout_s, lote, espera_s
        self.tokens_usados = 0
        self._transporte = transporte

    def _timeout(self, prazo):
        conferir_prazo(prazo)
        segundos = self.timeout_s if prazo is None else min(self.timeout_s, prazo - time.monotonic())
        if segundos <= 0:
            raise TimeoutError("Prazo da consulta ao acervo excedido.")
        return httpx.Timeout(segundos, write=min(segundos, LIMITE_ENVIO_S))

    def _chamar(self, cliente, textos, autorizar, prazo):
        corpo = json.dumps({"model": self.modelo, "input": textos, "dimensions": self.dimensao},
                           ensure_ascii=False).encode()
        cabecalhos = {"Content-Type": "application/json", "Content-Length": str(len(corpo))}
        for ultima in (False, True):
            envio = _Envio(corpo, autorizar)
            try:
                # Recusa a tentativa antes de abrir conexão; o envio confere de novo, com a trava retida.
                with autorizar():
                    pass
                timeout = self._timeout(prazo)
                _registrar_modelo(self.modelo)
                resposta = cliente.post(ENDPOINT, content=envio, headers=cabecalhos, timeout=timeout)
            except httpx.TimeoutException:
                conferir_prazo(prazo)
                if ultima:
                    raise ErroEmbedding("Tempo limite do provedor de embedding excedido.") from None
                continue
            except httpx.RequestError:
                raise ErroEmbedding("Falha de conexão com o provedor de embedding.") from None
            finally:
                envio.fechar()
            conferir_prazo(prazo)
            codigo = resposta.status_code
            if codigo == 200:
                return self._vetores(resposta, len(textos))
            if (codigo == 429 or codigo >= 500) and not ultima:
                if prazo is not None and prazo - time.monotonic() <= self.espera_s:
                    raise TimeoutError("Prazo insuficiente para uma nova tentativa de embedding.")
                time.sleep(self.espera_s)
                continue
            raise ErroEmbedding(f"O provedor de embedding recusou a requisição (HTTP {codigo}).")

    def _vetores(self, resposta, total):
        try:
            dados = resposta.json()
            medicao = dados.get("usage")
            tokens = medicao.get("total_tokens") if isinstance(medicao, dict) else None
            if type(tokens) is int and tokens >= 0:
                self.tokens_usados += tokens
                uso = _uso_atual.get()
                if uso is not None:
                    uso.tokens = (uso.tokens or 0) + tokens
            itens = sorted(dados["data"], key=lambda item: item["index"])
            vetores = [[float(v) for v in item["embedding"]] for item in itens]
            indices = [item["index"] for item in itens]
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ErroEmbedding("Resposta inválida do provedor de embedding.") from None
        if indices != list(range(total)) or any(
                len(v) != self.dimensao or not all(map(math.isfinite, v)) for v in vetores):
            raise ErroEmbedding("O provedor devolveu quantidade ou dimensão de vetores inesperada.")
        return [_normalizar(v) for v in vetores]

    def gerar(self, textos, *, autorizar=nullcontext, prazo=None):
        conferir_prazo(prazo)
        chave = os.getenv("OPENAI_API_KEY", "").strip()
        if not chave:
            raise ErroEmbedding("OPENAI_API_KEY não configurada.")
        vetores = []
        with httpx.Client(transport=self._transporte,
                          headers={"Authorization": f"Bearer {chave}"}) as cliente:
            for i in range(0, len(textos), self.lote):
                vetores.extend(self._chamar(cliente, textos[i:i + self.lote], autorizar, prazo))
        return vetores


class EmbeddingSimulado:
    """Hashing de palavras, local e sem chave. Só para índice fictício: não mede qualidade semântica."""

    simulado = True
    modelo = "simulado-hashing-v1"

    def __init__(self, dimensao=256):
        self.dimensao = dimensao

    def gerar(self, textos, *, autorizar=nullcontext, prazo=None):
        conferir_prazo(prazo)
        with autorizar():
            _registrar_modelo(self.modelo)
            vetores = []
            for texto in textos:
                conferir_prazo(prazo)
                base = "".join(c for c in unicodedata.normalize("NFKD", texto.lower()) if not unicodedata.combining(c))
                vetor = [0.0] * self.dimensao
                for palavra in re.findall(r"\w{3,}", base):
                    vetor[int(hashlib.sha256(palavra.encode()).hexdigest(), 16) % self.dimensao] += 1.0
                vetores.append(_normalizar(vetor))
            return vetores
