"""Modelos operacionais SQLAlchemy, derivados dos contratos da API01."""

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, CheckConstraint, Column, Enum, ForeignKey, ForeignKeyConstraint,
    Integer, JSON, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

from app.contracts.v1.enums import Categoria, DecisaoRevisao, FormatoEntrada, Perfil, Situacao, Vinculo


def utc_now():
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """SQLite guarda ISO UTC; a interface sempre usa datetime com fuso."""

    impl = String(40)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Data/hora operacional exige datetime com fuso")
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        result = datetime.fromisoformat(value)
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError("Data/hora armazenada sem fuso")
        return result.astimezone(timezone.utc)


class Base(DeclarativeBase):
    pass


def enum_column(enum, name):
    return Enum(enum, name=name, native_enum=False, create_constraint=True,
                validate_strings=True, values_callable=lambda kind: [item.value for item in kind])


def identifier(column):
    return CheckConstraint(f"length(trim({column})) BETWEEN 1 AND 128", name=f"ck_{column}_identificador")


def nonempty(column):
    return CheckConstraint(f"length(trim({column})) > 0", name=f"ck_{column}_nao_vazio")


def json_object(column):
    return CheckConstraint(f"json_valid({column}) AND json_type({column}) = 'object'",
                           name=f"ck_{column}_objeto_json")


def sha256_check(column):
    return CheckConstraint(f"length({column}) = 64 AND {column} NOT GLOB '*[^0-9a-f]*'",
                           name=f"ck_{column}_sha256")


def year_checks():
    return (
        CheckConstraint("ano_letivo IS NULL OR ano_letivo BETWEEN 1 AND 9999", name="ck_ano_letivo"),
        CheckConstraint("categoria NOT IN ('SED01','SED02','SED03','SED10') OR ano_letivo IS NOT NULL",
                        name="ck_categoria_exige_ano"),
    )


class SchemaMigration(Base):
    __tablename__ = "schema_migrations"
    versao = Column(Integer, primary_key=True)
    checksum = Column(String(64), nullable=False)
    aplicada_em = Column(UTCDateTime(), nullable=False, default=utc_now)
    __table_args__ = (CheckConstraint("versao >= 1", name="ck_versao_positiva"), sha256_check("checksum"))


class Usuario(Base):
    __tablename__ = "usuarios"
    id = Column(String(128), primary_key=True)
    nome = Column(Text, nullable=False)
    ativo = Column(Boolean(create_constraint=True), nullable=False, default=True)
    criado_em = Column(UTCDateTime(), nullable=False, default=utc_now)
    __table_args__ = (identifier("id"), nonempty("nome"))


class CredencialUsuario(Base):
    __tablename__ = "credenciais_usuario"
    usuario_id = Column(String(128), ForeignKey("usuarios.id", ondelete="RESTRICT"), primary_key=True)
    senha_hash = Column(String(256), nullable=False)
    atualizada_em = Column(UTCDateTime(), nullable=False, default=utc_now)


