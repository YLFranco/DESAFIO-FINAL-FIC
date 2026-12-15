"""Provedores de embedding reaproveitados do desafio de IA Generativa (RF17)."""

import hashlib
import math
import os
import re
import time
import unicodedata
from contextlib import nullcontext

import httpx

from .modelos import ErroIndice

ENDPOINT = "https://api.openai.com/v1/embeddings"


class ErroEmbedding(ErroIndice):
    """Falha ao gerar vetores, sem expor credencial nem corpo da resposta."""


def _normalizar(vetor):
    norma = math.sqrt(sum(v * v for v in vetor))
    return [v / norma for v in vetor] if norma else vetor


class EmbeddingOpenAI:
    """POST /v1/embeddings com timeout e no máximo uma nova tentativa em falha transitória."""

    simulado = False

    def __init__(self, modelo="text-embedding-3-small", dimensao=1536, *, timeout_s=60.0, lote=100,
                 espera_s=2.0, transporte=None):
        self.modelo, self.dimensao = modelo, dimensao
        self.timeout_s, self.lote, self.espera_s = timeout_s, lote, espera_s
        self.tokens_usados = 0
        self._transporte = transporte

    def _chamar(self, cliente, textos, autorizar):
        corpo = {"model": self.modelo, "input": textos, "dimensions": self.dimensao}
        for ultima in (False, True):
            try:
                with autorizar():
                    resposta = cliente.post(ENDPOINT, json=corpo)
            except httpx.TimeoutException:
                if ultima:
                    raise ErroEmbedding("Tempo limite do provedor de embedding excedido.") from None
                continue
            except httpx.RequestError:
                raise ErroEmbedding("Falha de conexão com o provedor de embedding.") from None
            codigo = resposta.status_code
            if codigo == 200:
                return self._vetores(resposta, len(textos))
            if (codigo == 429 or codigo >= 500) and not ultima:
                time.sleep(self.espera_s)
                continue
            raise ErroEmbedding(f"O provedor de embedding recusou a requisição (HTTP {codigo}).")

    def _vetores(self, resposta, total):
        try:
            dados = resposta.json()
            itens = sorted(dados["data"], key=lambda item: item["index"])
            vetores = [[float(v) for v in item["embedding"]] for item in itens]
            indices = [item["index"] for item in itens]
            self.tokens_usados += int(dados.get("usage", {}).get("total_tokens", 0))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ErroEmbedding("Resposta inválida do provedor de embedding.") from None
        if indices != list(range(total)) or any(
                len(v) != self.dimensao or not all(map(math.isfinite, v)) for v in vetores):
            raise ErroEmbedding("O provedor devolveu quantidade ou dimensão de vetores inesperada.")
        return [_normalizar(v) for v in vetores]

    def gerar(self, textos, *, autorizar=nullcontext):
        chave = os.getenv("OPENAI_API_KEY", "").strip()
        if not chave:
            raise ErroEmbedding("OPENAI_API_KEY não configurada.")
        vetores = []
        with httpx.Client(timeout=self.timeout_s, transport=self._transporte,
                          headers={"Authorization": f"Bearer {chave}"}) as cliente:
            for i in range(0, len(textos), self.lote):
                vetores.extend(self._chamar(cliente, textos[i:i + self.lote], autorizar))
        return vetores


class EmbeddingSimulado:
    """Hashing de palavras, local e sem chave. Só para índice fictício: não mede qualidade semântica."""

    simulado = True
    modelo = "simulado-hashing-v1"

    def __init__(self, dimensao=256):
        self.dimensao = dimensao

    def gerar(self, textos, *, autorizar=nullcontext):
        with autorizar():
            vetores = []
            for texto in textos:
                base = "".join(c for c in unicodedata.normalize("NFKD", texto.lower()) if not unicodedata.combining(c))
                vetor = [0.0] * self.dimensao
                for palavra in re.findall(r"\w{3,}", base):
                    vetor[int(hashlib.sha256(palavra.encode()).hexdigest(), 16) % self.dimensao] += 1.0
                vetores.append(_normalizar(vetor))
            return vetores
