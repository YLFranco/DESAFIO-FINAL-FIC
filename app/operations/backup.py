"""Snapshot SQLite e anexos imutaveis; restauracao somente em arvore nova.

Nao importa o ORM nem executa migracoes. n8n, acervo e indice ficam fora deste
pacote parcial. O operador deve executar em diretorios privados fora do Git.
"""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
from time import monotonic
from uuid import UUID


class BackupError(RuntimeError):
    """Falha operacional com mensagem que nao inclui conteudo privado."""


DATABASE_FILE = "operacional.sqlite3"
MANIFEST_FILE = "manifesto.json"
PENDING = ["acervo_autorizado", "indice_chroma", "dados_configuracoes_n8n", "segredos_externos"]
PERMISSIONS = "posix_0700_0600" if os.name == "posix" else "acl_ntfs_requer_conferencia_do_operador"
HASH = re.compile(r"[0-9a-f]{64}\Z")
COMMIT = re.compile(r"(?:local|[0-9a-f]{40})\Z")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _safe_path(value):
    path = Path(value)
    if ".." in path.parts:
        raise BackupError("Caminho com travessia de diretorio recusado")
    path = path.absolute()
    for item in (path, *path.parents):
        if item.is_symlink() or item.is_junction():
            raise BackupError("Links simbolicos e juncoes nao sao permitidos")
    return path.resolve()


def _private(path, *, directory=False, create=False):
    mode = 0o700 if directory else 0o600
    if create:
        path.chmod(mode)
    # chmod do Windows nao valida ACL NTFS; essa limitacao e explicita no manifesto.
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) != mode:
        raise BackupError("Permissoes privadas exigem diretorios 0700 e arquivos 0600")


def _outside_git(path):
    if any((parent / ".git").exists() for parent in (path, *path.parents)):
        raise BackupError("Backup e restauracao devem ficar fora de repositorios Git")


def _disjoint(first, second):
    if first.is_relative_to(second) or second.is_relative_to(first):
        raise BackupError("Destino deve ficar separado da origem e dos dados operacionais")


def _new_destination(destination, allowed_root, protected):
    root, destination = _safe_path(allowed_root), _safe_path(destination)
    if not root.is_dir() or destination.parent != root or destination.name in {"", ".", ".."}:
        raise BackupError("Destino deve ser filho direto de uma raiz existente autorizada")
    _private(root, directory=True)
    _outside_git(destination)
    for source in protected:
        _disjoint(destination, source)
    if destination.exists():
        raise BackupError("Destino ja existe; sobrescrita nao permitida")
    # mkdir exclusivo reserva o nome; nenhum arquivo preexistente e substituido.
    destination.mkdir(mode=0o700)
    _private(destination, directory=True, create=True)
    return destination


def _mkdir(path):
    path.mkdir(mode=0o700)
    _private(path, directory=True, create=True)


def _new_file(path):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    path.chmod(0o600)
    return os.fdopen(descriptor, "wb")


def _digest(path):
    digest, size = sha256(), 0
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            digest.update(block)
            size += len(block)
    return dict(sha256=digest.hexdigest(), tamanho_bytes=size)


def _copy(source, destination, expected):
    source = _safe_path(source)
    if not source.is_file():
        raise BackupError("Arquivo referenciado ausente")
    digest, size = sha256(), 0
    with source.open("rb") as incoming, _new_file(destination) as outgoing:
        while block := incoming.read(1024 * 1024):
            outgoing.write(block)
            digest.update(block)
            size += len(block)
        outgoing.flush()
        os.fsync(outgoing.fileno())
    if dict(sha256=digest.hexdigest(), tamanho_bytes=size) != expected:
        raise BackupError("Hash ou tamanho do arquivo diverge do snapshot")


def _readonly(path):
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)
    connection.execute("PRAGMA query_only = ON")
    return connection


