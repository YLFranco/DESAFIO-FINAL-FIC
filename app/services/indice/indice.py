"""Índice ChromaDB persistente, adaptado do desafio de IA Generativa (RF17/RF24).

A autorização é conferida duas vezes: na gravação e em cada busca. Assim a retirada de uma
fonte vale na consulta seguinte, mesmo antes da remoção física dos vetores.
"""

import hashlib
import json
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from app.contracts.v1.enums import Categoria

from .chunking import SOBREPOSICAO, TAMANHO, dividir
from .modelos import (DocumentoFonte, ErroAutorizacao, ErroIndice, FonteAutorizada, IndiceDesatualizado,
                      IndiceIndisponivel, Politica, TrechoRecuperado, fonte_v1)
from .revogacoes import Revogacoes, trava

ESQUEMA = 1
SEM_CICLO = 0  # O Chroma não aceita None. Zero nunca é um AnoLetivo válido.
LOTE = 500
SERVICOS = tuple(c for c in Categoria if c != Categoria.NAO_CLASSIFICADA)


def _digest(valor) -> str:
    return hashlib.sha256(json.dumps(valor, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class IndiceAcervo:
    def __init__(self, pasta, provedor, politica: Politica, *, tamanho=TAMANHO, sobreposicao=SOBREPOSICAO):
        import chromadb
        from chromadb.config import Settings

        if politica.natureza == "operacional" and provedor.simulado:
            raise ErroIndice("O índice operacional não aceita embedding simulado.")
        self.pasta = Path(pasta)
        self.provedor, self.politica = provedor, politica
        self.tamanho, self.sobreposicao = tamanho, sobreposicao
        self.nome = f"acervo_{politica.natureza}"
        self._nome_novo = f"{self.nome}_em_construcao"
        self.pasta.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.revogacoes = Revogacoes(self.pasta)
        self._cliente = chromadb.PersistentClient(path=str(self.pasta / "chroma"),
                                                  settings=Settings(anonymized_telemetry=False))
        outra = "ficticio" if politica.natureza == "operacional" else "operacional"
        if any(n.startswith(f"acervo_{outra}") for n in self._nomes()):
            raise ErroIndice("Este diretório guarda um índice de outra natureza; use um caminho separado.")

    # ------------------------------------------------------------ apoio
    def fechar(self):
        self._cliente.close()

    def _nomes(self):
        return {c.name for c in self._cliente.list_collections()}

    def _configuracao(self):
        return {"esquema": ESQUEMA, "natureza": self.politica.natureza, "modelo": self.provedor.modelo,
                "dimensao": self.provedor.dimensao, "chunk_unidade": "caracteres",
                "chunk_tamanho": self.tamanho, "chunk_sobreposicao": self.sobreposicao}

    def _criar(self, nome, versao):
        # Os vetores vêm do provedor configurado; o Chroma não baixa nem executa modelo próprio.
        return self._cliente.create_collection(
            nome, embedding_function=None, configuration={"hnsw": {"space": "cosine"}},
            metadata={**self._configuracao(), "versao_indice": versao})

    def _colecao(self):
        """Reabre pelo nome a cada operação: outro processo pode ter reconstruído o índice."""
        if self.nome not in self._nomes():
            raise IndiceIndisponivel("Índice ainda não construído; execute a sincronização ou a reconstrução.")
        colecao = self._cliente.get_collection(self.nome, embedding_function=None)
        meta = colecao.metadata or {}
        if any(meta.get(k) != v for k, v in self._configuracao().items()):
            raise IndiceDesatualizado("Modelo, dimensão ou chunking mudou; reconstrua o índice.")
        return colecao

    def _nova_versao(self, colecao):
        meta = dict(colecao.metadata)
        colecao.modify(metadata={**meta, "versao_indice": meta["versao_indice"] + 1,
                                 "atualizado_em": datetime.now().astimezone().isoformat(timespec="seconds")})

    @contextmanager
    def _escrita(self):
        try:
            with trava(self.pasta / "escrita.lock", aguardar=False):
                yield
        except BlockingIOError:
            raise ErroIndice("Outra escrita no índice está em andamento.") from None

    def _vigentes(self) -> dict[str, FonteAutorizada]:
        fontes = self.politica.vigentes()
        if any(i != f.id for i, f in fontes.items()):
            raise ErroAutorizacao("A política devolveu fontes inconsistentes.")
        revogadas = self.revogacoes.ativas()
        return {i: f for i, f in fontes.items() if i not in revogadas}

    # ------------------------------------------------------------ gravação
    def _registros(self, documento: DocumentoFonte, fonte: FonteAutorizada):
        trechos = dividir(documento, self.tamanho, self.sobreposicao)
        if not trechos:
            raise ErroIndice(f"{fonte.id}: nenhum texto indexável.")
        comuns = {
            "fonte_id": fonte.id, "fonte_chave": fonte.chave, "titulo": fonte.titulo, "orgao": fonte.orgao,
            "versao": fonte.versao, "sha256": fonte.sha256, "url": str(fonte.url or ""),
            "data_acesso": fonte.data_acesso.isoformat(),
            "ano_letivo": SEM_CICLO if fonte.ano_letivo is None else fonte.ano_letivo,
            "versao_extracao": documento.versao_extracao, "total_trechos": len(trechos),
            "modelo_embedding": self.provedor.modelo, "dimensao": self.provedor.dimensao,
            "chunk_unidade": "caracteres", "chunk_tamanho": self.tamanho, "chunk_sobreposicao": self.sobreposicao,
            **{f"servico_{s}": s in fonte.servicos for s in SERVICOS},
        }
        # Cobre texto e metadados: mudança só de serviço ou título também é detectada.
        impressao = _digest([comuns, [t.model_dump(mode="json") for t in trechos]])
        registros = []
        for t in trechos:
            # Mesma edição, posição e texto geram sempre o mesmo ID; a fonte separa textos iguais.
            digest = _digest([fonte.chave, documento.versao_extracao, self._configuracao(), t.model_dump(mode="json")])
            meta = {**comuns, "impressao": impressao, "ordem": t.ordem, "secao": t.secao or "", "pagina": t.pagina,
                    "pagina_final": t.pagina_final, "localizador": t.localizador,
                    "requer_confirmacao": t.requer_confirmacao}
            registros.append((f"{fonte.id}-p{t.pagina:03}-t{t.ordem:04}-{digest[:16]}", t.texto, meta))
        return registros

    def _gravar(self, colecao, documento, fonte):
        registros = self._registros(documento, fonte)
        ids = [r[0] for r in registros]
        anterior = colecao.get(where={"fonte_id": fonte.id}, include=["embeddings", "documents", "metadatas"])
        impressao = registros[0][2]["impressao"]
        if set(anterior["ids"]) == set(ids) and all(m["impressao"] == impressao for m in anterior["metadatas"]):
            return {"fonte_id": fonte.id, "acao": "inalterada", "trechos": len(ids)}

        # Título e seção dão contexto ao vetor; o texto armazenado continua literal.
        vetores = self.provedor.gerar([f"{fonte.titulo} | {m['secao']}\n{texto}" for _, texto, m in registros])
        if len(vetores) != len(ids) or any(len(v) != self.provedor.dimensao for v in vetores):
            raise ErroIndice(f"{fonte.id}: quantidade ou dimensão de vetores inesperada.")
        try:
            for i in range(0, len(ids), LOTE):
                lote = registros[i:i + LOTE]
                colecao.upsert(ids=ids[i:i + LOTE], embeddings=vetores[i:i + LOTE],
                               documents=[r[1] for r in lote], metadatas=[r[2] for r in lote])
            self._apagar(colecao, set(anterior["ids"]) - set(ids))
        except Exception:
            self._apagar(colecao, set(ids) - set(anterior["ids"]))
            for i in range(0, len(anterior["ids"]), LOTE):
                colecao.upsert(ids=anterior["ids"][i:i + LOTE], embeddings=anterior["embeddings"][i:i + LOTE],
                               documents=anterior["documents"][i:i + LOTE],
                               metadatas=anterior["metadatas"][i:i + LOTE])
            raise
        return {"fonte_id": fonte.id, "acao": "atualizada" if anterior["ids"] else "indexada", "trechos": len(ids)}

    @staticmethod
    def _apagar(colecao, ids):
        ids = sorted(ids)
        for i in range(0, len(ids), LOTE):
            colecao.delete(ids=ids[i:i + LOTE])

    def _expurgar(self, colecao, vigentes):
        """Remove tudo que não corresponde a uma edição autorizada agora."""
        dados = colecao.get(include=["metadatas"])
        chaves = {f.chave for f in vigentes.values()}
        fora = {i: m["fonte_id"] for i, m in zip(dados["ids"], dados["metadatas"]) if m["fonte_chave"] not in chaves}
        self._apagar(colecao, fora)
        return [{"fonte_id": f, "acao": "removida", "trechos": sum(v == f for v in fora.values())}
                for f in sorted(set(fora.values()))]

    @staticmethod
    def _conferir(documentos, vigentes):
        """Valida o lote inteiro antes de qualquer escrita ou chamada ao provedor."""
        documentos = list(documentos)
        if len({d.fonte_id for d in documentos}) != len(documentos):
            raise ErroIndice("O lote repete a mesma fonte.")
        for d in documentos:
            fonte = vigentes.get(d.fonte_id)
            if fonte is None:
                raise ErroAutorizacao(f"{d.fonte_id}: fonte sem autorização vigente.")
            if d.chave != fonte.chave:
                raise ErroAutorizacao(f"{d.fonte_id}: versão ou hash diferente da edição autorizada.")
        return documentos

    def sincronizar(self, documentos: Iterable[DocumentoFonte]) -> list[dict]:
        """Retira o que perdeu autorização e grava só o que mudou. Repetir não duplica."""
        with self._escrita():
            vigentes = self._vigentes()
            documentos = self._conferir(documentos, vigentes)
            colecao = self._colecao() if self.nome in self._nomes() else self._criar(self.nome, 1)
            resultado = self._expurgar(colecao, vigentes)
            try:
                for d in documentos:
                    resultado.append(self._gravar(colecao, d, vigentes[d.fonte_id]))
            finally:
                if any(r["acao"] != "inalterada" for r in resultado):
                    self._nova_versao(colecao)
            return resultado

    def reconstruir(self, documentos: Iterable[DocumentoFonte]) -> list[dict]:
        """Refaz em coleção paralela e troca no final; uma falha preserva o índice em uso."""
        with self._escrita():
            vigentes = self._vigentes()
            documentos = self._conferir(documentos, vigentes)
            if self._nome_novo in self._nomes():
                self._cliente.delete_collection(self._nome_novo)
            versao = 1
            if self.nome in self._nomes():
                atual = self._cliente.get_collection(self.nome, embedding_function=None)
                versao = (atual.metadata or {}).get("versao_indice", 0) + 1
            nova = self._criar(self._nome_novo, versao)
            try:
                resultado = [self._gravar(nova, d, vigentes[d.fonte_id]) for d in documentos]
            except Exception:
                self._cliente.delete_collection(self._nome_novo)
                raise
            if self.nome in self._nomes():
                self._cliente.delete_collection(self.nome)
            nova.modify(name=self.nome)
            return resultado

    def expurgar(self) -> list[dict]:
        """Remove fisicamente fontes sem autorização, sem precisar do pacote do acervo."""
        with self._escrita():
            vigentes = self._vigentes()
            if self.nome not in self._nomes():
                return []
            # Dispensa a conferência de modelo: retirar conteúdo nunca depende da configuração.
            colecao = self._cliente.get_collection(self.nome, embedding_function=None)
            resultado = self._expurgar(colecao, vigentes)
            if resultado:
                self._nova_versao(colecao)
            return resultado

    def revogar(self, fonte_id, responsavel, justificativa) -> bool:
        """Bloqueia a fonte na próxima busca. A remoção física fica para ``expurgar``."""
        return self.revogacoes.registrar(fonte_id, "revogada", responsavel, justificativa)

    def restaurar(self, fonte_id, responsavel, justificativa) -> bool:
        """Desfaz só o bloqueio local. A fonte ainda depende da política e de nova sincronização."""
        return self.revogacoes.registrar(fonte_id, "restaurada", responsavel, justificativa)

    # ------------------------------------------------------------ consulta
    @staticmethod
    def _escopo(vigentes, servico, ano_letivo):
        servico = Categoria(servico)
        if servico not in SERVICOS:
            raise ValueError("A busca exige um serviço classificado.")
        if ano_letivo is not None and (type(ano_letivo) is not int or ano_letivo < 1):
            raise ValueError("ano_letivo precisa ser inteiro positivo ou None.")
        return servico, {f.chave: f for f in vigentes.values()
                         if servico in f.servicos and f.ano_letivo in (None, ano_letivo)}

    def buscar(self, consulta: str, *, servico, ano_letivo: int | None, top_k: int = 4) -> list[TrechoRecuperado]:
        """Trechos mais próximos dentro do serviço e do ciclo.

        Sem ``ano_letivo``, só fontes válidas para qualquer ciclo. A distância de cosseno ordena;
        não prova que o trecho responde à pergunta. A abstenção pertence à IA05.
        """
        if not consulta.strip():
            raise ValueError("A consulta está vazia.")
        if type(top_k) is not int or not 1 <= top_k <= 50:
            raise ValueError("top_k precisa ficar entre 1 e 50.")
        servico, fontes = self._escopo(self._vigentes(), servico, ano_letivo)
        colecao = self._colecao()
        total = colecao.count()
        if not fontes or not total:
            return []
        resposta = colecao.query(
            query_embeddings=self.provedor.gerar([consulta]), n_results=min(top_k, total),
            where={"$and": [{"fonte_chave": {"$in": sorted(fontes)}}, {f"servico_{servico}": True},
                            {"ano_letivo": {"$in": sorted({SEM_CICLO, ano_letivo or SEM_CICLO})}}]},
            include=["documents", "metadatas", "distances"])
        return [TrechoRecuperado(
                    trecho_id=i, texto=texto, fonte=fonte_v1(fontes[m["fonte_chave"]], m["localizador"]),
                    sha256=m["sha256"], secao=m["secao"] or None, pagina=m["pagina"], pagina_final=m["pagina_final"],
                    requer_confirmacao=m["requer_confirmacao"], distancia=distancia)
                for i, texto, m, distancia in zip(*(resposta[k][0] for k in (
                    "ids", "documents", "metadatas", "distances")))]

    def assinatura_cache(self, *, servico, ano_letivo: int | None) -> str:
        """Componente obrigatório da chave de qualquer cache de busca ou resposta (IA05).

        Muda com revogação, nova autorização ou alteração do índice, o que invalida o cache antigo.
        """
        servico, fontes = self._escopo(self._vigentes(), servico, ano_letivo)
        colecao = self._colecao()
        return _digest([str(colecao.id), colecao.metadata["versao_indice"], servico, ano_letivo, sorted(fontes)])

    def estado(self) -> dict:
        vigentes = self._vigentes()
        base = {"natureza": self.politica.natureza, "autorizadas": sorted(vigentes),
                "revogadas": sorted(self.revogacoes.ativas()), "construido": self.nome in self._nomes()}
        if not base["construido"]:
            return {**base, "trechos": 0, "fontes": {}, "pendentes": sorted(vigentes), "a_expurgar": []}
        colecao = self._cliente.get_collection(self.nome, embedding_function=None)
        fontes = {}
        for m in colecao.get(include=["metadatas"])["metadatas"]:
            f = fontes.setdefault(m["fonte_chave"], {"fonte_id": m["fonte_id"], "versao": m["versao"],
                                                     "trechos": 0, "total_trechos": m["total_trechos"]})
            f["trechos"] += 1
        chaves = {f.chave: f.id for f in vigentes.values()}
        return {**base, "configuracao": dict(colecao.metadata), "trechos": sum(f["trechos"] for f in fontes.values()),
                "fontes": fontes, "pendentes": sorted(i for c, i in chaves.items() if c not in fontes),
                "a_expurgar": sorted({f["fonte_id"] for c, f in fontes.items() if c not in chaves})}
