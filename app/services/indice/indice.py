"""Índice ChromaDB persistente, adaptado do desafio de IA Generativa (RF17/RF24).

A autorização é conferida antes de enviar texto, gravar vetores ou publicar uma coleção.
Cada busca relê o catálogo e o registro de revogações vinculados ao índice.
"""

import hashlib
import json
import logging
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.contracts.v1.enums import Categoria
from app.services.documentos.modelos import ModeloInterno

from .chunking import SOBREPOSICAO, TAMANHO, dividir
from .modelos import (DocumentoFonte, ErroAutorizacao, ErroIndice, FonteAutorizada, IndiceDesatualizado,
                      IndiceIndisponivel, Politica, TrechoRecuperado, fonte_v1)
from .revogacoes import MarcoRevogacoes, Revogacoes, gravar_json_atomico, trava

ESQUEMA = 1
SEM_CICLO = 0  # O Chroma não aceita None. Zero nunca é um AnoLetivo válido.
LOTE = 500
SERVICOS = tuple(c for c in Categoria if c != Categoria.NAO_CLASSIFICADA)
LOG = logging.getLogger(__name__)


def _digest(valor) -> str:
    return hashlib.sha256(json.dumps(valor, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class ColecaoAtiva(ModeloInterno):
    nome: str
    id: UUID


class ReferenciaIndice(ModeloInterno):
    revogacoes: MarcoRevogacoes
    ativa: ColecaoAtiva | None = None


class _RecorteVazio(Exception):
    """O recorte perdeu os vetores elegíveis antes de uma tentativa de embedding."""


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
        self.pasta.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.revogacoes = Revogacoes(self.pasta)
        self._referencia = self.pasta / "chroma" / "indice_ativo.json"
        self._cliente = chromadb.PersistentClient(path=str(self._referencia.parent),
                                                  settings=Settings(anonymized_telemetry=False))
        outra = "ficticio" if politica.natureza == "operacional" else "operacional"
        try:
            with self.revogacoes.travada():
                nomes = self._nomes()
                if any(n.startswith(f"acervo_{outra}") for n in nomes):
                    raise ErroIndice("Este diretório guarda um índice de outra natureza; use um caminho separado.")
                if not nomes and not self._referencia.exists():
                    registro = (self.revogacoes.ler() if self.revogacoes.caminho.exists()
                                else self.revogacoes.iniciar())
                    self._salvar_referencia(ReferenciaIndice(revogacoes=registro.marco()))
        except BaseException:
            self.fechar()
            raise

    # ------------------------------------------------------------ apoio
    def fechar(self):
        self._cliente.close()

    def _nomes(self):
        return {c.name for c in self._cliente.list_collections()}

    def _configuracao(self):
        return {"esquema": ESQUEMA, "natureza": self.politica.natureza, "modelo": self.provedor.modelo,
                "dimensao": self.provedor.dimensao, "chunk_unidade": "caracteres",
                "chunk_tamanho": self.tamanho, "chunk_sobreposicao": self.sobreposicao}

    def _criar(self, versao, registro):
        # Os vetores vêm do provedor configurado; o Chroma não baixa nem executa modelo próprio.
        return self._cliente.create_collection(
            f"{self.nome}_{uuid4().hex}", embedding_function=None, configuration={"hnsw": {"space": "cosine"}},
            metadata={**self._configuracao(), "versao_indice": versao, "registro_revogacoes": str(registro.id)})

    def _salvar_referencia(self, referencia):
        gravar_json_atomico(self._referencia, referencia.model_dump_json(indent=2))

    def _estado_local(self):
        try:
            referencia = ReferenciaIndice.model_validate_json(self._referencia.read_bytes())
        except (OSError, ValidationError):
            raise ErroAutorizacao("Referência do índice ausente ou ilegível; confira a recuperação.") from None
        registro = self.revogacoes.ler()
        registro.conferir(referencia.revogacoes)
        return referencia, registro

    def _colecao_ativa(self, referencia, *, conferir_configuracao=True):
        ativa = referencia.ativa
        if ativa is None or ativa.nome not in self._nomes():
            raise IndiceIndisponivel("Índice sem coleção ativa; execute a sincronização ou a reconstrução.")
        colecao = self._cliente.get_collection(ativa.nome, embedding_function=None)
        meta = colecao.metadata or {}
        if (colecao.id != ativa.id or not ativa.nome.startswith(f"{self.nome}_")
                or meta.get("registro_revogacoes") != str(referencia.revogacoes.registro_id)):
            raise ErroAutorizacao("Coleção ativa incompatível com o índice e seu registro de revogações.")
        if conferir_configuracao and any(meta.get(k) != v for k, v in self._configuracao().items()):
            raise IndiceDesatualizado("Modelo, dimensão ou chunking mudou; reconstrua o índice.")
        return colecao

    def _colecao(self):
        referencia, _ = self._estado_local()
        return self._colecao_ativa(referencia)

    def _publicar(self, colecao, registro):
        self._salvar_referencia(ReferenciaIndice(
            ativa=ColecaoAtiva(nome=colecao.name, id=colecao.id), revogacoes=registro.marco()))

    def _descartar(self, nome):
        try:
            self._cliente.delete_collection(nome)
        except Exception as erro:
            LOG.warning("Coleção inativa pendente de limpeza (%s).", type(erro).__name__)

    def _descartar_nao_publicada(self, colecao):
        # Se a confirmação em disco falhou após a troca, nenhuma das gerações pode ser removida.
        try:
            referencia, _ = self._estado_local()
        except ErroAutorizacao:
            return
        if referencia.ativa is None or referencia.ativa.id != colecao.id:
            self._descartar(colecao.name)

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

    def _vigentes(self, registro) -> dict[str, FonteAutorizada]:
        fontes = self.politica.vigentes()
        if any(i != f.id for i, f in fontes.items()):
            raise ErroAutorizacao("A política devolveu fontes inconsistentes.")
        revogadas = registro.ativas()
        return {i: f for i, f in fontes.items() if i not in revogadas}

    @contextmanager
    def _autorizar_gravacao(self, fontes, inicio):
        with self.revogacoes.travada():
            _, registro = self._estado_local()
            vigentes = self._vigentes(registro)
            revogadas_durante = {e.fonte_id for e in registro.eventos[inicio:] if e.acao == "revogada"}
            for fonte in fontes:
                if fonte.id in revogadas_durante or fonte != vigentes.get(fonte.id):
                    raise ErroAutorizacao(f"{fonte.id}: autorização ou metadados mudaram durante a indexação.")
            yield registro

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

    def _gravar(self, colecao, documento, fonte, *, inicio, ativa=False):
        registros = self._registros(documento, fonte)
        ids = [r[0] for r in registros]
        anterior = colecao.get(where={"fonte_id": fonte.id}, include=["embeddings", "documents", "metadatas"])
        impressao = registros[0][2]["impressao"]
        with self._autorizar_gravacao((fonte,), inicio):
            if set(anterior["ids"]) == set(ids) and all(m["impressao"] == impressao for m in anterior["metadatas"]):
                return {"fonte_id": fonte.id, "acao": "inalterada", "trechos": len(ids)}

        # O provedor confere a autorização em cada lote e tentativa e a retém só durante o envio do corpo.
        vetores = self.provedor.gerar(
            [f"{fonte.titulo} | {m['secao']}\n{texto}" for _, texto, m in registros],
            autorizar=lambda: self._autorizar_gravacao((fonte,), inicio))
        if len(vetores) != len(ids) or any(len(v) != self.provedor.dimensao for v in vetores):
            raise ErroIndice(f"{fonte.id}: quantidade ou dimensão de vetores inesperada.")
        with self._autorizar_gravacao((fonte,), inicio):
            try:
                for i in range(0, len(ids), LOTE):
                    lote = registros[i:i + LOTE]
                    colecao.upsert(ids=ids[i:i + LOTE], embeddings=vetores[i:i + LOTE],
                                   documents=[r[1] for r in lote], metadatas=[r[2] for r in lote])
                self._apagar(colecao, set(anterior["ids"]) - set(ids))
                if ativa:
                    self._nova_versao(colecao)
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
            _, registro = self._estado_local()
            inicio = len(registro.eventos)
            vigentes = self._vigentes(registro)
            documentos = self._conferir(documentos, vigentes)
            with self.revogacoes.travada():
                referencia, registro = self._estado_local()
                atuais = self._vigentes(registro)
                self._conferir(documentos, atuais)
                if referencia.ativa is None:
                    colecao = self._criar(1, registro)
                    try:
                        self._publicar(colecao, registro)
                    except Exception:
                        self._descartar_nao_publicada(colecao)
                        raise
                else:
                    colecao = self._colecao_ativa(referencia)
                resultado = self._expurgar(colecao, atuais)
                if resultado:
                    self._nova_versao(colecao)
            for d in documentos:
                resultado.append(self._gravar(colecao, d, vigentes[d.fonte_id], inicio=inicio, ativa=True))
            return resultado

    @staticmethod
    def _validar_candidata(colecao, resultado, fontes):
        esperados = {r["fonte_id"]: r["trechos"] for r in resultado}
        obtidos = {}
        for meta in colecao.get(include=["metadatas"])["metadatas"]:
            fonte_id = meta["fonte_id"]
            if (fonte_id not in esperados or meta["total_trechos"] != esperados[fonte_id]
                    or meta["fonte_chave"] != fontes[fonte_id].chave):
                raise ErroIndice("A coleção candidata tem metadados inconsistentes.")
            obtidos[fonte_id] = obtidos.get(fonte_id, 0) + 1
        if obtidos != esperados:
            raise ErroIndice("A coleção candidata está incompleta.")

    def reconstruir(self, documentos: Iterable[DocumentoFonte]) -> list[dict]:
        """Valida a candidata antes de substituir, atomicamente, a referência ativa."""
        with self._escrita():
            referencia, registro = self._estado_local()
            inicio = len(registro.eventos)
            vigentes = self._vigentes(registro)
            documentos = self._conferir(documentos, vigentes)
            planejadas = {d.fonte_id: vigentes[d.fonte_id] for d in documentos}
            try:
                anterior = self._colecao_ativa(referencia, conferir_configuracao=False)
            except IndiceIndisponivel:
                anterior = None
            versao = anterior.metadata["versao_indice"] + 1 if anterior is not None else 1
            nova = self._criar(versao, registro)
            try:
                resultado = [self._gravar(nova, d, planejadas[d.fonte_id], inicio=inicio) for d in documentos]
                self._validar_candidata(nova, resultado, planejadas)
                inativas = self._nomes() - {nova.name}
                with self._autorizar_gravacao(planejadas.values(), inicio) as registro:
                    self._publicar(nova, registro)
            except Exception:
                self._descartar_nao_publicada(nova)
                raise
            for nome in inativas:
                if nome.startswith(f"{self.nome}_"):
                    self._descartar(nome)
            return resultado

    def expurgar(self) -> list[dict]:
        """Remove fisicamente fontes sem autorização, sem precisar do pacote do acervo."""
        with self._escrita(), self.revogacoes.travada():
            referencia, registro = self._estado_local()
            vigentes = self._vigentes(registro)
            if referencia.ativa is None:
                return []
            # Retirar conteúdo independe do modelo e da configuração da divisão.
            colecao = self._colecao_ativa(referencia, conferir_configuracao=False)
            resultado = self._expurgar(colecao, vigentes)
            if resultado:
                self._nova_versao(colecao)
            return resultado

    def _registrar_decisao(self, fonte_id, acao, responsavel, justificativa):
        with self.revogacoes.travada():
            referencia, registro = self._estado_local()
            mudou = self.revogacoes.registrar(registro, fonte_id, acao, responsavel, justificativa)
            marco = registro.marco()
            if referencia.revogacoes != marco:
                self._salvar_referencia(referencia.model_copy(update={"revogacoes": marco}))
            return mudou

    def revogar(self, fonte_id, responsavel, justificativa) -> bool:
        """Bloqueia a fonte na próxima busca. A remoção física fica para expurgar."""
        return self._registrar_decisao(fonte_id, "revogada", responsavel, justificativa)

    def restaurar(self, fonte_id, responsavel, justificativa) -> bool:
        """Desfaz o bloqueio local. A fonte continua dependendo da política."""
        return self._registrar_decisao(fonte_id, "restaurada", responsavel, justificativa)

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

    def _recorte(self, servico, ano_letivo, limite):
        referencia, registro = self._estado_local()
        servico, fontes = self._escopo(self._vigentes(registro), servico, ano_letivo)
        colecao = self._colecao_ativa(referencia)
        if not fontes:
            return None
        filtro = {"$and": [{"fonte_chave": {"$in": sorted(fontes)}}, {f"servico_{servico}": True},
                           {"ano_letivo": {"$in": sorted({SEM_CICLO, ano_letivo or SEM_CICLO})}}]}
        total = len(colecao.get(where=filtro, limit=limite, include=[])["ids"])
        return (colecao, fontes, filtro, total) if total else None

    def buscar(self, consulta: str, *, servico, ano_letivo: int | None, top_k: int = 4) -> list[TrechoRecuperado]:
        """Trechos mais próximos no recorte autorizado, com nova conferência após o embedding."""
        if not consulta.strip():
            raise ValueError("A consulta está vazia.")
        if type(top_k) is not int or not 1 <= top_k <= 50:
            raise ValueError("top_k precisa ficar entre 1 e 50.")
        with self.revogacoes.travada():
            if self._recorte(servico, ano_letivo, 1) is None:
                return []

        @contextmanager
        def autorizar():
            with self.revogacoes.travada():
                if self._recorte(servico, ano_letivo, 1) is None:
                    raise _RecorteVazio
                yield

        try:
            vetores = self.provedor.gerar([consulta], autorizar=autorizar)
        except _RecorteVazio:
            return []
        with self.revogacoes.travada():
            recorte = self._recorte(servico, ano_letivo, top_k)
            if recorte is None:
                return []
            colecao, fontes, filtro, total = recorte
            resposta = colecao.query(query_embeddings=vetores, n_results=total, where=filtro,
                                     include=["documents", "metadatas", "distances"])
            return [TrechoRecuperado(
                        trecho_id=i, texto=texto, fonte=fonte_v1(fontes[m["fonte_chave"]], m["localizador"]),
                        sha256=m["sha256"], secao=m["secao"] or None, pagina=m["pagina"], pagina_final=m["pagina_final"],
                        requer_confirmacao=m["requer_confirmacao"], distancia=distancia)
                    for i, texto, m, distancia in zip(*(resposta[k][0] for k in (
                        "ids", "documents", "metadatas", "distances")))]

    def assinatura_cache(self, *, servico, ano_letivo: int | None) -> str:
        """Componente obrigatório da chave do cache de busca e de resposta da IA05."""
        with self.revogacoes.travada():
            referencia, registro = self._estado_local()
            servico, fontes = self._escopo(self._vigentes(registro), servico, ano_letivo)
            colecao = self._colecao_ativa(referencia)
            return _digest([str(colecao.id), colecao.metadata["versao_indice"], servico, ano_letivo,
                            sorted(fontes), registro.marco().model_dump(mode="json")])

    def estado(self) -> dict:
        with self.revogacoes.travada():
            referencia, registro = self._estado_local()
            vigentes = self._vigentes(registro)
            base = {"natureza": self.politica.natureza, "autorizadas": sorted(vigentes),
                    "revogadas": sorted(registro.ativas()), "construido": referencia.ativa is not None}
            if referencia.ativa is None:
                return {**base, "trechos": 0, "fontes": {}, "pendentes": sorted(vigentes), "a_expurgar": []}
            colecao = self._colecao_ativa(referencia, conferir_configuracao=False)
            fontes = {}
            for m in colecao.get(include=["metadatas"])["metadatas"]:
                f = fontes.setdefault(m["fonte_chave"], {"fonte_id": m["fonte_id"], "versao": m["versao"],
                                                         "trechos": 0, "total_trechos": m["total_trechos"]})
                f["trechos"] += 1
            chaves = {f.chave: f.id for f in vigentes.values()}
            return {**base, "configuracao": dict(colecao.metadata), "trechos": sum(f["trechos"] for f in fontes.values()),
                    "fontes": fontes, "pendentes": sorted(i for c, i in chaves.items() if c not in fontes),
                    "a_expurgar": sorted({f["fonte_id"] for c, f in fontes.items() if c not in chaves})}