class SessaoAutenticada(Base):
    __tablename__ = "sessoes_autenticadas"
    token_sha256 = Column(String(64), primary_key=True)
    usuario_id = Column(String(128), ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    criada_em = Column(UTCDateTime(), nullable=False)
    expira_em = Column(UTCDateTime(), nullable=False)
    __table_args__ = (sha256_check("token_sha256"),
                      CheckConstraint("expira_em > criada_em", name="ck_sessao_expiracao"))


class LimiteLogin(Base):
    __tablename__ = "limites_login"
    chave = Column(String(64), primary_key=True)
    falhas = Column(Integer, nullable=False)
    janela_em = Column(UTCDateTime(), nullable=False)
    __table_args__ = (sha256_check("chave"), CheckConstraint("falhas >= 0", name="ck_login_falhas"))


class PapelUsuario(Base):
    __tablename__ = "papeis_usuario"
    usuario_id = Column(String(128), ForeignKey("usuarios.id", ondelete="RESTRICT"), primary_key=True)
    perfil = Column(enum_column(Perfil, "perfil_usuario"), primary_key=True)


class VinculoUsuario(Base):
    __tablename__ = "vinculos_usuario"
    titular_id = Column(String(128), ForeignKey("usuarios.id", ondelete="RESTRICT"), primary_key=True)
    solicitante_id = Column(String(128), ForeignKey("usuarios.id", ondelete="RESTRICT"), primary_key=True)
    vinculo = Column(enum_column(Vinculo, "tipo_vinculo"), primary_key=True)
    verificado = Column(Boolean(create_constraint=True), nullable=False, default=False)
    ativo = Column(Boolean(create_constraint=True), nullable=False, default=True)
    __table_args__ = (
        CheckConstraint("(vinculo = 'estudante_maior' AND titular_id = solicitante_id) OR "
                        "(vinculo <> 'estudante_maior' AND titular_id <> solicitante_id)",
                        name="ck_vinculo_identidades"),
    )


class ContadorProtocolo(Base):
    __tablename__ = "contadores_protocolo"
    nome = Column(String(128), primary_key=True)
    valor = Column(Integer, nullable=False, default=0)
    __table_args__ = (identifier("nome"), CheckConstraint("valor >= 0", name="ck_contador_nao_negativo"))


class Solicitacao(Base):
    __tablename__ = "solicitacoes"
    protocolo = Column(String(128), primary_key=True)
    numero = Column(Integer, nullable=False, unique=True)
    titular_id = Column(String(128), nullable=False)
    solicitante_id = Column(String(128), nullable=False)
    vinculo = Column(enum_column(Vinculo, "vinculo_solicitacao"), nullable=False)
    categoria = Column(enum_column(Categoria, "categoria_solicitacao"), nullable=False)
    ano_letivo = Column(Integer, nullable=True)
    mensagem = Column(Text, nullable=False)
    chave_idempotencia = Column(String(128), nullable=False)
    situacao = Column(enum_column(Situacao, "situacao_solicitacao"), nullable=False)
    versao = Column(Integer, nullable=False, default=1)
    criada_em = Column(UTCDateTime(), nullable=False, default=utc_now)
    atualizada_em = Column(UTCDateTime(), nullable=False, default=utc_now)
    __table_args__ = (
        ForeignKeyConstraint(["titular_id", "solicitante_id", "vinculo"],
                             ["vinculos_usuario.titular_id", "vinculos_usuario.solicitante_id", "vinculos_usuario.vinculo"],
                             ondelete="RESTRICT"),
        UniqueConstraint("titular_id", "chave_idempotencia", name="uq_solicitacao_titular_chave"),
        UniqueConstraint("protocolo", "titular_id", name="uq_solicitacao_protocolo_titular"),
        CheckConstraint("numero >= 1", name="ck_numero_positivo"),
        CheckConstraint("versao >= 1", name="ck_versao_positiva"),
        CheckConstraint("substr(protocolo,1,8) = 'LAB-EDU-' AND length(protocolo) BETWEEN 12 AND 128 "
                        "AND substr(protocolo,9) NOT GLOB '*[^0-9]*'", name="ck_protocolo_laboratorio"),
        CheckConstraint("atualizada_em >= criada_em", name="ck_datas_solicitacao"),
        nonempty("mensagem"), identifier("chave_idempotencia"), *year_checks(),
    )


class Anexo(Base):
    __tablename__ = "anexos"
    id = Column(String(128), primary_key=True)
    protocolo = Column(String(128), ForeignKey("solicitacoes.protocolo", ondelete="RESTRICT"), nullable=False)
    formato = Column(enum_column(FormatoEntrada, "formato_anexo"), nullable=False)
    sha256 = Column(String(64), nullable=False)
    tamanho_bytes = Column(Integer, nullable=False)
    payload = Column(JSON(none_as_null=True), nullable=False)
    recebido_em = Column(UTCDateTime(), nullable=False, default=utc_now)
    __table_args__ = (
        UniqueConstraint("id", "formato", name="uq_anexo_formato"),
        CheckConstraint("tamanho_bytes > 0", name="ck_anexo_tamanho"),
        identifier("id"), sha256_check("sha256"), json_object("payload"),
    )


class Extracao(Base):
    __tablename__ = "extracoes"
    id = Column(String(128), primary_key=True)
    anexo_id = Column(String(128), nullable=False)
    formato = Column(enum_column(FormatoEntrada, "formato_extracao"), nullable=False)
    versao = Column(Integer, nullable=False)
    payload = Column(JSON(none_as_null=True), nullable=False)
    extraida_em = Column(UTCDateTime(), nullable=False, default=utc_now)
    __table_args__ = (
        ForeignKeyConstraint(["anexo_id", "formato"], ["anexos.id", "anexos.formato"], ondelete="RESTRICT"),
        UniqueConstraint("anexo_id", "versao", name="uq_extracao_anexo_versao"),
        CheckConstraint("versao >= 1", name="ck_versao_positiva"), identifier("id"), json_object("payload"),
    )


class VersaoIndividual(Base):
    __tablename__ = "versoes_individuais"
    id = Column(String(128), primary_key=True)
    versao = Column(Integer, primary_key=True)
    protocolo = Column(String(128), ForeignKey("solicitacoes.protocolo", ondelete="RESTRICT"), nullable=False)
    categoria = Column(enum_column(Categoria, "categoria_versao_individual"), nullable=False)
    ano_letivo = Column(Integer, nullable=True)
    payload = Column(JSON(none_as_null=True), nullable=False)
    criada_em = Column(UTCDateTime(), nullable=False, default=utc_now)
    __table_args__ = (
        UniqueConstraint("id", "versao", "protocolo", name="uq_versao_individual_protocolo"),
        UniqueConstraint("protocolo", "versao", name="uq_versao_individual_por_solicitacao"),
        CheckConstraint("versao >= 1", name="ck_versao_positiva"),
        identifier("id"), json_object("payload"), *year_checks(),
    )


class RevisaoIndividual(Base):
    __tablename__ = "revisoes_individuais"
    artefato_id = Column(String(128), primary_key=True)
    versao = Column(Integer, primary_key=True)
    protocolo = Column(String(128), nullable=False)
    revisor_id = Column(String(128), nullable=False)
    perfil = Column(String(32), nullable=False, default=Perfil.REVISOR_INDIVIDUAL.value)
    decisao = Column(enum_column(DecisaoRevisao, "decisao_individual"), nullable=False)
    instante = Column(UTCDateTime(), nullable=False, default=utc_now)
    payload = Column(JSON(none_as_null=True), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["artefato_id", "versao", "protocolo"],
                             ["versoes_individuais.id", "versoes_individuais.versao", "versoes_individuais.protocolo"],
                             ondelete="RESTRICT"),
        ForeignKeyConstraint(["revisor_id", "perfil"], ["papeis_usuario.usuario_id", "papeis_usuario.perfil"],
                             ondelete="RESTRICT"),
        CheckConstraint("perfil = 'revisor_individual'", name="ck_revisor_individual"),
        CheckConstraint("versao >= 1", name="ck_versao_positiva"), json_object("payload"),
    )


