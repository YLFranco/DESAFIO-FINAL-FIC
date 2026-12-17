"""API07: decisoes humanas, edicoes imutaveis e entrega transacional.

Actor e uma identidade resolvida pelo servidor, nunca um corpo HTTP. O servico
revalida cadastro e perfil no banco dentro da mesma transacao do efeito.
"""

from hashlib import sha256
from typing import Protocol
from uuid import uuid4

from pydantic import TypeAdapter
from sqlalchemy import func, select

from app.contracts.v1.base import HashSHA256, Identificador, Texto, Versao
from app.contracts.v1.enums import DecisaoRevisao, EstadoFonte, Perfil, Situacao
from app.contracts.v1.models import (
    MinutaIndividualV1, RelatorioGerencialV1, RespostaPublicaV1,
    RevisaoGerencialV1, RevisaoIndividualV1,
)
from app.persistence.models import (
    Anexo, EntregaGerencial, EntregaIndividual, Evento, RevisaoGerencial,
    RevisaoIndividual, Solicitacao, VersaoGerencial, VersaoIndividual,
)
from app.persistence.repository import (
    ConflitoPersistencia, PermissaoPersistencia, RegistroNaoEncontrado,
    RepositorioOperacional, agora, canonico, situacao_decidida,
)


class HumanActor(Protocol):
    id: str
    nome: str
    perfis: frozenset[Perfil]


def fingerprint(artefato):
    """Digest do conteudo imutavel; a decisao altera apenas estado e revisao."""
    payload = artefato.model_dump(mode="json") if hasattr(artefato, "model_dump") else dict(artefato)
    payload.pop("revisao", None)
    payload.pop("situacao", None)
    return sha256(canonico(payload).encode("utf-8")).hexdigest()


def fontes_publicaveis(minuta):
    if not minuta.fontes:
        raise ConflitoPersistencia("Aprovacao exige fonte com localizador")
    if any(f.estado != EstadoFonte.APROVADO or
           (f.ano_letivo is not None and f.ano_letivo != minuta.ano_letivo)
           for f in minuta.fontes):
        raise ConflitoPersistencia("Fonte nao autorizada ou de outro ciclo")


# Estas transicoes nao decidem nem entregam respostas. Revisar/liberar tem
# operacoes proprias e nao pode ser alcancado por uma alteracao generica de estado.
TRANSICOES_OPERACIONAIS = {
    Situacao.RECEBIDA: {Situacao.EM_PROCESSAMENTO},
    Situacao.EM_PROCESSAMENTO: {Situacao.AGUARDANDO_COMPLEMENTACAO, Situacao.ERRO_PROCESSAMENTO},
    Situacao.AGUARDANDO_COMPLEMENTACAO: {Situacao.EM_PROCESSAMENTO},
    Situacao.ERRO_PROCESSAMENTO: {Situacao.EM_PROCESSAMENTO},
    Situacao.EM_CORRECAO: {Situacao.EM_PROCESSAMENTO},
    Situacao.REPROVADA: {Situacao.EM_PROCESSAMENTO},
}

EVENTOS_DA_REVISAO = {
    "minuta_registrada": "Minuta encaminhada para revisão",
    "edicao_individual": "Nova versão editada",
    "decisao_humana_individual": "Decisão individual registrada",
    "resposta_entregue": "Resposta liberada ao titular",
}


def contexto_do_protocolo(eventos):
    pendencias, trilha = {}, []
    for evento in eventos:
        dados = evento.detalhes
        if evento.tipo in EVENTOS_DA_REVISAO:
            descricao = EVENTOS_DA_REVISAO[evento.tipo]
            if versao := dados.get("versao"):
                descricao += f" · versão {versao}"
            trilha.append({
                "instante": evento.instante, "autor_id": evento.ator_id, "referencia": f"EVT-{evento.id}",
                "descricao": descricao,
            })
        pendencia = dados.get("pendencia_id")
        if pendencia and dados.get("pendencia_acao") == "abertura":
            pendencias[pendencia] = {
                "id": pendencia, "descricao": "Complementação de documentos solicitada no protocolo.",
                "situacao": "aberta",
            }
        elif pendencia in pendencias and dados.get("pendencia_acao") == "resolucao":
            pendencias[pendencia]["situacao"] = "resolvida"
    return list(pendencias.values()), trilha


