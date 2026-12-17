"""Recebe um arquivo Git verificado e entrega uma release ao deploy da VPS."""

import argparse
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile


ENVIRONMENTS = ("homologacao", "producao")
REQUIRED_FILES = (
    "Dockerfile",
    "deploy/compose.yml",
    "scripts/deploy_vps.py",
    "app/main.py",
)
REQUIRED_STACK_FILES = REQUIRED_FILES + (
    "Dockerfile.ui",
    "deploy/compose.vps.yml",
    "scripts/deploy_stack.py",
    "scripts/deploy_stack.images.yml",
    "scripts/check_vps_runtime.py",
)
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_EXTRACTED_BYTES = 256 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 20000
MARKER = ".archive-sha256"
STACK_RESERVED_FILES = frozenset({
    "stack-manifest.json", "manifest.json", "stack-state.json", ".api04-runtime-fixture",
})


def _no_symlinks(path):
    for candidate in (path, *path.parents):
        if candidate.is_symlink():
            raise ValueError(f"Caminho simbólico não permitido: {candidate}")


def _validate_root(root, environment, expected_root=None):
    if environment not in ENVIRONMENTS:
        raise ValueError("Ambiente de deploy inválido")
    root = Path(root)
    expected = Path(expected_root) if expected_root is not None else Path(f"/srv/eduorienta-{environment}")
    if not root.is_absolute() or root != expected or ".." in root.parts:
        raise ValueError(f"Raiz esperada: {expected}")
    _no_symlinks(root)
    if not root.is_dir():
        raise ValueError("A raiz deve ser preparada na VPS antes do deploy")
    return root


@contextmanager
def _receiver_lock(root):
    """Evita que dois recebimentos alterem a mesma release simultaneamente."""
    lock_path = root / ".receive.lock"
    _no_symlinks(lock_path)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(lock_path, flags, 0o600)
    locked = False
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("Arquivo de lock inválido")
        if os.name == "nt":
            import msvcrt

            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        locked = True
        yield
    finally:
        if locked:
            if os.name == "nt":
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _archive_path(root, archive):
    incoming = root / "incoming"
    _no_symlinks(incoming)
    if not incoming.is_dir():
        raise ValueError("Diretório incoming ausente")
    archive = Path(archive)
    if not archive.is_absolute() or ".." in archive.parts or archive.parent != incoming:
        raise ValueError("O arquivo deve estar diretamente em root/incoming")
    _no_symlinks(archive)
    if not archive.is_file():
        raise ValueError("Arquivo de recebimento ausente ou inválido")
    return archive


def _safe_members(archive, *, stack=False):
    """Valida os limites antes de materializar qualquer conteúdo do TAR."""
    seen = set()
    members = []
    total = 0
    for member in archive:
        if len(members) >= MAX_ARCHIVE_ENTRIES:
            raise ValueError("Limite de entradas do arquivo excedido")
        name = member.name
        parts = PurePosixPath(name).parts
        if (
            not parts
            or name.startswith("/")
            or "\\" in name
            or "\x00" in name
            or ":" in name
            or ".." in parts
            or name in (".", "./")
            or not (member.isdir() or member.isreg())
            or member.issparse()
            or member.size < 0
            or (member.isdir() and member.size != 0)
        ):
            raise ValueError(f"Entrada não permitida no arquivo: {name!r}")
        relative = PurePosixPath(*parts)
        if (relative.as_posix() == MARKER or relative in seen
                or (stack and relative.parts[0] in STACK_RESERVED_FILES)):
            raise ValueError(f"Entrada duplicada ou reservada: {name!r}")
        seen.add(relative)
        total += member.size
        if total > MAX_EXTRACTED_BYTES:
            raise ValueError("Limite de conteúdo extraído excedido")
        members.append(member)
    return members


