"""Senhas derivadas e sessoes revogaveis persistidas, sem credenciais padrao."""

from dataclasses import dataclass
from datetime import timedelta
import hashlib
import hmac
import secrets

from pydantic import TypeAdapter
from sqlalchemy import delete, select

from app.contracts.v1.base import Identificador
from app.contracts.v1.enums import Perfil
from app.persistence.models import CredencialUsuario, LimiteLogin, PapelUsuario, SessaoAutenticada, Usuario, utc_now

RODADAS = 600_000
IDENTIFICADOR = TypeAdapter(Identificador)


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


def provisionar(database, usuario_id, nome, perfis, senha):
    """Administracao local confiavel, sem rota publica de cadastro/elevacao."""
    usuario_id = IDENTIFICADOR.validate_python(usuario_id)
    perfis = frozenset(Perfil(p) for p in perfis)
    if not perfis or not isinstance(nome, str) or not nome.strip():
        raise ValueError("Nome e ao menos um perfil sao obrigatorios.")
    senha_hash = derivar_senha(senha)
    with database.transaction() as session:
        usuario = session.get(Usuario, usuario_id)
        if usuario is None:
            usuario = Usuario(id=usuario_id, nome=nome.strip())
            session.add(usuario)
            session.flush()
        elif usuario.nome != nome.strip() or not usuario.ativo:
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


def entrar(database, usuario_id, senha, origem, *, agora=utc_now, duracao=timedelta(hours=8)):
    instante = agora()
    # Nao confia em X-Forwarded-For. O proxy deve limitar conexoes antes da API.
    chave = hashlib.sha256(str(origem).encode()).hexdigest()
    token, pessoa, expiracao = None, None, None
    bloqueado = False
    with database.transaction() as session:
        limite = session.get(LimiteLogin, chave)
        if limite is None:
            limite = LimiteLogin(chave=chave, falhas=0, janela_em=instante)
            session.add(limite)
        elif instante - limite.janela_em >= timedelta(minutes=15):
            limite.falhas, limite.janela_em = 0, instante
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