def pode_reprocessar_anexo(session, pedido, anexo_id):
    if pedido.situacao != Situacao.AGUARDANDO_REVISAO or anexo_id is None:
        return False
    anexo = session.get(Anexo, anexo_id)
    return anexo is not None and anexo.protocolo == pedido.protocolo and anexo.recebido_em > pedido.atualizada_em


def detalhes_transicao(session, pedido, anterior, destino):
    detalhes = dict(situacao_anterior=anterior, situacao_nova=destino,
                    categoria=pedido.categoria, versao_solicitacao=pedido.versao)
    if destino == Situacao.AGUARDANDO_COMPLEMENTACAO:
        detalhes.update(pendencia_id=f"{pedido.protocolo}:{pedido.versao}",
                        motivo="complementacao_documental", pendencia_acao="abertura")
    elif anterior == Situacao.AGUARDANDO_COMPLEMENTACAO and destino == Situacao.EM_PROCESSAMENTO:
        for evento in session.scalars(select(Evento).where(Evento.protocolo == pedido.protocolo).order_by(Evento.id.desc())):
            if evento.detalhes.get("pendencia_acao") == "abertura":
                detalhes.update(pendencia_id=evento.detalhes["pendencia_id"],
                                motivo=evento.detalhes["motivo"], pendencia_acao="resolucao")
                break
    return detalhes


