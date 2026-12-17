"""API08: checkpoint e efeito SQL na mesma transacao, sem payload no log.

A chave logica da etapa e (execucao_id, etapa), global ao banco operacional.
Somente callbacks internos confiaveis; nao recupera efeitos externos do n8n.
"""

from dataclasses import dataclass
from hashlib import sha256
from time import monotonic
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, StringConstraints, field_validator, model_validator
from sqlalchemy import and_, event, or_, select

from app.contracts.v1.base import HashSHA256, ModeloEstrito, Protocolo, Versao
from app.contracts.v1.enums import Perfil
from app.persistence.models import Evento, PapelUsuario, Solicitacao, Usuario, VersaoGerencial
from app.persistence.repository import (
    ConflitoPersistencia, PermissaoPersistencia, RegistroNaoEncontrado, agora, canonico,
)
from .audit_metadata import technical_reference
from .fila_workflows import ETAPA_GERACAO_MINUTA, execucoes_da_minuta

TIPO_EVENTO = "auditoria_etapa"
AUDITORIA_TENTATIVA = "auditoria_tentativa_workflow"
Referencia = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128,
                                             pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$"),
                       AfterValidator(technical_reference)]
NomeTecnico = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80,
                                              pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"),
                       AfterValidator(technical_reference)]
Ferramenta = Literal["extracao", "ocr", "rag", "analise_documental", "geracao_minuta",
                     "indicadores", "relatorio", "processamento", "validacao"]


class EtapaEntrada(ModeloEstrito):
    execucao_id: Referencia
    etapa: NomeTecnico
    ferramenta: Ferramenta
    entrada_sha256: HashSHA256
    protocolo: Protocolo | None = None
    relatorio_id: Referencia | None = None
    relatorio_versao: Versao | None = None
    ator_id: Referencia | None = None
    fontes_ids: list[Referencia] = Field(default_factory=list, max_length=100)
    modelo: NomeTecnico | None = None
    versao_prompt: NomeTecnico | None = None

    @field_validator("fontes_ids")
    @classmethod
    def referencias_unicas(cls, value):
        if len(value) != len(set(value)):
            raise ValueError("Referencias de fonte invalidas")
        return sorted(value)

    @model_validator(mode="after")
    def escopo(self) -> Self:
        if (self.relatorio_id is None) != (self.relatorio_versao is None):
            raise ValueError("Relatorio exige id e versao")
        if (self.protocolo is None) == (self.relatorio_id is None):
            raise ValueError("Etapa deve referenciar um protocolo ou um relatorio")
        return self


class DetalhesAuditoria(ModeloEstrito):
    execucao_id: Referencia
    etapa: NomeTecnico
    ferramenta: Ferramenta
    fontes_ids: list[Referencia]
    modelo: NomeTecnico | None
    versao_prompt: NomeTecnico | None
    entrada_sha256: HashSHA256
    payload_sha256: HashSHA256
    relatorio_id: Referencia | None
    relatorio_versao: Versao | None
    duracao_ms: Annotated[int, Field(strict=True, ge=0)]
    resultado: Literal["concluida", "falha"]
    erro_codigo: Literal["FALHA_ETAPA"] | None

    @model_validator(mode="after")
    def coerencia(self) -> Self:
        if (self.resultado == "falha") != (self.erro_codigo is not None):
            raise ValueError("Erro deve corresponder ao resultado da etapa")
        return self


class DetalhesTentativaWorkflow(ModeloEstrito):
    execucao_id: Referencia
    ferramenta: Ferramenta
    chamada: Annotated[int, Field(strict=True, ge=1)]
    tentativa: Annotated[int, Field(strict=True, ge=1)]
    duracao_ms: Annotated[int, Field(strict=True, ge=0)]
    resultado: Literal["concluida", "falha"]
    erro: Literal["banco_ocupado", "timeout", "limite_provedor", "prazo_excedido", "falha_permanente"] | None
    fontes_ids: list[Referencia] = Field(max_length=100)
    modelo: NomeTecnico | None
    versao_prompt: NomeTecnico | None
    tokens_consumidos: Annotated[int, Field(strict=True, ge=0)] | None

    @model_validator(mode="after")
    def coerencia(self) -> Self:
        if (self.resultado == "falha") != (self.erro is not None):
            raise ValueError("Erro deve corresponder ao resultado da tentativa")
        return self


class FalhaEtapa(RuntimeError):
    """Callback SQL revertido; mensagem nao inclui a excecao original."""


class _FalhaCallback(Exception):
    pass


@dataclass(frozen=True)
class ResultadoEtapa:
    evento_id: int
    execucao_id: str
    etapa: str
    repetida: bool