class EntregaIndividual(Base):
    __tablename__ = "entregas_individuais"
    id = Column(String(128), primary_key=True)
    artefato_id = Column(String(128), nullable=False)
    versao = Column(Integer, nullable=False)
    protocolo = Column(String(128), nullable=False)
    titular_id = Column(String(128), ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    payload = Column(JSON(none_as_null=True), nullable=False)
    entregue_em = Column(UTCDateTime(), nullable=False, default=utc_now)
    __table_args__ = (
        ForeignKeyConstraint(["protocolo", "titular_id"],
                             ["solicitacoes.protocolo", "solicitacoes.titular_id"], ondelete="RESTRICT"),
        ForeignKeyConstraint(["artefato_id", "versao"],
                             ["revisoes_individuais.artefato_id", "revisoes_individuais.versao"], ondelete="RESTRICT"),
        ForeignKeyConstraint(["artefato_id", "versao", "protocolo"],
                             ["versoes_individuais.id", "versoes_individuais.versao", "versoes_individuais.protocolo"],
                             ondelete="RESTRICT"),
        UniqueConstraint("artefato_id", "versao", name="uq_entrega_individual_versao"),
        CheckConstraint("versao >= 1", name="ck_versao_positiva"), identifier("id"), json_object("payload"),
    )


class VersaoGerencial(Base):
    __tablename__ = "versoes_gerenciais"
    id = Column(String(128), primary_key=True)
    versao = Column(Integer, primary_key=True)
    payload = Column(JSON(none_as_null=True), nullable=False)
    criado_em = Column(UTCDateTime(), nullable=False, default=utc_now)
    __table_args__ = (CheckConstraint("versao >= 1", name="ck_versao_positiva"), identifier("id"), json_object("payload"))


class RevisaoGerencial(Base):
    __tablename__ = "revisoes_gerenciais"
    artefato_id = Column(String(128), primary_key=True)
    versao = Column(Integer, primary_key=True)
    revisor_id = Column(String(128), nullable=False)
    perfil = Column(String(32), nullable=False, default=Perfil.GESTOR.value)
    decisao = Column(enum_column(DecisaoRevisao, "decisao_gerencial"), nullable=False)
    instante = Column(UTCDateTime(), nullable=False, default=utc_now)
    payload = Column(JSON(none_as_null=True), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["artefato_id", "versao"], ["versoes_gerenciais.id", "versoes_gerenciais.versao"],
                             ondelete="RESTRICT"),
        ForeignKeyConstraint(["revisor_id", "perfil"], ["papeis_usuario.usuario_id", "papeis_usuario.perfil"],
                             ondelete="RESTRICT"),
        CheckConstraint("perfil = 'gestor'", name="ck_revisor_gerencial"),
        CheckConstraint("decisao <> 'solicitar_complementacao'", name="ck_gerencial_sem_complemento"),
        CheckConstraint("versao >= 1", name="ck_versao_positiva"), json_object("payload"),
    )