def _extract_safe(stream, destination, *, stack=False):
    """Extrai somente diretórios e arquivos regulares, sem usar nomes do host."""
    with tarfile.open(fileobj=stream, mode="r:") as archive:
        members = _safe_members(archive, stack=stack)
        for member in members:
            target = destination.joinpath(*PurePosixPath(member.name).parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                target.chmod(0o755)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise ValueError(f"Arquivo regular sem conteúdo: {member.name}")
            with source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
            target.chmod(0o755 if member.mode & 0o111 else 0o644)


def _check_release(release, archive_sha, *, stack=False):
    _no_symlinks(release)
    if not release.is_dir():
        raise ValueError("Diretório de release inválido")
    marker = release / MARKER
    _no_symlinks(marker)
    if not marker.is_file() or marker.read_text(encoding="ascii").strip() != archive_sha:
        raise ValueError("Release existente diverge do SHA-256 do arquivo recebido")
    _check_required(release, stack=stack)


def _check_required(release, *, stack=False):
    for relative in REQUIRED_STACK_FILES if stack else REQUIRED_FILES:
        path = release / relative
        _no_symlinks(path)
        if not path.is_file():
            raise ValueError(f"Arquivo essencial ausente: {relative}")


def _check_existing_contents(stream, release, *, stack=False):
    """O marcador não substitui a comparação do conteúdo com o TAR aprovado."""
    stream.seek(0)
    with tarfile.open(fileobj=stream, mode="r:") as archive:
        for member in _safe_members(archive, stack=stack):
            path = release.joinpath(*PurePosixPath(member.name).parts)
            _no_symlinks(path)
            if member.isdir():
                if not path.is_dir():
                    raise ValueError("Conteúdo da release existente diverge do arquivo")
                continue
            if not path.is_file() or path.stat().st_size != member.size:
                raise ValueError("Conteúdo da release existente diverge do arquivo")
            source = archive.extractfile(member)
            if source is None:
                raise ValueError("Arquivo regular sem conteúdo")
            with source, path.open("rb") as existing:
                if hashlib.file_digest(source, "sha256").digest() != hashlib.file_digest(existing, "sha256").digest():
                    raise ValueError("Conteúdo da release existente diverge do arquivo")


def _stack_deployer(*, testing=False):
    """Executa o código instalado pelo operador, nunca o código recebido."""
    path = Path(__file__).absolute().with_name("deploy_stack.py")
    _no_symlinks(path)
    if not path.is_file():
        raise ValueError("Executor confiável ausente")
    if os.name != "nt" and not testing:
        for candidate in (path, *path.parents):
            metadata = candidate.stat()
            if metadata.st_uid != 0 or metadata.st_mode & 0o022:
                raise ValueError("Permissões do executor confiável inválidas")
    return path


def receive_release(root, commit, environment, port=None, archive=None, archive_sha=None, *, expected_root=None, runner=None, stack=False):
    """Helper testável; a CLI usa exclusivamente as raízes fixas de cada ambiente."""
    root = _validate_root(root, environment, expected_root)
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Commit deve ter 40 caracteres hexadecimais minúsculos")
    if not isinstance(archive_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", archive_sha):
        raise ValueError("SHA-256 do arquivo inválido")
    if not stack and (isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535):
        raise ValueError("Porta deve estar entre 1024 e 65535")
    if stack and port is not None:
        raise ValueError("A porta do stack é definida exclusivamente na configuração privada")
    deployer = _stack_deployer(testing=expected_root is not None) if stack else None
    archive = _archive_path(root, archive)
    run = runner or subprocess.run
    with _receiver_lock(root):
        releases = root / "releases"
        _no_symlinks(releases)
        releases.mkdir(exist_ok=True)
        release = releases / commit
        descriptor = os.open(archive, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        temporary = None
        try:
            with os.fdopen(descriptor, "rb") as stream:
                file_stat = os.fstat(stream.fileno())
                if not stat.S_ISREG(file_stat.st_mode):
                    raise ValueError("O recebimento deve ser um arquivo regular")
                if file_stat.st_size > MAX_ARCHIVE_BYTES:
                    raise ValueError("Limite de tamanho do arquivo excedido")
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest != archive_sha:
                    raise ValueError("SHA-256 do arquivo recebido não confere")
                if release.exists() or release.is_symlink():
                    _check_release(release, archive_sha, stack=stack)
                    _check_existing_contents(stream, release, stack=stack)
                else:
                    temporary = Path(tempfile.mkdtemp(prefix=f".receive-{commit[:12]}-", dir=releases))
                    stream.seek(0)
                    _extract_safe(stream, temporary, stack=stack)
                    _check_required(temporary, stack=stack)
                    (temporary / MARKER).write_text(archive_sha + "\n", encoding="ascii")
                    temporary.rename(release)
                    temporary = None
            command = [
                sys.executable, *(["-E", "-s"] if stack else []),
                str(deployer if stack else release / "scripts/deploy_vps.py"),
                "--root", str(root), "--commit", commit,
                "--release", str(release),
                "--environment", environment,
            ]
            if not stack:
                command.extend(["--port", str(port)])
            options = {"check": True}
            if stack:
                options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2400,
                               env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "PYTHONDONTWRITEBYTECODE": "1"})
            run(command, **options)
            # Não remova um novo upload que eventualmente tenha reutilizado o nome.
            current = archive.stat(follow_symlinks=False)
            if (current.st_dev, current.st_ino) != (file_stat.st_dev, file_stat.st_ino):
                raise ValueError("Arquivo de recebimento foi substituído durante o deploy")
            archive.unlink()
        finally:
            if temporary is not None:
                # O nome é criado por mkdtemp dentro de releases; shared nunca é alvo.
                if temporary.parent != releases or not temporary.name.startswith(".receive-"):
                    raise RuntimeError("Diretório temporário fora do local esperado")
                shutil.rmtree(temporary)
    return release


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--environment", required=True, choices=ENVIRONMENTS)
    parser.add_argument("--port", type=int)
    parser.add_argument("--stack", action="store_true")
    parser.add_argument("--archive", required=True)
    parser.add_argument("--archive-sha", required=True)
    arguments = parser.parse_args(argv)
    try:
        release = receive_release(**vars(arguments))
    except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError):
        parser.exit(1, "Recebimento falhou; consultar o operador.\n")
    print(f"Release recebida e deploy concluído: {release.name}")


if __name__ == "__main__":
    main()