class ServicoRevisao:
    def __init__(self, database, ator: HumanActor, *, fault_hook=None):
        self.database, self.ator = database, ator
        self._repo = RepositorioOperacional(database, fault_hook=fault_hook)

    def _permitir(self, session, gerencial=False):
        perfil = Perfil.GESTOR if gerencial else Perfil.REVISOR_INDIVIDUAL
        if perfil not in self.ator.perfis:
            raise PermissaoPersistencia("Perfil humano necessario")
        return self._repo._usuario(session, self.ator.id, perfil)

    def _executar(self, operacao, chave, payload, efeito, gerencial=False):
        return self._repo._idempotente(
            self.ator.id, "api07_" + operacao, chave, payload, efeito,
            preparar=lambda session: self._permitir(session, gerencial),
        )

    def _versao(self, session, artefato_id, versao, protocolo=None, gerencial=False):
        artefato_id = TypeAdapter(Identificador).validate_python(artefato_id)
        versao = TypeAdapter(Versao).validate_python(versao)
        classe = VersaoGerencial if gerencial else VersaoIndividual
        row = session.get(classe, (artefato_id, versao))
        if row is None or (not gerencial and row.protocolo != protocolo):
            raise RegistroNaoEncontrado("Artefato, protocolo e versao nao correspondem")
        where = classe.id == artefato_id if gerencial else classe.protocolo == protocolo
        if session.scalar(select(func.max(classe.versao)).where(where)) != versao:
            raise ConflitoPersistencia("Existe uma versao mais recente")
        return row

    def _conferir_hash(self, row, esperado):
        TypeAdapter(HashSHA256).validate_python(esperado)
        if fingerprint(row.payload) != esperado:
            raise ConflitoPersistencia("O conteudo mudou; consulte novamente a versao")

    def _mudar(self, session, pedido, destino, detalhes=None):
        anterior = pedido.situacao
        pedido.situacao, pedido.atualizada_em = destino, agora()
        pedido.versao += 1
        self._repo._evento(session, "situacao_alterada", protocolo=pedido.protocolo,
                           ator_id=self.ator.id, detalhes={
                               **detalhes_transicao(session, pedido, anterior, destino), **(detalhes or {})})

    def transicionar(self, protocolo, versao_solicitacao, destino, justificativa, chave):
        destino = Situacao(destino)
        versao_solicitacao = TypeAdapter(Versao).validate_python(versao_solicitacao)
        justificativa = TypeAdapter(Texto).validate_python(justificativa)
        payload = dict(protocolo=protocolo, versao_solicitacao=versao_solicitacao,
                       destino=destino, justificativa=justificativa)

        def efeito(session):
            pedido = self._repo._solicitacao(session, protocolo)
            if pedido.versao != versao_solicitacao or destino not in TRANSICOES_OPERACIONAIS.get(pedido.situacao, set()):
                raise ConflitoPersistencia("Estado anterior ou versao da solicitacao invalido")
            self._mudar(session, pedido, destino, {"justificativa": justificativa,
                                                 "origem": "transicao_humana"})
            return self._repo._solicitacao_contrato(pedido).model_dump(mode="json"), False

        return self._executar("transicionar", chave, payload, efeito)

    def consultar(self, artefato_id, versao, *, protocolo=None, gerencial=False):
        with self.database.session() as session:
            self._permitir(session, gerencial)
            row = self._versao(session, artefato_id, versao, protocolo, gerencial)
            return {"artefato": row.payload, "sha256": fingerprint(row.payload)}

    def listar_gerenciais(self):
        with self.database.session() as session:
            self._permitir(session, gerencial=True)
            tabela = VersaoGerencial
            vigentes = select(tabela.id, func.max(tabela.versao).label("versao")).group_by(tabela.id).subquery()
            consulta = (
                select(tabela.id, tabela.versao, tabela.payload["indicadores"]["recorte"])
                .join(vigentes, (tabela.id == vigentes.c.id) & (tabela.versao == vigentes.c.versao))
                .order_by(tabela.criado_em.desc(), tabela.id)
            )
            return {"relatorios": [
                {"id": identificador, "versao": versao, "recorte": recorte}
                for identificador, versao, recorte in session.execute(consulta)
            ]}

    def historico_gerencial(self, artefato_id):
        with self.database.session() as session:
            self._permitir(session, gerencial=True)
            versoes = session.scalars(
                select(VersaoGerencial).where(VersaoGerencial.id == artefato_id).order_by(VersaoGerencial.versao)
            ).all()
            if not versoes:
                raise RegistroNaoEncontrado("Relatorio nao encontrado")
            publicadas = dict(session.execute(
                select(EntregaGerencial.versao, EntregaGerencial.publicada_em)
                .where(EntregaGerencial.artefato_id == artefato_id)
            ).all())
            eventos = {
                (evento.tipo, evento.detalhes.get("versao")): evento
                for evento in session.scalars(select(Evento).where(
                    Evento.tipo.in_(("edicao_gerencial", "relatorio_publicado")),
                    Evento.detalhes["artefato_id"].as_string() == artefato_id,
                ))
            }
            registros = []
            for row in versoes:
                edicao = eventos.get(("edicao_gerencial", row.versao))
                publicacao = eventos.get(("relatorio_publicado", row.versao))
                registros.append({
                    "artefato": row.payload, "sha256": fingerprint(row.payload),
                    "editor_id": edicao.ator_id if edicao else None,
                    "justificativa_edicao": edicao.detalhes.get("justificativa") if edicao else None,
                    "publicada_em": publicadas.get(row.versao),
                    "publicada_por": publicacao.ator_id if publicacao else None,
                })
            return {"versoes": registros}

    def listar_individuais(self):
        with self.database.session() as session:
            self._permitir(session)
            tabela = VersaoIndividual
            vigentes = (select(tabela.protocolo, func.max(tabela.versao).label("versao"))
                        .group_by(tabela.protocolo).subquery())
            consulta = (
                select(tabela.protocolo, tabela.categoria, tabela.id, tabela.versao,
                       tabela.payload["situacao"].as_string(), Solicitacao.atualizada_em)
                .join(vigentes, (tabela.protocolo == vigentes.c.protocolo) & (tabela.versao == vigentes.c.versao))
                .join(Solicitacao, Solicitacao.protocolo == tabela.protocolo)
                .order_by(Solicitacao.atualizada_em.desc(), tabela.protocolo)
            )
            return {"itens": [
                {"protocolo": protocolo, "categoria": categoria, "artefato_id": artefato_id,
                 "versao": versao, "situacao": situacao, "atualizada_em": atualizada_em}
                for protocolo, categoria, artefato_id, versao, situacao, atualizada_em in session.execute(consulta)
            ]}

    def consultar_individual(self, protocolo):
        with self.database.session() as session:
            self._permitir(session)
            pedido = self._repo._solicitacao(session, protocolo)
            versoes = session.scalars(select(VersaoIndividual.payload).where(
                VersaoIndividual.protocolo == protocolo,
            ).order_by(VersaoIndividual.versao)).all()
            if not versoes:
                raise RegistroNaoEncontrado("Protocolo ainda sem minuta")
            anexos = session.scalars(select(Anexo.payload).where(Anexo.protocolo == protocolo)
                                     .order_by(Anexo.recebido_em, Anexo.id)).all()
            eventos = session.scalars(select(Evento).where(Evento.protocolo == protocolo).order_by(Evento.id))
            pendencias, trilha = contexto_do_protocolo(eventos)
            return {
                "solicitacao": self._repo._solicitacao_contrato(pedido),
                "anexos": anexos, "extracoes": self._repo.extracoes_vigentes(session, protocolo),
                "versoes": [{"artefato": dados, "sha256": fingerprint(dados)} for dados in versoes],
                "pendencias": pendencias, "trilha": sorted(trilha, key=lambda evento: evento["instante"]),
            }

    def revisar(self, artefato_id, versao, decisao, justificativa, esperado_sha256, chave,
                *, protocolo=None, gerencial=False):
        decisao = DecisaoRevisao(decisao)
        justificativa = TypeAdapter(Texto).validate_python(justificativa)
        payload = dict(artefato_id=artefato_id, versao=versao, protocolo=protocolo,
                       decisao=decisao, justificativa=justificativa, sha256=esperado_sha256)

        def efeito(session):
            row = self._versao(session, artefato_id, versao, protocolo, gerencial)
            self._conferir_hash(row, esperado_sha256)
            classe = RevisaoGerencial if gerencial else RevisaoIndividual
            contrato = RelatorioGerencialV1 if gerencial else MinutaIndividualV1
            atual = contrato.model_validate(row.payload)
            if atual.situacao != "aguardando_revisao" or session.get(classe, (artefato_id, versao)):
                raise ConflitoPersistencia("Versao ja possui decisao; edite para nova revisao")
            pedido = None if gerencial else self._repo._solicitacao(session, protocolo)
            if pedido is not None and pedido.situacao != Situacao.AGUARDANDO_REVISAO:
                raise ConflitoPersistencia("Solicitacao nao esta aguardando revisao")
            if not gerencial and decisao == DecisaoRevisao.APROVADA:
                fontes_publicaveis(atual)
            dados = dict(artefato_id=artefato_id, versao=versao, decisao=decisao,
                         justificativa=justificativa, revisor_id=self.ator.id, instante=agora())
            if not gerencial:
                dados["protocolo"] = protocolo
            revisao = (RevisaoGerencialV1 if gerencial else RevisaoIndividualV1)(**dados)
            snapshot = revisao.model_dump(mode="json")
            novo = contrato.model_validate(dict(row.payload, revisao=snapshot,
                                                situacao=situacao_decidida(decisao)))
            session.add(classe(**{k: v for k, v in revisao.model_dump().items()
                                  if k not in {"versao_contrato", "artefato", "justificativa"}}, payload=snapshot))
            row.payload = novo.model_dump(mode="json")
            self._repo._checkpoint(session, "apos_revisao")
            self._repo._evento(session, "decisao_humana_gerencial" if gerencial else "decisao_humana_individual",
                               protocolo=protocolo, ator_id=self.ator.id,
                               detalhes=dict(payload, revisor_nome=self.ator.nome))
            if pedido is not None:
                destino = (Situacao.AGUARDANDO_COMPLEMENTACAO if decisao == DecisaoRevisao.SOLICITAR_COMPLEMENTACAO
                           else Situacao(situacao_decidida(decisao)))
                self._mudar(session, pedido, destino, {"artefato_id": artefato_id, "versao": versao})
            return snapshot, False

        return self._executar("revisar_gerencial" if gerencial else "revisar_individual",
                              chave, payload, efeito, gerencial)

    def editar(self, artefato_id, versao, texto, esperado_sha256, chave,
               *, protocolo=None, gerencial=False, justificativa=None):
        texto = TypeAdapter(Texto).validate_python(texto)
        payload = dict(artefato_id=artefato_id, versao=versao, protocolo=protocolo,
                       texto=texto, sha256=esperado_sha256)
        if gerencial and justificativa is not None:
            payload["justificativa"] = TypeAdapter(Texto).validate_python(justificativa)

        def efeito(session):
            row = self._versao(session, artefato_id, versao, protocolo, gerencial)
            self._conferir_hash(row, esperado_sha256)
            contrato = RelatorioGerencialV1 if gerencial else MinutaIndividualV1
            classe = VersaoGerencial if gerencial else VersaoIndividual
            dados = dict(row.payload, versao=versao + 1, texto=texto,
                         revisao=None, situacao="aguardando_revisao")
            dados["criado_em" if gerencial else "criada_em"] = agora()
            novo = contrato.model_validate(dados)
            dados_row = dict(id=artefato_id, versao=novo.versao, payload=novo.model_dump(mode="json"))
            if gerencial:
                dados_row["criado_em"] = novo.criado_em
            else:
                pedido = self._repo._solicitacao(session, protocolo)
                if pedido.situacao not in {Situacao.AGUARDANDO_REVISAO, Situacao.APROVADA,
                                          Situacao.REPROVADA, Situacao.EM_CORRECAO, Situacao.RESPONDIDA}:
                    raise ConflitoPersistencia("Estado nao permite edicao de minuta")
                dados_row.update(protocolo=protocolo, categoria=novo.categoria,
                                 ano_letivo=novo.ano_letivo, criada_em=novo.criada_em)
                self._mudar(session, pedido, Situacao.AGUARDANDO_REVISAO,
                            {"artefato_id": artefato_id, "versao": novo.versao})
            session.add(classe(**dados_row))
            self._repo._checkpoint(session, "apos_nova_versao")
            detalhes = {"artefato_id": artefato_id, "versao": novo.versao}
            if "justificativa" in payload:
                detalhes["justificativa"] = payload["justificativa"]
            self._repo._evento(session, "edicao_gerencial" if gerencial else "edicao_individual",
                               protocolo=protocolo, ator_id=self.ator.id,
                               detalhes=detalhes)
            return {"artefato": novo.model_dump(mode="json"), "sha256": fingerprint(novo)}, False

        return self._executar("editar_gerencial" if gerencial else "editar_individual",
                              chave, payload, efeito, gerencial)

    def liberar(self, artefato_id, versao, esperado_sha256, chave, *, protocolo=None, gerencial=False):
        payload = dict(artefato_id=artefato_id, versao=versao, protocolo=protocolo, sha256=esperado_sha256)

        def efeito(session):
            row = self._versao(session, artefato_id, versao, protocolo, gerencial)
            self._conferir_hash(row, esperado_sha256)
            classe_revisao = RevisaoGerencial if gerencial else RevisaoIndividual
            decisao = session.get(classe_revisao, (artefato_id, versao))
            contrato = RelatorioGerencialV1 if gerencial else MinutaIndividualV1
            artefato = contrato.model_validate(row.payload)
            if (decisao is None or decisao.decisao != DecisaoRevisao.APROVADA or
                    artefato.revisao is None or artefato.revisao.model_dump(mode="json") != decisao.payload):
                raise ConflitoPersistencia("Liberacao exige revisao aprovada da mesma versao")
            tipo = "decisao_humana_gerencial" if gerencial else "decisao_humana_individual"
            eventos = session.scalars(select(Evento).where(Evento.tipo == tipo))
            if not any(e.detalhes.get("artefato_id") == artefato_id and e.detalhes.get("versao") == versao
                       and e.detalhes.get("decisao") == DecisaoRevisao.APROVADA
                       and e.ator_id == decisao.revisor_id
                       and e.detalhes.get("sha256") == fingerprint(artefato) for e in eventos):
                raise ConflitoPersistencia("Conteudo difere do snapshot conferido na decisao humana")
            classe = EntregaGerencial if gerencial else EntregaIndividual
            existente = session.scalar(select(classe).where(classe.artefato_id == artefato_id, classe.versao == versao))
            if existente is not None:
                return existente.payload, True
            instante = agora()
            resultado = dict(id=str(uuid4()), artefato_id=artefato_id, versao=versao)
            dados = dict(id=resultado["id"], artefato_id=artefato_id, versao=versao)
            if gerencial:
                if artefato.situacao != "aprovada":
                    raise ConflitoPersistencia("Relatorio nao esta aprovado")
                publicado = contrato.model_validate(dict(row.payload, situacao="publicada"))
                row.payload = publicado.model_dump(mode="json")
                resultado.update(relatorio=row.payload, publicada_em=instante.isoformat())
                dados["publicada_em"] = instante
            else:
                fontes_publicaveis(artefato)
                pedido = self._repo._solicitacao(session, protocolo)
                if pedido.situacao != Situacao.APROVADA:
                    raise ConflitoPersistencia("Solicitacao nao esta aprovada")
                resultado.update(protocolo=protocolo, titular_id=pedido.titular_id,
                                 resposta=RespostaPublicaV1.de_minuta(artefato).model_dump(mode="json"),
                                 entregue_em=instante.isoformat())
                dados.update(protocolo=protocolo, titular_id=pedido.titular_id, entregue_em=instante)
                self._mudar(session, pedido, Situacao.RESPONDIDA, {"artefato_id": artefato_id, "versao": versao})
            session.add(classe(**dados, payload=resultado))
            self._repo._checkpoint(session, "apos_entrega")
            self._repo._evento(session, "relatorio_publicado" if gerencial else "resposta_entregue",
                               protocolo=protocolo, ator_id=self.ator.id,
                               detalhes={"artefato_id": artefato_id, "versao": versao})
            return resultado, False

        return self._executar("liberar_gerencial" if gerencial else "liberar_individual",
                              chave, payload, efeito, gerencial)