def _database_info(path):
    with closing(_readonly(path)) as connection:
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise BackupError("Banco nao passou na verificacao de integridade")
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise BackupError("Banco contem referencias inconsistentes")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"schema_migrations", "solicitacoes", "anexos", "eventos", "revisoes_individuais"}
        if not required <= tables:
            raise BackupError("Banco operacional gerenciado nao reconhecido")
        history = connection.execute("SELECT versao, checksum FROM schema_migrations ORDER BY versao").fetchall()
        if not history or [row[0] for row in history] != list(range(1, history[-1][0] + 1)):
            raise BackupError("Historico de migracoes invalido")
        if any(not isinstance(row[1], str) or not HASH.fullmatch(row[1]) for row in history):
            raise BackupError("Checksum do historico de migracoes invalido")
        attachments = []
        for identifier, digest, size in connection.execute("SELECT id, sha256, tamanho_bytes FROM anexos ORDER BY id"):
            try:
                canonical = str(UUID(identifier))
            except (TypeError, ValueError, AttributeError) as error:
                raise BackupError("Anexo exige UUID canonico do armazenamento privado API06") from error
            if canonical != identifier or not isinstance(digest, str) or not HASH.fullmatch(digest):
                raise BackupError("Identificador ou hash de anexo invalido")
            if type(size) is not int or size <= 0:
                raise BackupError("Tamanho de anexo invalido")
            attachments.append(dict(id=identifier, caminho=f"private/anexos/{identifier}.bin",
                                    sha256=digest, tamanho_bytes=size))
        return dict(versao_esquema=history[-1][0], anexos=attachments)


def _snapshot_database(source, destination):
    with _new_file(destination):
        pass
    start = monotonic()

    def progress(status, remaining, total):
        if monotonic() - start > 60:
            raise BackupError("Snapshot excedeu o limite de 60 segundos")

    # API de backup inclui paginas confirmadas do WAL, sem copiar arquivos vivos.
    with closing(_readonly(source)) as incoming, closing(sqlite3.connect(destination)) as outgoing:
        # Fixar a leitura no WAL antes de iniciar as etapas. Sem uma transacao
        # de leitura, cada commit concorrente pode reiniciar a copia na pagina 1.
        if incoming.execute("PRAGMA journal_mode").fetchone() == ("wal",):
            incoming.execute("BEGIN")
            incoming.execute("SELECT count(*) FROM sqlite_schema").fetchone()
        try:
            incoming.backup(outgoing, pages=256, progress=progress, sleep=0.01)
        finally:
            if incoming.in_transaction:
                incoming.rollback()
        # O snapshot e um arquivo autocontido; nao transportar WAL/SHM laterais.
        if outgoing.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
            raise BackupError("Nao foi possivel consolidar o snapshot SQLite")
    with destination.open("r+b") as stream:
        os.fsync(stream.fileno())