def _digest_entrada(entrada: EtapaEntrada) -> str:
    return sha256(canonico(entrada.model_dump(mode="json")).encode("utf-8")).hexdigest()


class ServicoAuditoria:
    def __init__(self, database):
        self.database = database

    def _eventos_etapa(self, session, entrada):
        return list(session.scalars(select(Evento).where(
            Evento.tipo == TIPO_EVENTO,
            Evento.detalhes["execucao_id"].as_string() == entrada.execucao_id,
            Evento.detalhes["etapa"].as_string() == entrada.etapa,
        ).order_by(Evento.id)))

    def _conferir(self, registros, digest):
        for registro in registros:
            detalhes = DetalhesAuditoria.model_validate(registro.detalhes)
            if detalhes.payload_sha256 != digest:
                raise ConflitoPersistencia("Chave da etapa ja usada com outra entrada ou contexto")

    def _contexto(self, session, entrada, *, exigir_relatorio=True):
        if entrada.protocolo is not None and session.get(Solicitacao, entrada.protocolo) is None:
            raise RegistroNaoEncontrado("Solicitacao nao encontrada")
        if entrada.ator_id is not None:
            ator = session.get(Usuario, entrada.ator_id)
            if ator is None or not ator.ativo:
                raise PermissaoPersistencia("Ator inexistente ou inativo")
        if exigir_relatorio and entrada.relatorio_id is not None:
            if session.get(VersaoGerencial, (entrada.relatorio_id, entrada.relatorio_versao)) is None:
                raise RegistroNaoEncontrado("Versao gerencial nao encontrada")

    def _registrar(self, session, entrada, digest, duracao, resultado):
        detalhes = DetalhesAuditoria(
            **entrada.model_dump(exclude={"protocolo", "ator_id"}),
            payload_sha256=digest, duracao_ms=duracao, resultado=resultado,
            erro_codigo="FALHA_ETAPA" if resultado == "falha" else None,
        )
        row = Evento(protocolo=entrada.protocolo, ator_id=entrada.ator_id,
                     tipo=TIPO_EVENTO, instante=agora(), detalhes=detalhes.model_dump(mode="json"))
        session.add(row)
        session.flush()
        return row.id

    def registrar_resultado_na_sessao(
        self, session, entrada: EtapaEntrada, *, duracao_ms: int, resultado: Literal["concluida", "falha"],
    ) -> None:
        """Anexa a auditoria a uma operação que já administra a própria transação."""
        self._contexto(session, entrada, exigir_relatorio=resultado == "concluida")
        digest = _digest_entrada(entrada)
        registros = self._eventos_etapa(session, entrada)
        self._conferir(registros, digest)
        if not any(registro.detalhes["resultado"] == "concluida" for registro in registros):
            self._registrar(session, entrada, digest, duracao_ms, resultado)

    def _registrar_falha(self, entrada, digest, inicio):
        with self.database.transaction() as session:
            self._contexto(session, entrada, exigir_relatorio=False)
            registros = self._eventos_etapa(session, entrada)
            self._conferir(registros, digest)
            concluida = next((r for r in registros if r.detalhes["resultado"] == "concluida"), None)
            if concluida is not None:
                # Outro concorrente concluiu no intervalo apos nosso rollback.
                # Nao cria falha posterior que obscureceria esse checkpoint.
                return ResultadoEtapa(concluida.id, entrada.execucao_id, entrada.etapa, True)
            self._registrar(session, entrada, digest, int((monotonic() - inicio) * 1000), "falha")
        return None

    def executar_etapa(self, entrada: EtapaEntrada, efeito_sql):
        """Efeito deve usar somente a Session recebida, sem commit/rollback ou I/O.

        O retorno do callback e ignorado: nenhum resultado/payload e serializado
        no log. entrada_sha256 deve identificar a entrada real no chamador.
        """
        entrada = EtapaEntrada.model_validate(entrada.model_dump() if isinstance(entrada, EtapaEntrada) else entrada)
        digest = _digest_entrada(entrada)
        inicio = monotonic()
        try:
            with self.database.transaction() as session:
                self._contexto(session, entrada, exigir_relatorio=False)
                registros = self._eventos_etapa(session, entrada)
                self._conferir(registros, digest)
                concluida = next((r for r in registros if r.detalhes["resultado"] == "concluida"), None)
                if concluida is not None:
                    return ResultadoEtapa(concluida.id, entrada.execucao_id, entrada.etapa, True)
                transacao = session.get_transaction()
                connection = session.connection()
                transacao_sql = connection.get_transaction()
                encerramento_indevido = False
                def nao_commit(_session):
                    nonlocal encerramento_indevido
                    encerramento_indevido = True
                    raise RuntimeError("Callback nao pode encerrar a transacao")
                event.listen(session, "before_commit", nao_commit)
                event.listen(connection, "commit", nao_commit)
                event.listen(connection, "rollback", nao_commit)
                try:
                    efeito_sql(session)
                    if (session.get_transaction() is not transacao or
                            connection.get_transaction() is not transacao_sql):
                        raise RuntimeError("Callback encerrou a transacao")
                    session.flush()
                    self._contexto(session, entrada)
                except Exception:
                    raise _FalhaCallback() from None
                finally:
                    event.remove(session, "before_commit", nao_commit)
                    event.remove(connection, "commit", nao_commit)
                    event.remove(connection, "rollback", nao_commit)
                    if encerramento_indevido:
                        # Com os guards removidos, fecha/reverte a conexao caso
                        # SQLAlchemy tenha desassociado a RootTransaction.
                        session.invalidate()
                event_id = self._registrar(session, entrada, digest, int((monotonic() - inicio) * 1000), "concluida")
                return ResultadoEtapa(event_id, entrada.execucao_id, entrada.etapa, False)
        except _FalhaCallback:
            # A transacao anterior ja foi revertida. A falha nao e checkpoint de
            # sucesso, portanto um reenvio pode executar esta etapa novamente.
            concluida = self._registrar_falha(entrada, digest, inicio)
            if concluida is not None:
                return concluida
            raise FalhaEtapa("Etapa revertida; reenvie a mesma entrada para retomar") from None

    def listar(self, ator, *, protocolo=None, relatorio_id=None, relatorio_versao=None, apos_id=0, limite=100):
        """Consulta restrita: nenhuma projecao de auditoria publica ao cidadao."""
        if (protocolo is None) == (relatorio_id is None):
            raise ValueError("Escolha um unico escopo")
        if isinstance(apos_id, bool) or not isinstance(apos_id, int) or apos_id < 0:
            raise ValueError("Cursor invalido")
        if isinstance(limite, bool) or not isinstance(limite, int) or not 1 <= limite <= 100:
            raise ValueError("Limite deve estar entre 1 e 100")
        perfil = Perfil.REVISOR_INDIVIDUAL if protocolo is not None else Perfil.GESTOR
        with self.database.session() as session:
            usuario = session.get(Usuario, ator.id)
            if (perfil not in ator.perfis or usuario is None or not usuario.ativo or
                    session.get(PapelUsuario, (ator.id, perfil)) is None):
                raise PermissaoPersistencia("Perfil humano necessario")
            query = select(Evento).where(Evento.id > apos_id)
            if protocolo is not None:
                if session.get(Solicitacao, protocolo) is None:
                    raise RegistroNaoEncontrado("Solicitacao nao encontrada")
                query = query.where(Evento.protocolo == protocolo,
                                    Evento.tipo.in_((TIPO_EVENTO, AUDITORIA_TENTATIVA)))
            else:
                if relatorio_versao is None:
                    raise RegistroNaoEncontrado("Versao gerencial nao encontrada")
                detalhes = Evento.detalhes
                relatorio = detalhes["relatorio_id"].as_string() == relatorio_id
                execucoes = execucoes_da_minuta(session, relatorio_id, relatorio_versao)
                if execucoes:
                    # A falha mantém a referência usada na tentativa. O recibo
                    # associa essa tentativa à minuta produzida em outra sessão.
                    falha_da_geracao = and_(
                        detalhes["etapa"].as_string() == ETAPA_GERACAO_MINUTA,
                        detalhes["resultado"].as_string() == "falha",
                        detalhes["execucao_id"].as_string().in_(execucoes),
                    )
                    relatorio = or_(relatorio, falha_da_geracao)
                escopo = (Evento.tipo == TIPO_EVENTO, Evento.protocolo.is_(None), relatorio,
                          detalhes["relatorio_versao"].as_integer() == relatorio_versao)
                query = query.where(*escopo)
                # Uma falha na geracao pode preceder a criacao do relatorio.
                # Preserva consulta da referencia reservada quando ha evidencia.
                existente = session.scalar(select(Evento.id).where(*escopo).limit(1))
                if existente is None and session.get(VersaoGerencial, (relatorio_id, relatorio_versao)) is None:
                    raise RegistroNaoEncontrado("Versao gerencial nao encontrada")
            modelos = {TIPO_EVENTO: DetalhesAuditoria, AUDITORIA_TENTATIVA: DetalhesTentativaWorkflow}
            return [{"id": e.id, "protocolo": e.protocolo, "ator_id": e.ator_id,
                     "tipo": e.tipo, "instante": e.instante.isoformat(),
                     "detalhes": modelos[e.tipo].model_validate(e.detalhes).model_dump(mode="json")}
                    for e in session.scalars(query.order_by(Evento.id).limit(limite))]
