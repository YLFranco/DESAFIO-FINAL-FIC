"""Entrada SSH restrita: recebe somente um TAR e aciona o receptor instalado.

O operador instala este módulo e os helpers fora de releases, como root, e
vincula cada chave a um ambiente no forced command de authorized_keys.
SSH_ORIGINAL_COMMAND é dado não confiável, jamais código ou comando de shell.
"""

import hashlib
import io
import json
import os
from pathlib import Path
import re
import select
import stat
import sys
import tempfile
import time

if __package__:
    from . import receive_release as receiver
else:
    import receive_release as receiver


ENVIRONMENTS = ("homologacao", "producao")
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
IDLE_TIMEOUT_SECONDS = 30
UPLOAD_TIMEOUT_SECONDS = 120
CHUNK_BYTES = 64 * 1024
REQUEST = re.compile(r"deploy ([0-9a-f]{40}) ([0-9a-f]{64}) ([1-9][0-9]{0,19}-[1-9][0-9]{0,5})")
TRUSTED_HELPERS = (
    "deploy_gateway.py", "receive_release.py", "deploy_stack.py",
    "deploy_vps.py", "check_vps_runtime.py", "deploy_stack.images.yml",
)


class GatewayError(RuntimeError):
    """Código público fixo, sem mensagem de subprocesso ou dado privado."""


def parse_command(command):
    if not isinstance(command, str):
        raise GatewayError("request_rejected")
    match = REQUEST.fullmatch(command)
    if match is None:
        raise GatewayError("request_rejected")
    return match.groups()


def _root(environment, expected_root):
    if environment not in ENVIRONMENTS:
        raise GatewayError("request_rejected")
    root = Path(expected_root) if expected_root is not None else Path(f"/srv/eduorienta-{environment}")
    receiver._validate_root(root, environment, expected_root)
    incoming = root / "incoming"
    receiver._no_symlinks(incoming)
    if not incoming.is_dir():
        raise GatewayError("host_not_prepared")
    # O primeiro uso exige adocao administrativa. A chave de CD nao
    # pode substituir uma stack manual sem versao de retorno registrada.
    state = root / "stack-state.json"
    receiver._no_symlinks(state)
    if not state.is_file():
        raise GatewayError("host_not_prepared")
    if expected_root is None:
        if os.name != "posix" or os.geteuid() != 0:
            raise GatewayError("host_not_prepared")
        paths = [state, incoming, root, *root.parents]
        installed = Path(__file__).absolute().parent
        for name in TRUSTED_HELPERS:
            helper = installed / name
            receiver._no_symlinks(helper)
            if not helper.is_file():
                raise GatewayError("host_not_prepared")
            paths.extend((helper, *helper.parents))
        for path in paths:
            metadata = path.stat()
            if metadata.st_uid != 0 or metadata.st_mode & 0o022:
                raise GatewayError("host_not_prepared")
    return root


def _read_chunk(stream, *, timeout=IDLE_TIMEOUT_SECONDS):
    """select e os.read evitam leitura bloqueada após o primeiro byte."""
    try:
        descriptor = stream.fileno()
    except (AttributeError, io.UnsupportedOperation):
        # Streams em memória são usados somente por testes da função helper.
        return stream.read(CHUNK_BYTES)
    ready, _, _ = select.select([descriptor], [], [], timeout)
    if not ready:
        raise GatewayError("payload_timeout")
    return os.read(descriptor, CHUNK_BYTES)


def _remove_own_upload(path, identity):
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISREG(metadata.st_mode) and (metadata.st_dev, metadata.st_ino) == identity:
        path.unlink()


def serve(environment, command, stream, *, expected_root=None, receive=None):
    """expected_root e receive existem para testes; a CLI não os expõe."""
    commit, archive_sha, request = parse_command(command)
    upload = None
    identity = None
    try:
        root = _root(environment, expected_root)
        descriptor, filename = tempfile.mkstemp(prefix=f"upload-{request}-", suffix=".tar", dir=root / "incoming")
        upload = Path(filename)
        metadata = os.fstat(descriptor)
        identity = (metadata.st_dev, metadata.st_ino)
        digest = hashlib.sha256()
        size = 0
        deadline = time.monotonic() + UPLOAD_TIMEOUT_SECONDS
        with os.fdopen(descriptor, "wb") as output:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise GatewayError("payload_timeout")
                chunk = _read_chunk(stream, timeout=min(IDLE_TIMEOUT_SECONDS, remaining))
                if time.monotonic() >= deadline:
                    raise GatewayError("payload_timeout")
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_ARCHIVE_BYTES:
                    raise GatewayError("payload_too_large")
                digest.update(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
        if digest.hexdigest() != archive_sha:
            raise GatewayError("payload_hash_mismatch")
        if size == 0:
            raise GatewayError("payload_rejected")
        helper = receive or receiver.receive_release
        helper(root=root, commit=commit, environment=environment, port=None,
               archive=upload, archive_sha=archive_sha, stack=True,
               **({"expected_root": expected_root} if expected_root is not None else {}))
        return {"status": "ok", "environment": environment, "commit": commit}
    except GatewayError:
        raise
    except Exception:
        # Nem command/args, nem stdout/stderr de Compose chegam ao principal SSH.
        raise GatewayError("deploy_failed") from None
    finally:
        if upload is not None:
            try:
                _remove_own_upload(upload, identity)
            except OSError:
                pass


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else argv
    try:
        if len(arguments) != 1 or arguments[0] not in ENVIRONMENTS:
            raise GatewayError("request_rejected")
        result = serve(arguments[0], os.environ.get("SSH_ORIGINAL_COMMAND"), sys.stdin.buffer)
    except GatewayError as error:
        print(json.dumps({"status": "failed", "code": str(error)}, sort_keys=True), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
