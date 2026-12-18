"""Persistencia interna: o chamador confiavel integra autenticacao na API06.

Nao expor estes metodos diretamente por HTTP: IDs e papeis recebidos nao
autenticam uma pessoa. Efeitos e respostas idempotentes compartilham transacao.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from typing import Generic, TypeVar
from uuid import uuid4

from pydantic import TypeAdapter
from sqlalchemy import func, select

from app.contracts.v1.base import Identificador, Protocolo, Versao
from app.contracts.v1.enums import DecisaoRevisao, Perfil, Situacao, Vinculo
from app.contracts.v1.models import (
    AnexoV1, ExtracaoV1, MinutaIndividualV1, RelatorioGerencialV1,
    RespostaPublicaV1, RevisaoGerencialV1, RevisaoIndividualV1,
    SolicitacaoCriarV1, SolicitacaoV1,
)
from .database import Database
from .models import (
    Anexo, ContadorProtocolo, EntregaGerencial, EntregaIndividual, Evento,
    Extracao, Idempotencia, PapelUsuario, RevisaoGerencial, RevisaoIndividual,
    Solicitacao, Usuario, VersaoGerencial, VersaoIndividual, VinculoUsuario,
)

T = TypeVar("T")
IDENTIFICADOR = TypeAdapter(Identificador)
VERSAO = TypeAdapter(Versao)
PROTOCOLO = TypeAdapter(Protocolo)


class PersistenciaError(ValueError):
    """Erro de dominio interno; nao inclui payloads ou consultas SQL."""


class RegistroNaoEncontrado(PersistenciaError):
    pass


class ConflitoPersistencia(PersistenciaError):
    pass


class VinculoInvalido(PersistenciaError):
    pass


class PermissaoPersistencia(PersistenciaError):
    pass


@dataclass(frozen=True)
class ResultadoOperacao(Generic[T]):
    dados: T
    repetida: bool


def agora():
    return datetime.now(timezone.utc)


def canonico(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False)


def situacao_decidida(decisao):
    return {
        DecisaoRevisao.APROVADA: "aprovada",
        DecisaoRevisao.REPROVADA: "reprovada",
        DecisaoRevisao.SOLICITAR_CORRECAO: "em_correcao",
        DecisaoRevisao.SOLICITAR_COMPLEMENTACAO: "em_correcao",
    }[decisao]


class RepositorioOperacional:
    def __init__(self, database: Database, *, fault_hook=None, registrar_recebimentos=False,
                 autorizar_criacao=None, ao_criar_solicitacao=None):
        self.database = database
        self.fault_hook = fault_hook
        self.registrar_recebimentos = registrar_recebimentos
        self.autorizar_criacao = autorizar_criacao
        self.ao_criar_solicitacao = ao_criar_solicitacao

    def _recebimento(self, session, operacao, chave, resultado, repetida, ator_id):
        if self.registrar_recebimentos and operacao == "criar_solicitacao":
            self._evento(session, "solicitacao_recebida", protocolo=resultado["protocolo"],
                         ator_id=resultado["solicitante_id"],
                         detalhes={"chave_idempotencia": chave, "reenvio": repetida})

    def _checkpoint(self, session, nome):
        session.flush()
        if self.fault_hook is not None:
            self.fault_hook(nome)

    def _usuario(self, session, identificador, perfil=None):
        usuario = session.get(Usuario, identificador)
        if usuario is None or not usuario.ativo:
            raise PermissaoPersistencia("Usuario inexistente ou inativo")
        if perfil is not None and session.get(PapelUsuario, (identificador, perfil)) is None:
            raise PermissaoPersistencia("Perfil necessario nao cadastrado")
        return usuario

    def _solicitacao(self, session, protocolo):
        row = session.get(Solicitacao, protocolo)
        if row is None:
            raise RegistroNaoEncontrado("Solicitacao nao encontrada")
        return row

    def _evento(self, session, tipo, *, protocolo=None, ator_id=None, detalhes=None):
        session.add(Evento(protocolo=protocolo, ator_id=ator_id,
                           tipo=tipo, detalhes=detalhes or {}, instante=agora()))
        self._checkpoint(session, "apos_evento")

    def _idempotente(self, titular_id, operacao, chave, payload, efeito, *, preparar=None):
        chave = IDENTIFICADOR.validate_python(chave)
        digest = hashlib.sha256(canonico(payload).encode("utf-8")).hexdigest()
        with self.database.transaction() as session:
            self._usuario(session, titular_id)
            if preparar is not None:
                preparar(session)
            row = session.scalar(select(Idempotencia).where(
                Idempotencia.titular_id == titular_id,
                Idempotencia.operacao == operacao,
                Idempotencia.chave == chave,
            ))
            if row is not None:
                if row.payload_sha256 != digest:
                    raise ConflitoPersistencia("Chave de reenvio ja usada com outro conteudo")
                self._recebimento(session, operacao, chave, row.resultado, True, titular_id)
                return ResultadoOperacao(json.loads(canonico(row.resultado)), True)
            resultado, repetida = efeito(session)
            session.add(Idempotencia(
                titular_id=titular_id, operacao=operacao, chave=chave,
                payload_sha256=digest, resultado=resultado, concluida_em=agora(),
            ))
            self._checkpoint(session, "apos_idempotencia")
            self._recebimento(session, operacao, chave, resultado, repetida, titular_id)
            return ResultadoOperacao(resultado, repetida)

    def registrar_usuario(self, id, nome, perfis):
        """Provisionamento interno; nao cadastra identidade por requisicao publica."""
        id = IDENTIFICADOR.validate_python(id)
        if not isinstance(nome, str) or not nome.strip():
            raise PersistenciaError("Nome obrigatorio")
        perfis = {Perfil(perfil) for perfil in perfis}
        if not perfis:
            raise PersistenciaError("Ao menos um perfil deve ser definido")
        with self.database.transaction() as session:
            row = session.get(Usuario, id)
            if row is None:
                session.add(Usuario(id=id, nome=nome.strip(), ativo=True, criado_em=agora()))
                session.flush()
            elif row.nome != nome.strip() or not row.ativo:
                raise ConflitoPersistencia("Cadastro existente exige alteracao explicita")
            for perfil in perfis:
                if session.get(PapelUsuario, (id, perfil)) is None:
                    session.add(PapelUsuario(usuario_id=id, perfil=perfil))

    def registrar_vinculo(self, titular_id, solicitante_id, vinculo, *, verificado=False):
        vinculo = Vinculo(vinculo)
        if not isinstance(verificado, bool):
            raise VinculoInvalido("Verificacao exige booleano explicito")
        if (titular_id == solicitante_id) != (vinculo == Vinculo.ESTUDANTE_MAIOR):
            raise VinculoInvalido("Vinculo incompativel com titular e solicitante")
        with self.database.transaction() as session:
            self._usuario(session, titular_id)
            self._usuario(session, solicitante_id)
            row = session.get(VinculoUsuario, (titular_id, solicitante_id, vinculo))
            if row is None:
                session.add(VinculoUsuario(titular_id=titular_id, solicitante_id=solicitante_id,
                                          vinculo=vinculo, verificado=verificado, ativo=True))
            elif not row.ativo or row.verificado != verificado:
                raise ConflitoPersistencia("Vinculo existente exige revisao explicita")

    @staticmethod
    def _solicitacao_contrato(row):
        return SolicitacaoV1.model_validate({name: getattr(row, name) for name in (
            "titular_id", "solicitante_id", "vinculo", "mensagem", "categoria", "ano_letivo",
            "chave_idempotencia", "protocolo", "situacao", "versao", "criada_em", "atualizada_em",
        )})

    def criar_solicitacao(self, entrada):
        entrada = SolicitacaoCriarV1.model_validate(entrada.model_dump())

        def preparar(session):
            # A fronteira HTTP revalida sua credencial antes de efeitos ou replay.
            # Chamadores internos mantem a interface e sua autorizacao existente.
            if self.autorizar_criacao is not None:
                self.autorizar_criacao(session, entrada)
            self._usuario(session, entrada.solicitante_id)
            link = session.get(VinculoUsuario, (entrada.titular_id, entrada.solicitante_id, entrada.vinculo))
            if link is None or not link.ativo or not link.verificado:
                raise VinculoInvalido("Vinculo ainda nao verificado")

        def efeito(session):
            contador = session.get(ContadorProtocolo, "solicitacao")
            if contador is None:
                contador = ContadorProtocolo(nome="solicitacao", valor=0)
                session.add(contador)
            contador.valor += 1
            numero = contador.valor
            instante = agora()
            row = Solicitacao(
                **entrada.model_dump(exclude={"versao_contrato"}),
                protocolo=f"LAB-EDU-{numero:04d}", numero=numero,
                situacao=Situacao.RECEBIDA, versao=1,
                criada_em=instante, atualizada_em=instante,
            )
            session.add(row)
            self._checkpoint(session, "apos_solicitacao")
            self._evento(session, "solicitacao_criada", protocolo=row.protocolo,
                         ator_id=entrada.solicitante_id,
                         detalhes={"categoria": entrada.categoria, "situacao_nova": Situacao.RECEBIDA})
            if self.ao_criar_solicitacao is not None:
                self.ao_criar_solicitacao(session, row)
            return self._solicitacao_contrato(row).model_dump(mode="json"), False

        result = self._idempotente(entrada.titular_id, "criar_solicitacao", entrada.chave_idempotencia,
                                  entrada.model_dump(mode="json"), efeito, preparar=preparar)
        return ResultadoOperacao(SolicitacaoV1.model_validate(result.dados), result.repetida)

    def obter_solicitacao(self, protocolo):
        with self.database.session() as session:
            return self._solicitacao_contrato(self._solicitacao(session, protocolo))

    def _obter_snapshot(self, classe, chave, contrato):
        with self.database.session() as session:
            row = session.get(classe, chave)
            if row is None:
                raise RegistroNaoEncontrado("Registro nao encontrado")
            return contrato.model_validate(row.payload)

    def obter_anexo(self, id):
        return self._obter_snapshot(Anexo, id, AnexoV1)

    def obter_extracao(self, id):
        return self._obter_snapshot(Extracao, id, ExtracaoV1)

    @staticmethod
    def extracoes_vigentes(session, protocolo):
        consulta = (select(Extracao).join(Anexo, Anexo.id == Extracao.anexo_id)
                    .where(Anexo.protocolo == protocolo).order_by(Extracao.versao))
        ultimas = {linha.anexo_id: linha.payload for linha in session.scalars(consulta)}
        return [ExtracaoV1.model_validate(payload) for payload in ultimas.values()]

    def obter_minuta(self, id, versao):
        return self._obter_snapshot(VersaoIndividual, (IDENTIFICADOR.validate_python(id),
                                                      VERSAO.validate_python(versao)), MinutaIndividualV1)

    def obter_relatorio(self, id, versao):
        return self._obter_snapshot(VersaoGerencial, (IDENTIFICADOR.validate_python(id),
                                                     VERSAO.validate_python(versao)), RelatorioGerencialV1)

    @staticmethod
    def _igual_ou_conflito(row, payload):
        if row.payload != payload:
            raise ConflitoPersistencia("Registro ou versao existente possui outro conteudo")

    def adicionar_anexo(self, entrada):
        entrada = AnexoV1.model_validate(entrada.model_dump())
        payload = entrada.model_dump(mode="json")
        with self.database.transaction() as session:
            self._solicitacao(session, entrada.protocolo)
            existente = session.get(Anexo, entrada.id)
            if existente is not None:
                self._igual_ou_conflito(existente, payload)
                return entrada
            session.add(Anexo(id=entrada.id, protocolo=entrada.protocolo, formato=entrada.formato,
                              sha256=entrada.sha256, tamanho_bytes=entrada.tamanho_bytes,
                              recebido_em=entrada.recebido_em, payload=payload))
            session.flush()
            self._evento(session, "anexo_registrado", protocolo=entrada.protocolo,
                         detalhes={"anexo_id": entrada.id})
        return entrada

    def salvar_extracao(self, entrada):
        with self.database.transaction() as session:
            return self.salvar_extracao_na_sessao(session, entrada)

    def salvar_extracao_na_sessao(self, session, entrada):
        entrada = ExtracaoV1.model_validate(entrada.model_dump())
        payload = entrada.model_dump(mode="json")
        anexo = session.get(Anexo, entrada.anexo_id)
        if anexo is None or anexo.formato != entrada.formato:
            raise RegistroNaoEncontrado("Anexo e formato correspondentes nao encontrados")
        existente = session.get(Extracao, entrada.id)
        if existente is not None:
            self._igual_ou_conflito(existente, payload)
            return entrada
        if session.scalar(select(Extracao).where(Extracao.anexo_id == entrada.anexo_id,
                                                 Extracao.versao == entrada.versao)) is not None:
            raise ConflitoPersistencia("Versao de extracao ja registrada")
        session.add(Extracao(id=entrada.id, anexo_id=entrada.anexo_id, formato=entrada.formato,
                             versao=entrada.versao, payload=payload, extraida_em=entrada.extraida_em))
        session.flush()
        self._evento(session, "extracao_registrada", protocolo=anexo.protocolo,
                     detalhes={"extracao_id": entrada.id, "versao": entrada.versao})
        return entrada

    def salvar_minuta(self, entrada):
        entrada = MinutaIndividualV1.model_validate(entrada.model_dump())
        if entrada.revisao is not None or entrada.situacao != "aguardando_revisao":
            raise ConflitoPersistencia("Nova minuta deve aguardar revisao separada")
        payload = entrada.model_dump(mode="json")
        with self.database.transaction() as session:
            pedido = self._solicitacao(session, entrada.protocolo)
            if (entrada.categoria, entrada.ano_letivo) != (pedido.categoria, pedido.ano_letivo):
                raise ConflitoPersistencia("Minuta deve preservar servico e ciclo da solicitacao")
            existente = session.get(VersaoIndividual, (entrada.id, entrada.versao))
            if existente is not None:
                self._igual_ou_conflito(existente, payload)
                return entrada
            mesma_versao = session.scalar(select(VersaoIndividual).where(
                VersaoIndividual.protocolo == entrada.protocolo, VersaoIndividual.versao == entrada.versao))
            if mesma_versao is not None:
                raise ConflitoPersistencia("Versao deste protocolo ja pertence a outra minuta")
            outra = session.scalar(select(VersaoIndividual).where(VersaoIndividual.id == entrada.id))
            if outra is not None and outra.protocolo != entrada.protocolo:
                raise ConflitoPersistencia("Serie de versoes pertence a outro protocolo")
            session.add(VersaoIndividual(id=entrada.id, versao=entrada.versao,
                                         protocolo=entrada.protocolo, categoria=entrada.categoria,
                                         ano_letivo=entrada.ano_letivo, payload=payload,
                                         criada_em=entrada.criada_em))
            session.flush()
            self._evento(session, "minuta_registrada", protocolo=entrada.protocolo,
                         detalhes={"artefato_id": entrada.id, "versao": entrada.versao})
        return entrada

    def salvar_relatorio(self, entrada):
        entrada = RelatorioGerencialV1.model_validate(entrada.model_dump())
        if entrada.revisao is not None or entrada.situacao != "aguardando_revisao":
            raise ConflitoPersistencia("Novo relatorio deve aguardar revisao separada")
        payload = entrada.model_dump(mode="json")
        with self.database.transaction() as session:
            existente = session.get(VersaoGerencial, (entrada.id, entrada.versao))
            if existente is not None:
                self._igual_ou_conflito(existente, payload)
                return entrada
            session.add(VersaoGerencial(id=entrada.id, versao=entrada.versao,
                                        payload=payload, criado_em=entrada.criado_em))
            session.flush()
            self._evento(session, "relatorio_registrado",
                         detalhes={"artefato_id": entrada.id, "versao": entrada.versao})
        return entrada

    def _salvar_revisao(self, entrada, *, gerencial):
        contrato = RevisaoGerencialV1 if gerencial else RevisaoIndividualV1
        entrada = contrato.model_validate(entrada.model_dump())
        classe = RevisaoGerencial if gerencial else RevisaoIndividual
        classe_versao = VersaoGerencial if gerencial else VersaoIndividual
        contrato_versao = RelatorioGerencialV1 if gerencial else MinutaIndividualV1
        perfil = Perfil.GESTOR if gerencial else Perfil.REVISOR_INDIVIDUAL
        payload = entrada.model_dump(mode="json")
        with self.database.transaction() as session:
            self._usuario(session, entrada.revisor_id, perfil)
            versao = session.get(classe_versao, (entrada.artefato_id, entrada.versao))
            if versao is None or (not gerencial and versao.protocolo != entrada.protocolo):
                raise RegistroNaoEncontrado("Artefato, versao e protocolo nao correspondem")
            existente = session.get(classe, (entrada.artefato_id, entrada.versao))
            if existente is not None:
                self._igual_ou_conflito(existente, payload)
                return entrada
            escopo = (classe_versao.id == entrada.artefato_id if gerencial else
                      classe_versao.protocolo == entrada.protocolo)
            vigente = session.scalar(select(func.max(classe_versao.versao)).where(escopo))
            if entrada.versao != vigente:
                raise ConflitoPersistencia("Revisao exige a versao mais recente")
            novo = dict(versao.payload, revisao=payload,
                        situacao=situacao_decidida(entrada.decisao))
            atualizado = contrato_versao.model_validate(novo)
            dados = dict(artefato_id=entrada.artefato_id, versao=entrada.versao,
                         revisor_id=entrada.revisor_id, perfil=perfil, decisao=entrada.decisao,
                         instante=entrada.instante, payload=payload)
            if not gerencial:
                dados["protocolo"] = entrada.protocolo
            session.add(classe(**dados))
            versao.payload = atualizado.model_dump(mode="json")
            session.flush()
            self._evento(session, "revisao_gerencial" if gerencial else "revisao_individual",
                         protocolo=None if gerencial else entrada.protocolo,
                         ator_id=entrada.revisor_id,
                         detalhes={"artefato_id": entrada.artefato_id, "versao": entrada.versao})
        return entrada

    def salvar_revisao_individual(self, entrada):
        return self._salvar_revisao(entrada, gerencial=False)

    def salvar_revisao_gerencial(self, entrada):
        return self._salvar_revisao(entrada, gerencial=True)

    def entregar_individual(self, protocolo, artefato_id, versao, chave_idempotencia, *, titular_id):
        protocolo = PROTOCOLO.validate_python(protocolo)
        artefato_id = IDENTIFICADOR.validate_python(artefato_id)
        versao = VERSAO.validate_python(versao)
        titular_id = IDENTIFICADOR.validate_python(titular_id)
        payload = dict(protocolo=protocolo, artefato_id=artefato_id, versao=versao, titular_id=titular_id)

        def preparar(session):
            if self._solicitacao(session, protocolo).titular_id != titular_id:
                raise PermissaoPersistencia("Entrega pertence a outro titular")

        def efeito(session):
            row = session.get(VersaoIndividual, (artefato_id, versao))
            decisao = session.get(RevisaoIndividual, (artefato_id, versao))
            if row is None or row.protocolo != protocolo:
                raise RegistroNaoEncontrado("Minuta e protocolo nao correspondem")
            vigente = session.scalar(select(func.max(VersaoIndividual.versao)).where(
                VersaoIndividual.protocolo == protocolo))
            if versao != vigente:
                raise ConflitoPersistencia("Existe uma versao individual mais recente")
            if decisao is None or decisao.decisao != DecisaoRevisao.APROVADA:
                raise ConflitoPersistencia("Entrega exige revisao aprovada da mesma versao")
            minuta = MinutaIndividualV1.model_validate(row.payload)
            if minuta.revisao is None or minuta.revisao.model_dump(mode="json") != decisao.payload:
                raise ConflitoPersistencia("Snapshot nao corresponde a revisao persistida")
            resposta = RespostaPublicaV1.de_minuta(minuta).model_dump(mode="json")
            existente = session.scalar(select(EntregaIndividual).where(
                EntregaIndividual.artefato_id == artefato_id, EntregaIndividual.versao == versao))
            if existente is not None:
                return existente.payload, True
            instante = agora()
            resultado = dict(id=str(uuid4()), **payload, resposta=resposta, entregue_em=instante.isoformat())
            session.add(EntregaIndividual(id=resultado["id"], artefato_id=artefato_id, versao=versao,
                                         protocolo=protocolo, titular_id=titular_id,
                                         payload=resultado, entregue_em=instante))
            pedido = self._solicitacao(session, protocolo)
            pedido.situacao = Situacao.RESPONDIDA
            pedido.versao += 1
            pedido.atualizada_em = instante
            self._checkpoint(session, "apos_entrega")
            self._evento(session, "resposta_entregue", protocolo=protocolo,
                         detalhes={"artefato_id": artefato_id, "versao": versao})
            return resultado, False

        return self._idempotente(titular_id, "entregar_individual", chave_idempotencia,
                                 payload, efeito, preparar=preparar)

    def publicar_gerencial(self, artefato_id, versao, chave_idempotencia, *, ator_id):
        artefato_id = IDENTIFICADOR.validate_python(artefato_id)
        versao = VERSAO.validate_python(versao)
        ator_id = IDENTIFICADOR.validate_python(ator_id)
        payload = dict(artefato_id=artefato_id, versao=versao)

        def preparar(session):
            self._usuario(session, ator_id, Perfil.GESTOR)

        def efeito(session):
            row = session.get(VersaoGerencial, (artefato_id, versao))
            decisao = session.get(RevisaoGerencial, (artefato_id, versao))
            if row is None:
                raise RegistroNaoEncontrado("Relatorio nao encontrado")
            vigente = session.scalar(select(func.max(VersaoGerencial.versao)).where(
                VersaoGerencial.id == artefato_id))
            if versao != vigente:
                raise ConflitoPersistencia("Existe uma versao gerencial mais recente")
            if decisao is None or decisao.decisao != DecisaoRevisao.APROVADA:
                raise ConflitoPersistencia("Publicacao exige revisao gerencial aprovada")
            relatorio = RelatorioGerencialV1.model_validate(row.payload)
            if relatorio.revisao is None or relatorio.revisao.model_dump(mode="json") != decisao.payload:
                raise ConflitoPersistencia("Snapshot gerencial nao corresponde a revisao persistida")
            existente = session.scalar(select(EntregaGerencial).where(
                EntregaGerencial.artefato_id == artefato_id, EntregaGerencial.versao == versao))
            if existente is not None:
                return existente.payload, True
            publicado = RelatorioGerencialV1.model_validate(dict(row.payload, situacao="publicada"))
            instante = agora()
            resultado = dict(id=str(uuid4()), **payload, relatorio=publicado.model_dump(mode="json"),
                             publicada_em=instante.isoformat())
            session.add(EntregaGerencial(id=resultado["id"], artefato_id=artefato_id,
                                         versao=versao, payload=resultado, publicada_em=instante))
            row.payload = publicado.model_dump(mode="json")
            self._checkpoint(session, "apos_entrega")
            self._evento(session, "relatorio_publicado", ator_id=ator_id, detalhes=payload)
            return resultado, False

        return self._idempotente(ator_id, "publicar_gerencial", chave_idempotencia,
                                 payload, efeito, preparar=preparar)

    def listar_eventos(self, protocolo=None):
        with self.database.session() as session:
            query = select(Evento).order_by(Evento.instante, Evento.id)
            if protocolo is not None:
                query = query.where(Evento.protocolo == protocolo)
            return [dict(id=row.id, protocolo=row.protocolo, ator_id=row.ator_id,
                         tipo=row.tipo, detalhes=row.detalhes, instante=row.instante.isoformat())
                    for row in session.scalars(query)]