def _write_json(path, document):
    with _new_file(path) as stream:
        stream.write((json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())


def _json_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise BackupError("Manifesto contem chave repetida")
        result[key] = value
    return result


def _read_manifest(path):
    if path.stat().st_size > 10 * 1024 * 1024:
        raise BackupError("Manifesto excede o tamanho permitido")
    with path.open(encoding="utf-8") as stream:
        document = json.load(stream, object_pairs_hook=_json_pairs)
    required = {"formato", "versao", "criado_em", "commit", "versao_esquema", "permissoes", "origem",
                "banco", "anexos", "componentes_pendentes", "escopo"}
    if (not isinstance(document, dict) or set(document) != required
            or document["formato"] != "eduorienta_backup_operacional" or type(document["versao"]) is not int
            or document["versao"] != 1 or document["escopo"] != "parcial_banco_anexos"
            or not isinstance(document["commit"], str) or not COMMIT.fullmatch(document["commit"])
            or type(document["versao_esquema"]) is not int or document["versao_esquema"] < 1
            or document["componentes_pendentes"] != PENDING):
        raise BackupError("Formato de manifesto nao suportado")
    if not isinstance(document["origem"], dict) or set(document["origem"]) != {"diretorio_banco", "raiz_privada"}:
        raise BackupError("Origem do pacote invalida")
    for value in document["origem"].values():
        if not isinstance(value, str) or not Path(value).is_absolute() or ".." in Path(value).parts:
            raise BackupError("Diretorio de origem invalido")
    database = document["banco"]
    if (not isinstance(database, dict) or set(database) != {"caminho", "sha256", "tamanho_bytes"}
            or database["caminho"] != DATABASE_FILE or not _file_info_valid(database)):
        raise BackupError("Referencia do banco invalida")
    if not isinstance(document["anexos"], list):
        raise BackupError("Lista de anexos invalida")
    for attachment in document["anexos"]:
        if (not isinstance(attachment, dict)
                or set(attachment) != {"id", "caminho", "sha256", "tamanho_bytes"}
                or not isinstance(attachment["id"], str) or not _file_info_valid(attachment)):
            raise BackupError("Referencia de anexo invalida")
        try:
            canonical = str(UUID(attachment["id"]))
        except (ValueError, AttributeError) as error:
            raise BackupError("UUID do manifesto invalido") from error
        if canonical != attachment["id"] or attachment["caminho"] != f"private/anexos/{canonical}.bin":
            raise BackupError("Caminho de anexo nao canonico")
    return document


def _file_info_valid(value):
    return (isinstance(value["sha256"], str) and HASH.fullmatch(value["sha256"])
            and type(value["tamanho_bytes"]) is int and value["tamanho_bytes"] > 0)


def _check_layout(bundle, attachments):
    directories = {bundle, bundle / "private", bundle / "private" / "anexos"}
    expected = {bundle / MANIFEST_FILE, bundle / DATABASE_FILE}
    expected.update(bundle / item["caminho"] for item in attachments)
    for directory in directories:
        _safe_path(directory)
        if not directory.is_dir():
            raise BackupError("Estrutura de diretorios incompleta")
        _private(directory, directory=True)
        for child in directory.iterdir():
            _safe_path(child)
            if child in directories:
                continue
            if child not in expected or not child.is_file():
                raise BackupError("Arquivo ou diretorio inesperado no pacote")
    for file in expected:
        _safe_path(file)
        if not file.is_file():
            raise BackupError("Pacote incompleto")
        _private(file)


def verify_backup(bundle):
    """Valida hashes, referencias SQLite, estrutura fixa e permissoes sem escrever."""
    try:
        bundle = _safe_path(bundle)
        manifest = _safe_path(bundle / MANIFEST_FILE)
        if not bundle.is_dir() or not manifest.is_file():
            raise BackupError("Pacote ausente ou incompleto; manifesto nao encontrado")
        document = _read_manifest(manifest)
        _check_layout(bundle, document["anexos"])
        expected = {key: document["banco"][key] for key in ("sha256", "tamanho_bytes")}
        if _digest(bundle / DATABASE_FILE) != expected:
            raise BackupError("Hash ou tamanho do banco diverge do manifesto")
        info = _database_info(bundle / DATABASE_FILE)
        if info != {key: document[key] for key in ("versao_esquema", "anexos")}:
            raise BackupError("Manifesto nao corresponde ao banco copiado")
        for item in document["anexos"]:
            expected = {key: item[key] for key in ("sha256", "tamanho_bytes")}
            if _digest(bundle / item["caminho"]) != expected:
                raise BackupError("Anexo diverge do manifesto e do banco copiado")
        return document
    except BackupError:
        raise
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError) as error:
        raise BackupError("Nao foi possivel validar o pacote operacional") from error


