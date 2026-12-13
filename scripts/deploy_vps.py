"""Implantacao da API na VPS; usa apenas Python padrao e Docker Compose.

O mesmo projeto Compose mantem os volumes em ROOT/shared. O estado so muda
depois do health check da versao pretendida. Rollback nao altera dados ou schema.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen


DEPLOY_BASE = Path("/srv")
SHA = re.compile(r"[0-9a-f]{40}")


class DeployError(RuntimeError):
    """Falha de implantacao com resultado explicito para o workflow."""


def no_symlinks(path: Path) -> None:
    """Recusa desvios de caminho, inclusive em um ancestral ja existente."""
    for candidate in (path, *path.parents):
        if candidate.is_symlink():
            raise DeployError(f"Link simbolico proibido: {candidate}")


def validate_root(root: Path, environment: str, port: int) -> Path:
    expected = DEPLOY_BASE / f"eduorienta-{environment}"
    if environment not in {"homologacao", "producao"}:
        raise DeployError("Ambiente invalido")
    if not root.is_absolute() or root != expected or root.resolve() != expected:
        raise DeployError(f"A raiz deve ser exatamente {expected}")
    if not 1024 <= port <= 65535:
        raise DeployError("Porta deve estar entre 1024 e 65535")
    no_symlinks(root)
    return root


def validate_release(root: Path, release: Path, commit: str) -> Path:
    if not SHA.fullmatch(commit):
        raise DeployError("Commit deve ser um SHA Git de 40 caracteres hexadecimais")
    expected = root / "releases" / commit
    if not release.is_absolute() or release != expected or release.resolve() != expected:
        raise DeployError("Release deve ser ROOT/releases/COMMIT")
    no_symlinks(release)
    compose = release / "deploy" / "compose.yml"
    if not compose.is_file():
        raise DeployError(f"Compose ausente: {compose}")
    # O pacote de codigo nao deve depender de caminhos fora da release.
    for entry in release.rglob("*"):
        if entry.is_symlink():
            raise DeployError(f"Link simbolico proibido na release: {entry}")
    return release


def atomic_json(path: Path, value: dict) -> None:
    no_symlinks(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


@contextmanager
def deployment_lock(root: Path):
    # Importacao local permite os testes do restante do script no Windows.
    try:
        import fcntl
    except ImportError as exc:
        raise DeployError("A implantacao deve executar na VPS Linux") from exc
    lock = root / "deploy.lock"
    no_symlinks(lock)
    with lock.open("a", encoding="utf-8") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise DeployError("Outra implantacao ja esta em andamento") from exc
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def wait_for_health(port: int, commit: str, environment: str, timeout: float = 60) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as response:
                body = json.load(response)
                if (response.status == 200 and body.get("status") == "ok"
                        and body.get("commit") == commit and body.get("ambiente") == environment):
                    return True
        except (URLError, OSError, ValueError, AttributeError):
            pass
        time.sleep(2)
    return False


class Deployment:
    def __init__(self, root: Path, environment: str, port: int, *,
                 runner=subprocess.run, health=wait_for_health):
        self.root = validate_root(root, environment, port)
        self.environment = environment
        self.port = port
        self.runner = runner
        self.health = health

    def record(self, release: Path, commit: str) -> dict:
        validate_release(self.root, release, commit)
        return dict(commit=commit, release=str(release), environment=self.environment, port=self.port)

    def validate_record(self, record: dict) -> dict:
        if (not isinstance(record, dict) or set(record) != {"commit", "release", "environment", "port"}
                or record["environment"] != self.environment or record["port"] != self.port
                or not isinstance(record["commit"], str) or not isinstance(record["release"], str)):
            raise DeployError("Estado anterior incompativel com ambiente ou porta")
        return self.record(Path(record["release"]), record["commit"])

    def state(self) -> dict:
        path = self.root / "state.json"
        no_symlinks(path)
        if not path.exists():
            return dict(schema_version=1, current=None, previous=None)
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if (not isinstance(state, dict) or set(state) != {"schema_version", "current", "previous"}
                    or state["schema_version"] != 1 or state["current"] is None):
                raise DeployError("Estado de implantacao invalido")
            state["current"] = self.validate_record(state["current"])
            if state["previous"] is not None:
                state["previous"] = self.validate_record(state["previous"])
            return state
        except (OSError, ValueError, TypeError) as exc:
            raise DeployError("Nao foi possivel ler o estado anterior") from exc

    def command(self, record: dict, *arguments: str, timeout: int = 120) -> None:
        environment = dict(os.environ, APP_ENV=self.environment, APP_COMMIT=record["commit"],
                           API_PORT=str(self.port), SHARED_DIR=str(self.root / "shared"))
        command = ["docker", "compose", "--project-name", f"eduorienta-{self.environment}",
                   "--file", str(Path(record["release"]) / "deploy" / "compose.yml"), *arguments]
        self.runner(command, check=True, env=environment, timeout=timeout,
                    cwd=record["release"])

    def require_image(self, record: dict) -> None:
        self.runner(["docker", "image", "inspect", f"eduorienta-api:{record['commit']}"],
                    check=True, timeout=30, stdout=subprocess.DEVNULL)

    def image_exists(self, record: dict) -> bool:
        try:
            self.runner(["docker", "image", "inspect", f"eduorienta-api:{record['commit']}"],
                        check=True, timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except subprocess.CalledProcessError:
            return False

    def up(self, record: dict) -> None:
        self.command(record, "up", "-d", "--no-deps", "--no-build", "api")
        if not self.health(self.port, record["commit"], self.environment):
            raise DeployError(f"Health check falhou para {record['commit']}")

    def manifest(self, record: dict) -> None:
        release = Path(record["release"])
        workflows = []
        for path in sorted((release / "workflows" / "n8n").rglob("*.json")):
            workflows.append(dict(path=path.relative_to(release).as_posix(),
                                  sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        manifest = dict(commit=record["commit"], environment=self.environment,
                        image=f"eduorienta-api:{record['commit']}", n8n_workflows=workflows)
        path = release / "manifest.json"
        if path.exists():
            try:
                previous = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise DeployError("Manifesto da release invalido") from exc
            if previous != manifest:
                raise DeployError("Release existente difere do seu manifesto")
        else:
            atomic_json(path, manifest)

    def execute(self, release: Path | None = None, commit: str | None = None, *, rollback=False) -> dict:
        state = self.state()
        if rollback:
            if release is not None or commit is not None or state["previous"] is None:
                raise DeployError("Rollback exige uma versao anterior e dispensa release/commit")
            target = state["previous"]
            self.require_image(target)
        else:
            if release is None or commit is None:
                raise DeployError("Implantacao exige release e commit")
            target = self.record(release, commit)
        for directory in (self.root / "shared", self.root / "shared" / "data",
                          self.root / "shared" / "logs"):
            no_symlinks(directory)
            directory.mkdir(parents=True, exist_ok=True)
        self.manifest(target)
        if not rollback and not self.image_exists(target):
            self.command(target, "build", "api", timeout=900)
        # Falha de build ocorre antes da troca e preserva o container atual.
        try:
            self.up(target)
            if state["current"] == target:
                return state
            result = dict(schema_version=1, current=target, previous=state["current"])
            atomic_json(self.root / "state.json", result)
            return result
        except (DeployError, subprocess.SubprocessError, OSError) as failure:
            try:
                if state["current"] is not None:
                    self.require_image(state["current"])
                    self.up(state["current"])
                else:
                    self.command(target, "stop", "api", timeout=60)
            except (DeployError, subprocess.SubprocessError, OSError) as restore_failure:
                raise DeployError(f"Implantacao falhou ({failure}); restauracao tambem falhou "
                                  f"({restore_failure}). Intervencao manual necessaria.") from failure
            suffix = "versao anterior restaurada" if state["current"] else "API inicial parada"
            raise DeployError(f"Implantacao falhou ({failure}); {suffix}; estado preservado") from failure


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--release", type=Path)
    parser.add_argument("--commit")
    parser.add_argument("--environment", required=True, choices=["homologacao", "producao"])
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args(argv)
    try:
        deployment = Deployment(args.root, args.environment, args.port)
        # A raiz e validada antes de qualquer escrita ou abertura de lock.
        args.root.mkdir(parents=True, exist_ok=True)
        with deployment_lock(args.root):
            result = deployment.execute(args.release, args.commit, rollback=args.rollback)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (DeployError, subprocess.SubprocessError, OSError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
