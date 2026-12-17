"""Senhas derivadas e sessoes revogaveis persistidas, sem credenciais padrao."""

from dataclasses import dataclass
from datetime import timedelta
import hashlib
import hmac
import secrets

from pydantic import TypeAdapter
from sqlalchemy import delete, select

from app.contracts.v1.base import Identificador
from app.contracts.v1.enums import Perfil, Vinculo
from app.persistence.models import (
    CredencialUsuario, Evento, LimiteLogin, PapelUsuario, SessaoAutenticada, Usuario, VinculoUsuario, utc_now,
)
from app.persistence.repository import ConflitoPersistencia

RODADAS = 600_000
IDENTIFICADOR = TypeAdapter(Identificador)
JANELA_CADASTRO = timedelta(minutes=1)
CADASTROS_POR_ORIGEM = 10
CADASTROS_TOTAIS = 60
PERFIL_QUE_CADASTRA = {
    Perfil.CIDADAO: Perfil.GESTOR,
    Perfil.REVISOR_INDIVIDUAL: Perfil.REVISOR_INDIVIDUAL,
}


@dataclass(frozen=True)
class Actor:
    id: str
    nome: str
    perfis: frozenset[Perfil]


class AcessoRecusado(ValueError):
    def __init__(self, mensagem="Acesso nao autorizado.", status=401):
        super().__init__(mensagem)
        self.status = status


def derivar_senha(senha):
    if not isinstance(senha, str) or not 12 <= len(senha) <= 1024:
        raise ValueError("A senha deve ter entre 12 e 1024 caracteres.")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), salt, RODADAS)
    return f"pbkdf2_sha256${RODADAS}${salt.hex()}${digest.hex()}"


def conferir_senha(senha, registro):
    try:
        esquema, rodadas, salt, esperado = registro.split("$")
        if esquema != "pbkdf2_sha256" or int(rodadas) != RODADAS or len(senha) > 1024:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), bytes.fromhex(salt), int(rodadas))
        return hmac.compare_digest(digest.hex(), esperado)
    except (ValueError, TypeError, AttributeError):
        return False


# Mesma derivacao quando a conta nao existe; nao ha senha utilizavel associada.
_DUMMY = f"pbkdf2_sha256${RODADAS}${'00' * 16}${'00' * 32}"


def _actor(session, usuario_id):
    usuario = session.get(Usuario, usuario_id)
    perfis = frozenset(session.scalars(select(PapelUsuario.perfil).where(PapelUsuario.usuario_id == usuario_id)))
    if usuario is None or not usuario.ativo or not perfis:
        raise AcessoRecusado()
    return Actor(usuario.id, usuario.nome, perfis)


def _criar_conta(session, usuario_id, nome, perfis, senha_hash):
    session.add(Usuario(id=usuario_id, nome=nome))
    session.flush()
    session.add_all(PapelUsuario(usuario_id=usuario_id, perfil=perfil) for perfil in perfis)
    session.add(CredencialUsuario(usuario_id=usuario_id, senha_hash=senha_hash))


def provisionar(database, usuario_id, nome, perfis, senha):
    """Provisiona credenciais e perfis pela administração local."""
    usuario_id = IDENTIFICADOR.validate_python(usuario_id)
    perfis = frozenset(Perfil(p) for p in perfis)
    if not perfis or not isinstance(nome, str) or not nome.strip():
        raise ValueError("Nome e ao menos um perfil sao obrigatorios.")
    senha_hash = derivar_senha(senha)
    with database.transaction() as session:
        usuario = session.get(Usuario, usuario_id)
        if usuario is None:
            _criar_conta(session, usuario_id, nome.strip(), perfis, senha_hash)
            return
        if usuario.nome != nome.strip() or not usuario.ativo:
            raise ValueError("Cadastro existente exige revisao explicita.")
        existentes = frozenset(session.scalars(select(PapelUsuario.perfil).where(PapelUsuario.usuario_id == usuario_id)))
        if existentes and existentes != perfis:
            raise ValueError("Alteracao de perfis exige revisao explicita.")
        for perfil in perfis - existentes:
            session.add(PapelUsuario(usuario_id=usuario_id, perfil=perfil))
        credencial = session.get(CredencialUsuario, usuario_id)
        if credencial is None:
            session.add(CredencialUsuario(usuario_id=usuario_id, senha_hash=senha_hash))
        else:
            credencial.senha_hash = senha_hash
            credencial.atualizada_em = utc_now()
        session.execute(delete(SessaoAutenticada).where(SessaoAutenticada.usuario_id == usuario_id))


def autorizar_cadastro(operador: Actor, perfil: Perfil) -> None:
    if PERFIL_QUE_CADASTRA.get(perfil) not in operador.perfis:
        raise AcessoRecusado("Seu perfil nao pode cadastrar este tipo de conta.", 403)