def create_backup(database, private_root, destination, *, allowed_root, commit="local"):
    """Copia somente anexos referenciados no snapshot, nunca consulta o DB vivo depois."""
    try:
        database, private_root = _safe_path(database), _safe_path(private_root)
        if not database.is_file() or not private_root.is_dir():
            raise BackupError("Banco e raiz privada existentes sao obrigatorios")
        if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
            raise BackupError("Commit deve ser local ou SHA completo")
        # Conferir antes de reservar um destino para evitar copiar um banco estranho.
        _database_info(database)
        destination = _new_destination(destination, allowed_root, [database.parent, private_root])
        _mkdir(destination / "private")
        _mkdir(destination / "private" / "anexos")
        snapshot = destination / DATABASE_FILE
        _snapshot_database(database, snapshot)
        info = _database_info(snapshot)
        for item in info["anexos"]:
            source = private_root / "anexos" / (item["id"] + ".bin")
            expected = {key: item[key] for key in ("sha256", "tamanho_bytes")}
            _copy(source, destination / item["caminho"], expected)
        document = dict(
            formato="eduorienta_backup_operacional", versao=1, criado_em=_now(), commit=commit,
            permissoes=PERMISSIONS, escopo="parcial_banco_anexos", componentes_pendentes=PENDING.copy(),
            origem=dict(diretorio_banco=str(database.parent), raiz_privada=str(private_root)),
            banco=dict(caminho=DATABASE_FILE, **_digest(snapshot)), **info,
        )
        # Sem manifesto final uma copia interrompida nunca e aceita como backup.
        _write_json(destination / MANIFEST_FILE, document)
        return verify_backup(destination)
    except BackupError:
        raise
    except (OSError, sqlite3.Error, ValueError, TypeError) as error:
        raise BackupError("Backup nao concluido; destino incompleto nao deve ser utilizado") from error


def _prepare_api(destination, attachments):
    """Somente os objetos recem-criados da copia. Raiz e comprovante ficam privados de root."""
    private = destination / "private"
    paths = [destination / DATABASE_FILE, *(destination / item["caminho"] for item in attachments),
             private / "anexos", private]
    for path in paths:
        _safe_path(path)
        if path.is_file() and path.stat().st_nlink != 1:
            raise BackupError("Arquivo recuperado possui mais de um vinculo")
        os.chown(path, 10001, 10001, follow_symlinks=False)


def restore_backup(bundle, destination, *, allowed_root, prepare_api=False):
    """Restaura fora do ambiente ativo e invalida todas as sessoes da copia API06."""
    try:
        if prepare_api and (not sys.platform.startswith("linux") or os.geteuid() != 0):
            raise BackupError("Preparo da copia para a API exige root no host Linux")
        bundle = _safe_path(bundle)
        document = verify_backup(bundle)
        protected = [bundle, *(_safe_path(value) for value in document["origem"].values())]
        destination = _new_destination(destination, allowed_root, protected)
        _mkdir(destination / "private")
        _mkdir(destination / "private" / "anexos")
        for item in [document["banco"], *document["anexos"]]:
            expected = {key: item[key] for key in ("sha256", "tamanho_bytes")}
            _copy(bundle / item["caminho"], destination / item["caminho"], expected)
        restored = destination / DATABASE_FILE
        _database_info(restored)
        with closing(sqlite3.connect(restored)) as connection:
            sessions = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessoes_autenticadas'"
            ).fetchone()
            removed = 0
            if sessions:
                with connection:
                    removed = connection.execute("DELETE FROM sessoes_autenticadas").rowcount
        _database_info(restored)
        with restored.open("r+b") as stream:
            os.fsync(stream.fileno())
        result = dict(
            formato="eduorienta_restauracao_operacional", versao=1, restaurado_em=_now(),
            escopo="parcial_banco_anexos", commit_origem=document["commit"],
            versao_esquema=document["versao_esquema"], permissoes=PERMISSIONS,
            sessoes_invalidadas=removed, componentes_pendentes=PENDING.copy(),
            banco_origem=document["banco"], banco=dict(caminho=DATABASE_FILE, **_digest(restored)),
            anexos=document["anexos"], manifesto_origem_sha256=_digest(bundle / MANIFEST_FILE)["sha256"],
        )
        if prepare_api:
            _prepare_api(destination, result["anexos"])
            result["uid_api"] = 10001
        _write_json(destination / "restauracao.json", result)
        return result
    except BackupError:
        raise
    except (OSError, sqlite3.Error, ValueError, TypeError) as error:
        raise BackupError("Restauracao nao concluida; destino nao deve ser ativado") from error
