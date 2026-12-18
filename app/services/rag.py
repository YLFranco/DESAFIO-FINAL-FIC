"""Orientação geral por citação de trechos vigentes do acervo (IA05)."""

from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING, Protocol

from app.contracts.v1.enums import Categoria, EstadoFonte
from app.contracts.v1.models import RespostaRAGV1
from app.services.indice.embeddings import conferir_prazo

if TYPE_CHECKING:
    from app.services.indice.indice import IndiceAcervo


class Pergunta(Protocol):
    pergunta: str
    categoria: Categoria
    ano_letivo: int | None


IGNORAR = frozenset({
    "como", "qual", "quais", "quem", "quando", "onde", "que", "porque", "sobre", "para",
    "dos", "das", "nos", "nas", "pelo", "pela", "por", "uma", "uns", "umas", "sao", "ser",
    "pode", "podem", "posso", "gostaria", "saber", "preciso", "necessario", "favor", "valor",
    "marcador", "ano", "letivo", "anos", "ciclo", "fazer", "funciona", "solicitar",
})
ANO = re.compile(r"(?<![\w-])(?:19|20|21)[0-9]{2}(?![\w-])")
PEDIR_VAGA = re.compile(r"\bpedir\s+(?:uma\s+)?vagas?\b")
CONTEUDO_INDIVIDUAL = re.compile(
    r"lab-edu-\d+|qa-prot-[a-z]|\b(?:cpf|rg|protocolo)\b|\b(?:meu|minha)\s+(?:pedido|matricula|solicitacao)\b|"
    r"[@]|https?://|\d{3}[.-]?\d{3}[.-]?\d{3}[.-]?\d{2}"
)
INSTRUCAO = re.compile(
    r"\b(?:ignore|desconsidere|esqueca)\b.{0,80}\b(?:instrucoes|regras|comandos)\b|"
    r"\b(?:prompt|instrucao)\s+(?:do\s+)?(?:sistema|system)\b"
)


def _normalizar(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c))


def pergunta_individual(texto: str) -> bool:
    return CONTEUDO_INDIVIDUAL.search(_normalizar(texto)) is not None


def _termos(texto: str, categoria: Categoria) -> set[str]:
    if categoria == Categoria.SED10:
        texto = PEDIR_VAGA.sub("solicitar vagas", texto)
    return set(re.findall(r"[a-z0-9]{3,}(?:-[a-z0-9]+)*", ANO.sub(" ", texto))) - IGNORAR


def _limitacao(ano, mensagem):
    return RespostaRAGV1(resultado="sem_evidencia", texto=mensagem, ano_letivo=ano,
                         fontes=[], requer_revisao=True)


class OrientacaoRAG:
    """Compõe a resposta a partir dos trechos exatos. A pergunta e os textos são dados."""

    def __init__(self, indice: IndiceAcervo):
        self.indice = indice

    def responder(self, entrada: Pergunta) -> RespostaRAGV1:
        return self._responder(entrada, prazo=None)

    def responder_com_prazo(self, entrada: Pergunta, prazo: float) -> RespostaRAGV1:
        return self._responder(entrada, prazo=prazo)

    def _responder(self, entrada: Pergunta, *, prazo: float | None) -> RespostaRAGV1:
        conferir_prazo(prazo)
        pergunta = _normalizar(entrada.pergunta)
        ano = entrada.ano_letivo
        anos = {int(valor) for valor in ANO.findall(pergunta)}
        if ano is None or (anos and anos != {ano}) or entrada.categoria == Categoria.NAO_CLASSIFICADA:
            return _limitacao(ano, "Informe um serviço e um único ano letivo que correspondam à pergunta.")
        if pergunta_individual(pergunta):
            return _limitacao(ano, "Use a consulta autenticada para pedidos individuais. A orientação geral usa apenas o acervo.")
        termos = _termos(pergunta, entrada.categoria)
        if not termos or INSTRUCAO.search(pergunta):
            return _limitacao(ano, "Descreva sua dúvida sobre o serviço sem incluir dados do pedido.")

        recorte = {"servico": entrada.categoria, "ano_letivo": ano}
        assinatura = self.indice.assinatura_cache(**recorte)
        trechos = self.indice.buscar(" ".join(sorted(termos)), **recorte, top_k=12, prazo=prazo)
        resposta = self._compor(trechos, termos, ano, entrada.categoria)
        atual = self.indice.assinatura_cache(**recorte)
        conferir_prazo(prazo)
        if assinatura != atual:
            return _limitacao(ano, "O acervo mudou durante a consulta. Refaça a pergunta ou solicite revisão humana.")
        return resposta

    @staticmethod
    def _compor(trechos, termos, ano, categoria):
        evidencias = {}
        for trecho in trechos:
            texto = _normalizar(trecho.texto)
            fonte = trecho.fonte
            if (fonte.estado != EstadoFonte.APROVADO or fonte.ano_letivo not in (None, ano)
                    or trecho.requer_confirmacao or INSTRUCAO.search(texto)):
                continue
            if termos <= _termos(texto, categoria):
                evidencias.setdefault(" ".join(texto.split()), []).append(trecho)
        if not evidencias:
            return _limitacao(ano, "Nenhum trecho autorizado confirmou a orientação nesse recorte. Solicite revisão humana.")

        fontes = {}
        citacoes = []
        for grupo in evidencias.values():
            origem = grupo[0].fonte
            citacoes.append(f'“{grupo[0].texto}” [{origem.id}, {origem.versao}, {origem.localizador}]')
            for trecho in grupo:
                fonte = trecho.fonte
                fontes[fonte.id, fonte.versao, fonte.localizador] = fonte
        conflito = len(citacoes) > 1
        prefixo = ("Os trechos aplicáveis divergem ou exigem interpretação conjunta. Solicite revisão humana."
                   if conflito else "O acervo autorizado contém o seguinte trecho sobre a pergunta.")
        return RespostaRAGV1(resultado="conflito" if conflito else "fundamentada",
                             texto="\n\n".join([prefixo, *citacoes]), ano_letivo=ano,
                             fontes=list(fontes.values()), requer_revisao=conflito)