def cadastrar_usuario(database, token, usuario_id, nome, perfil, senha, *, estudante_maior_verificado=False):
    """Cria uma conta pelo perfil autorizado e audita o cadastro na mesma transação."""
    if estudante_maior_verificado and perfil != Perfil.CIDADAO:
        raise AcessoRecusado("O vinculo de estudante maior exige perfil cidadao.", 422)
    senha_hash = derivar_senha(senha)
    perfis = frozenset({perfil})
    with database.transaction() as session:
        operador = autenticar_em_sessao(session, token)
        autorizar_cadastro(operador, perfil)
        if session.get(Usuario, usuario_id) is not None:
            raise ConflitoPersistencia("Identificador ja cadastrado")
        _criar_conta(session, usuario_id, nome, perfis, senha_hash)
        if estudante_maior_verificado:
            session.add(VinculoUsuario(
                titular_id=usuario_id, solicitante_id=usuario_id, vinculo=Vinculo.ESTUDANTE_MAIOR,
                verificado=True,
            ))
        session.add(Evento(
            tipo="usuario_cadastrado", ator_id=operador.id,
            detalhes={"usuario_id": usuario_id, "perfil": perfil.value,
                      "estudante_maior_verificado": estudante_maior_verificado},
        ))
    return Actor(usuario_id, nome, perfis)


def _limite_por_chave(session, chave, instante, janela):
    limite = session.get(LimiteLogin, chave)
    if limite is None:
        limite = LimiteLogin(chave=chave, falhas=0, janela_em=instante)
        session.add(limite)
    elif instante - limite.janela_em >= janela:
        limite.falhas, limite.janela_em = 0, instante
    return limite


def cadastrar_cidadao(database, usuario_id, nome, senha, origem, *, agora=utc_now):
    """Registra uma conta cidadã independente dos vínculos escolares."""
    instante = agora()
    chave_origem = hashlib.sha256(f"cadastro-cidadao-origem:{origem}".encode()).hexdigest()
    chave_global = hashlib.sha256(b"cadastro-cidadao-total").hexdigest()
    with database.transaction() as session:
        por_origem = _limite_por_chave(session, chave_origem, instante, JANELA_CADASTRO)
        total = _limite_por_chave(session, chave_global, instante, JANELA_CADASTRO)
        if por_origem.falhas >= CADASTROS_POR_ORIGEM or total.falhas >= CADASTROS_TOTAIS:
            raise AcessoRecusado("Aguarde um minuto antes de tentar cadastrar novamente.", 429)
        # Reserva a tentativa antes da derivação e a contabiliza mesmo em caso de duplicidade.
        por_origem.falhas += 1
        total.falhas += 1

    senha_hash = derivar_senha(senha)
    perfis = frozenset({Perfil.CIDADAO})
    with database.transaction() as session:
        if session.get(Usuario, usuario_id) is not None:
            raise ConflitoPersistencia("Identificador ja cadastrado")
        _criar_conta(session, usuario_id, nome, perfis, senha_hash)
        session.add(Evento(
            tipo="usuario_cadastrado", ator_id=usuario_id,
            detalhes={"usuario_id": usuario_id, "perfil": Perfil.CIDADAO.value, "origem": "autocadastro"},
        ))
    return Actor(usuario_id, nome, perfis)


def entrar(database, usuario_id, senha, origem, *, agora=utc_now, duracao=timedelta(hours=8)):
    instante = agora()
    # Nao confia em X-Forwarded-For. O proxy deve limitar conexoes antes da API.
    chave = hashlib.sha256(str(origem).encode()).hexdigest()
    token, pessoa, expiracao = None, None, None
    bloqueado = False
    with database.transaction() as session:
        limite = _limite_por_chave(session, chave, instante, timedelta(minutes=15))
        bloqueado = limite.falhas >= 8
        if not bloqueado:
            credencial = session.get(CredencialUsuario, usuario_id)
            valida = conferir_senha(senha, credencial.senha_hash if credencial else _DUMMY)
            if valida and credencial is not None:
                try:
                    pessoa = _actor(session, usuario_id)
                except AcessoRecusado:
                    pessoa = None
            if pessoa is None:
                limite.falhas += 1
            else:
                token = secrets.token_urlsafe(32)
                expiracao = instante + duracao
                session.add(SessaoAutenticada(token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                                             usuario_id=pessoa.id, criada_em=instante, expira_em=expiracao))
    if token is None:
        raise AcessoRecusado("Tente novamente mais tarde." if bloqueado else "Usuario ou senha invalidos.",
                             429 if bloqueado else 401)
    return token, pessoa, expiracao


def referencia_sessao(token):
    if not isinstance(token, str) or not 32 <= len(token) <= 128:
        raise AcessoRecusado()
    return hashlib.sha256(token.encode()).hexdigest()


def autenticar_referencia_em_sessao(session, referencia, *, agora=utc_now):
    """Revalida uma referência lida de um registro privado do próprio servidor."""
    row = session.get(SessaoAutenticada, referencia)
    if row is None or row.expira_em <= agora():
        raise AcessoRecusado()
    return _actor(session, row.usuario_id)


def autenticar_em_sessao(session, token, *, agora=utc_now):
    """Permite revalidar sessao e identidade na mesma transacao da operacao."""
    return autenticar_referencia_em_sessao(session, referencia_sessao(token), agora=agora)


def autenticar(database, token, *, agora=utc_now):
    if not isinstance(token, str) or not 32 <= len(token) <= 128:
        raise AcessoRecusado()
    with database.session() as session:
        return autenticar_em_sessao(session, token, agora=agora)


def sair(database, token):
    with database.transaction() as session:
        session.execute(delete(SessaoAutenticada).where(
            SessaoAutenticada.token_sha256 == hashlib.sha256(token.encode()).hexdigest()))