class EntregaGerencial(Base):
    __tablename__ = "entregas_gerenciais"
    id = Column(String(128), primary_key=True)
    artefato_id = Column(String(128), nullable=False)
    versao = Column(Integer, nullable=False)
    payload = Column(JSON(none_as_null=True), nullable=False)
    publicada_em = Column(UTCDateTime(), nullable=False, default=utc_now)
    __table_args__ = (
        ForeignKeyConstraint(["artefato_id", "versao"],
                             ["revisoes_gerenciais.artefato_id", "revisoes_gerenciais.versao"], ondelete="RESTRICT"),
        UniqueConstraint("artefato_id", "versao", name="uq_entrega_gerencial_versao"),
        CheckConstraint("versao >= 1", name="ck_versao_positiva"), identifier("id"), json_object("payload"),
    )


class Idempotencia(Base):
    __tablename__ = "idempotencias"
    id = Column(Integer, primary_key=True, autoincrement=True)
    titular_id = Column(String(128), ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    operacao = Column(String(128), nullable=False)
    chave = Column(String(128), nullable=False)
    payload_sha256 = Column(String(64), nullable=False)
    resultado = Column(JSON(none_as_null=True), nullable=False)
    concluida_em = Column(UTCDateTime(), nullable=False, default=utc_now)
    __table_args__ = (
        UniqueConstraint("titular_id", "operacao", "chave", name="uq_idempotencia_titular_operacao_chave"),
        identifier("operacao"), identifier("chave"), sha256_check("payload_sha256"), json_object("resultado"),
    )


class Evento(Base):
    __tablename__ = "eventos"
    id = Column(Integer, primary_key=True, autoincrement=True)
    protocolo = Column(String(128), ForeignKey("solicitacoes.protocolo", ondelete="RESTRICT"), nullable=True)
    ator_id = Column(String(128), ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=True)
    tipo = Column(String(128), nullable=False)
    detalhes = Column(JSON(none_as_null=True), nullable=False, default=dict)
    instante = Column(UTCDateTime(), nullable=False, default=utc_now)
    __table_args__ = (identifier("tipo"), json_object("detalhes"))
