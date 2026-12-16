"""Índice ChromaDB persistente, adaptado do desafio de IA Generativa (RF17/RF24).

A autorização é conferida antes de enviar texto, gravar vetores ou publicar uma coleção.
Cada busca relê o catálogo e o registro de revogações vinculados ao índice.
Uma coleção publicada não muda: toda alteração vira uma coleção candidata, com versão nova, publicada
por troca atômica da referência. Uma queda deixa ativa a geração anterior ou a nova, nunca uma mistura.
"""

import hashlib
import json
import logging
import re
import shutil
import sqlite3
from collections import Counter
from collections.abc import Iterable
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.contracts.v1.enums import Categoria
from app.services.documentos.modelos import ModeloInterno

from .chunking import SOBREPOSICAO, TAMANHO, dividir
from .embeddings import conferir_prazo
from .modelos import (DocumentoFonte, ErroAutorizacao, ErroIndice, FonteAutorizada, IndiceDesatualizado,
                      IndiceIndisponivel, Politica, TrechoRecuperado, fonte_v1)
from .revogacoes import MarcoRevogacoes, Revogacoes, gravar_json_atomico, trava

ESQUEMA = 1
SEM_CICLO = 0  # O Chroma não aceita None. Zero nunca é um AnoLetivo válido.
LOTE = 500
SERVICOS = tuple(c for c in Categoria if c != Categoria.NAO_CLASSIFICADA)
LOG = logging.getLogger(__name__)
_PASTA_VETORES = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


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

    def _criar(self, versao, registro, configuracao=None):
        # Os vetores vêm do provedor configurado; o Chroma não baixa nem executa modelo próprio.
        return self._cliente.create_collection(
            f"{self.nome}_{uuid4().hex}", embedding_function=None, configuration={"hnsw": {"space": "cosine"}},
            metadata={**(configuracao or self._configuracao()), "versao_indice": versao,
                      "registro_revogacoes": str(registro.id),
                      "atualizado_em": datetime.now().astimezone().isoformat(timespec="seconds")})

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
            colecao = self._cliente.get_collection(nome, embedding_function=None)
            if (not re.fullmatch(re.escape(self.nome) + r"_[0-9a-f]{32}", nome)
                    or (colecao.metadata or {}).get("registro_revogacoes") != str(self.revogacoes.ler().id)):
                return False
            self._preparar_descarte(colecao)
            self._cliente.delete_collection(nome)
            return self._concluir_descarte()
        except Exception as erro:
            LOG.warning("Coleção inativa pendente de limpeza (%s).", type(erro).__name__)
            return False

    def _limpar_inativas(self, ativa) -> bool:
        """Remove do disco gerações anteriores e candidatas interrompidas. Exige a trava de escrita."""
        if not self._concluir_descarte():
            return False
        inativas = sorted(n for n in self._nomes() - {ativa.name}
                          if re.fullmatch(re.escape(self.nome) + r"_[0-9a-f]{32}", n))
        return all(self._descartar(n) for n in inativas)

    def _segmentos(self, colecao_id=None):
        caminho = self._referencia.parent / "chroma.sqlite3"
        with closing(sqlite3.connect(f"{caminho.resolve().as_uri()}?mode=ro", uri=True)) as banco:
            if colecao_id is None:
                return {i for i, in banco.execute("SELECT id FROM segments")}
            return {i for i, in banco.execute("SELECT id FROM segments WHERE collection=? AND scope='VECTOR'",
                                              (str(colecao_id),))}

    def _preparar_descarte(self, colecao):
        """Antes de apagar a coleção, registra só as pastas dos vetores comprovadamente dela."""
        if not self._concluir_descarte():
            raise ErroIndice("Há uma limpeza de vetores pendente.")
        pasta = self._referencia.parent
        pendentes = {}
        for segmento in self._segmentos(colecao.id):
            if not _PASTA_VETORES.fullmatch(segmento):
                raise ErroIndice("Identificador de segmento inválido.")
            item = pasta / segmento
            if item.is_dir() and not item.is_symlink():
                info = item.stat()
                pendentes[segmento] = [info.st_dev, info.st_ino]
        if pendentes:
            gravar_json_atomico(pasta / "descarte_pendente.json", json.dumps(pendentes))

    def _concluir_descarte(self) -> bool:
        """O Chroma 1.5.9 pode deixar os vetores no disco. Retoma inclusive após queda em delete_collection."""
        pasta = self._referencia.parent
        registro = pasta / "descarte_pendente.json"
        try:
            if registro.is_symlink():
                return False
            if not registro.exists():
                return True
            pendentes = json.loads(registro.read_bytes())
            if not isinstance(pendentes, dict) or not all(_PASTA_VETORES.fullmatch(k) for k in pendentes):
                return False
            em_uso = self._segmentos()
            for segmento, identidade in pendentes.items():
                item = pasta / segmento
                if segmento in em_uso or item.is_symlink():
                    continue
                if item.is_dir():
                    info = item.stat()
                    if [info.st_dev, info.st_ino] != identidade:
                        continue
                    shutil.rmtree(item)
            registro.unlink()
            return True
        except (OSError, sqlite3.Error, ValueError) as erro:
            LOG.warning("Vetores fora de uso pendentes de limpeza (%s).", type(erro).__name__)
            return False

    def _descartar_nao_publicada(self, colecao):
        # Se a confirmação em disco falhou após a troca, nenhuma das gerações pode ser removida.
        try:
            referencia, _ = self._estado_local()
        except ErroAutorizacao:
            return
        if referencia.ativa is None or referencia.ativa.id != colecao.id:
            self._descartar(colecao.name)

    @contextmanager
    def _candidata(self, ativa, manter):
        """Coleção com a próxima versão e os trechos da ativa aceitos por ``manter``. Quem chama a publica."""
        meta = ativa.metadata
        registro = self.revogacoes.ler()
        # A cópia conserva modelo e divisão da origem: retirar conteúdo independe da configuração atual.
        nova = self._criar(meta["versao_indice"] + 1, registro, {k: meta[k] for k in self._configuracao()})
        try:
            dados = ativa.get(include=["metadatas"])
            mantidos = {i: m["fonte_chave"] for i, m in zip(dados["ids"], dados["metadatas"]) if manter(m)}
            ids = sorted(mantidos)
            for i in range(0, len(ids), LOTE):
                d = ativa.get(ids=ids[i:i + LOTE], include=["embeddings", "documents", "metadatas"])
                nova.upsert(ids=d["ids"], embeddings=d["embeddings"], documents=d["documents"],
                            metadatas=d["metadatas"])
            yield nova, Counter(mantidos.values())
        except Exception:
            self._descartar_nao_publicada(nova)
            raise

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

    def _preparar(self, colecao, documento, fonte, inicio):
        """Compara com ``colecao`` e gera os vetores do que mudou, sem gravar nada."""
        registros = self._registros(documento, fonte)
        ids = [r[0] for r in registros]
        anterior = colecao.get(where={"fonte_id": fonte.id}, include=["metadatas"])
        impressao = registros[0][2]["impressao"]
        with self._autorizar_gravacao((fonte,), inicio):
            if set(anterior["ids"]) == set(ids) and all(m["impressao"] == impressao for m in anterior["metadatas"]):
                return {"fonte_id": fonte.id, "acao": "inalterada", "trechos": len(ids)}, None

        # O provedor confere a autorização em cada lote e tentativa e a retém só durante o envio do corpo.
        vetores = self.provedor.gerar(
            [f"{fonte.titulo} | {m['secao']}\n{texto}" for _, texto, m in registros],
            autorizar=lambda: self._autorizar_gravacao((fonte,), inicio))
        if len(vetores) != len(ids) or any(len(v) != self.provedor.dimensao for v in vetores):
            raise ErroIndice(f"{fonte.id}: quantidade ou dimensão de vetores inesperada.")
        with self._autorizar_gravacao((fonte,), inicio):
            acao = "atualizada" if anterior["ids"] else "indexada"
            return {"fonte_id": fonte.id, "acao": acao, "trechos": len(ids)}, (registros, vetores)

    def _escrever(self, candidata, fonte, conteudo, inicio):
        registros, vetores = conteudo
        for i in range(0, len(registros), LOTE):
            lote = registros[i:i + LOTE]
            with self._autorizar_gravacao((fonte,), inicio):
                candidata.upsert(ids=[r[0] for r in lote], embeddings=vetores[i:i + LOTE],
                                 documents=[r[1] for r in lote], metadatas=[r[2] for r in lote])

    def _gravar(self, candidata, documento, fonte, *, inicio):
        resultado, conteudo = self._preparar(candidata, documento, fonte, inicio)
        self._escrever(candidata, fonte, conteudo, inicio)
        return resultado

    def _atualizar(self, ativa, documentos, vigentes, inicio):
        """Prepara todas as fontes e publica as mudanças em uma única geração."""
        resultado, mudancas, falha = [], {}, None
        for d in documentos:
            fonte = vigentes[d.fonte_id]
            try:
                item, conteudo = self._preparar(ativa, d, fonte, inicio)
            except Exception as erro:
                falha = erro  # As fontes já prontas são publicadas, para não pagar de novo pelos vetores.
                break
            resultado.append(item)
            if conteudo:
                mudancas[fonte.id] = (fonte, conteudo)
        if mudancas:
            with self._candidata(ativa, lambda m: m["fonte_id"] not in mudancas) as (nova, esperados):
                for fonte, conteudo in mudancas.values():
                    self._escrever(nova, fonte, conteudo, inicio)
                    esperados[fonte.chave] = len(conteudo[0])
                self._validar_candidata(nova, esperados)
                with self._autorizar_gravacao([f for f, _ in mudancas.values()], inicio) as registro:
                    self._publicar(nova, registro)
            self._limpar_inativas(nova)
        if falha:
            raise falha
        return resultado

    def _expurgar(self, colecao, vigentes):
        """Publica uma geração só com as edições autorizadas e remove a anterior."""
        chaves = {f.chave for f in vigentes.values()}
        fora = Counter(m["fonte_id"] for m in colecao.get(include=["metadatas"])["metadatas"]
                       if m["fonte_chave"] not in chaves)
        if fora:
            with self._candidata(colecao, lambda m: m["fonte_chave"] in chaves) as (nova, esperados):
                self._validar_candidata(nova, esperados)
                with self.revogacoes.travada():
                    self._publicar(nova, self._estado_local()[1])
            colecao = nova
        # Alcança também o que uma queda anterior deixou em coleções fora de uso.
        if not self._limpar_inativas(colecao):
            raise ErroIndice("A remoção física não terminou; execute o expurgo outra vez.")
        return [{"fonte_id": f, "acao": "removida", "trechos": n} for f, n in sorted(fora.items())]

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
            return resultado + self._atualizar(self._colecao(), documentos, vigentes, inicio)

    @staticmethod
    def _validar_candidata(colecao, esperados):
        """Confere os trechos por edição antes de publicar."""
        if Counter(m["fonte_chave"] for m in colecao.get(include=["metadatas"])["metadatas"]) != esperados:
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
                self._validar_candidata(nova, Counter({planejadas[r["fonte_id"]].chave: r["trechos"]
                                                       for r in resultado}))
                with self._autorizar_gravacao(planejadas.values(), inicio) as registro:
                    self._publicar(nova, registro)
            except Exception:
                self._descartar_nao_publicada(nova)
                raise
            self._limpar_inativas(nova)
            return resultado

    def expurgar(self) -> list[dict]:
        """Remove fisicamente fontes sem autorização, sem precisar do pacote do acervo."""
        with self._escrita():
            with self.revogacoes.travada():
                referencia, registro = self._estado_local()
                vigentes = self._vigentes(registro)
                if referencia.ativa is None:
                    return []
                # Retirar conteúdo independe do modelo e da configuração da divisão.
                colecao = self._colecao_ativa(referencia, conferir_configuracao=False)
            return self._expurgar(colecao, vigentes)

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

    def buscar(self, consulta: str, *, servico, ano_letivo: int | None, top_k: int = 4,
               prazo: float | None = None) -> list[TrechoRecuperado]:
        """Trechos mais próximos no recorte autorizado, com nova conferência após o embedding."""
        if not consulta.strip():
            raise ValueError("A consulta está vazia.")
        if type(top_k) is not int or not 1 <= top_k <= 50:
            raise ValueError("top_k precisa ficar entre 1 e 50.")
        conferir_prazo(prazo)
        with self.revogacoes.travada():
            if self._recorte(servico, ano_letivo, 1) is None:
                return []

        @contextmanager
        def autorizar():
            with self.revogacoes.travada():
                conferir_prazo(prazo)
                if self._recorte(servico, ano_letivo, 1) is None:
                    raise _RecorteVazio
                yield

        try:
            opcoes = {"prazo": prazo} if prazo is not None else {}
            vetores = self.provedor.gerar([consulta], autorizar=autorizar, **opcoes)
        except _RecorteVazio:
            return []
        with self.revogacoes.travada():
            conferir_prazo(prazo)
            recorte = self._recorte(servico, ano_letivo, top_k)
            if recorte is None:
                return []
            colecao, fontes, filtro, total = recorte
            resposta = colecao.query(query_embeddings=vetores, n_results=total, where=filtro,
                                     include=["documents", "metadatas", "distances"])
            conferir_prazo(prazo)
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
            # A busca usa a descrição vigente da fonte, inclusive antes de reindexar.
            metadados = [
                {**f.model_dump(mode="json", exclude={"servicos"}), "servicos": sorted(f.servicos)}
                for _, f in sorted(fontes.items())
            ]
            return _digest([str(colecao.id), colecao.metadata["versao_indice"], servico, ano_letivo,
                            metadados, registro.marco().model_dump(mode="json")])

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