class ServicoProcessamento:
    """Fronteira interna do worker; nao recebe perfil humano nem expoe revisao.

    Sem rota HTTP ate existir identidade de maquina. Nao repassar ServicoRevisao
    ou RepositorioOperacional ao agente/n8n como ferramenta.
    """

    def __init__(self, database):
        self._repo = RepositorioOperacional(database)

    def transicionar(self, protocolo, versao_solicitacao, destino):
        with self._repo.database.transaction() as session:
            return self.transicionar_na_sessao(session, protocolo, versao_solicitacao, destino)

    def transicionar_na_sessao(self, session, protocolo, versao_solicitacao, destino, *, anexo_novo=None):
        destino = Situacao(destino)
        versao_solicitacao = TypeAdapter(Versao).validate_python(versao_solicitacao)
        pedido = self._repo._solicitacao(session, protocolo)
        reprocessar = destino == Situacao.EM_PROCESSAMENTO and pode_reprocessar_anexo(session, pedido, anexo_novo)
        if pedido.versao != versao_solicitacao or (
            destino not in TRANSICOES_OPERACIONAIS.get(pedido.situacao, set()) and not reprocessar
        ):
            raise ConflitoPersistencia("Estado anterior ou versao da solicitacao invalido")
        anterior = pedido.situacao
        pedido.situacao, pedido.atualizada_em = destino, agora()
        pedido.versao += 1
        self._repo._evento(session, "processamento_alterado", protocolo=protocolo,
                           detalhes=detalhes_transicao(session, pedido, anterior, destino))
        return self._repo._solicitacao_contrato(pedido)

    def salvar_minuta(self, entrada):
        with self._repo.database.transaction() as session:
            return self.salvar_minuta_na_sessao(session, entrada)

    def salvar_minuta_na_sessao(self, session, entrada):
        entrada = MinutaIndividualV1.model_validate(entrada.model_dump())
        if entrada.revisao is not None or entrada.situacao != "aguardando_revisao":
            raise ConflitoPersistencia("Worker so produz minuta pendente")
        pedido = self._repo._solicitacao(session, entrada.protocolo)
        existente = session.get(VersaoIndividual, (entrada.id, entrada.versao))
        if existente is not None:
            if fingerprint(existente.payload) != fingerprint(entrada):
                raise ConflitoPersistencia("Versao existente possui outro conteudo imutavel")
            # Reenvio reconhece a gravacao original, mesmo apos decisao ou
            # nova versao; nao altera o estado atual nem reaplica efeitos.
            return MinutaIndividualV1.model_validate(existente.payload)
        if pedido.situacao != Situacao.EM_PROCESSAMENTO:
            raise ConflitoPersistencia("Solicitacao nao esta em processamento")
        maximo = session.scalar(select(func.max(VersaoIndividual.versao)).where(
            VersaoIndividual.protocolo == entrada.protocolo)) or 0
        serie = session.scalar(select(VersaoIndividual).where(VersaoIndividual.id == entrada.id))
        if (entrada.versao != maximo + 1 or
                (serie is not None and serie.protocolo != entrada.protocolo) or
                (entrada.categoria, entrada.ano_letivo) != (pedido.categoria, pedido.ano_letivo)):
            raise ConflitoPersistencia("Versao, protocolo ou ciclo da minuta invalido")
        session.add(VersaoIndividual(id=entrada.id, versao=entrada.versao,
                                     protocolo=entrada.protocolo, categoria=entrada.categoria,
                                     ano_letivo=entrada.ano_letivo, criada_em=entrada.criada_em,
                                     payload=entrada.model_dump(mode="json")))
        anterior = pedido.situacao
        pedido.situacao, pedido.atualizada_em = Situacao.AGUARDANDO_REVISAO, agora()
        pedido.versao += 1
        self._repo._evento(session, "minuta_registrada", protocolo=entrada.protocolo,
                           detalhes={"artefato_id": entrada.id, "versao": entrada.versao,
                                     "situacao_anterior": anterior, "situacao_nova": pedido.situacao,
                                     "categoria": pedido.categoria, "versao_solicitacao": pedido.versao})
        return entrada

    def salvar_relatorio(self, entrada):
        with self._repo.database.transaction() as session:
            return self.salvar_relatorio_na_sessao(session, entrada)

    def salvar_relatorio_na_sessao(self, session, entrada):
        """Operação interna para gravar o relatório e seu recibo na mesma transação."""
        entrada = RelatorioGerencialV1.model_validate(entrada.model_dump())
        if entrada.revisao is not None or entrada.situacao != "aguardando_revisao":
            raise ConflitoPersistencia("Worker so produz relatorio pendente")
        existente = session.get(VersaoGerencial, (entrada.id, entrada.versao))
        if existente is not None:
            if fingerprint(existente.payload) != fingerprint(entrada):
                raise ConflitoPersistencia("Versao existente possui outro conteudo imutavel")
            return RelatorioGerencialV1.model_validate(existente.payload)
        session.add(VersaoGerencial(id=entrada.id, versao=entrada.versao,
                                    payload=entrada.model_dump(mode="json"), criado_em=entrada.criado_em))
        self._repo._checkpoint(session, "apos_relatorio")
        self._repo._evento(session, "relatorio_registrado",
                           detalhes={"artefato_id": entrada.id, "versao": entrada.versao})
        return entrada
