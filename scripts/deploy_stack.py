"""Deploy transacional de API, UI e n8n; nunca administra dados ou migracoes.

Configuracao privada: ROOT/secrets/deploy.json e ROOT/secrets/n8n.env. A raiz,
os diretorios compartilhados e o banco devem ser preparados pelo operador.
Estado schema 2 separado do deploy API-only. Saidas de subprocessos sao privadas.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time


DEPLOY_BASE = Path("/srv")
SHA = re.compile(r"[0-9a-f]{40}")
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
IMAGE_PIN = re.compile(
    r"[a-z0-9][a-z0-9._:/-]*:[0-9]+\.[0-9]+\.[0-9]+"
    r"(?:-[A-Za-z0-9][A-Za-z0-9.-]*)?(?:@sha256:[0-9a-f]{64})?"
)
SERVICES = ("api", "ui", "n8n")
COMPOSE_FILES = ("deploy/compose.yml", "deploy/compose.vps.yml")
REQUIRED_FILES = (*COMPOSE_FILES, "Dockerfile", "Dockerfile.ui", "scripts/check_vps_runtime.py",
                  "app/main.py", "app/persistence/database.py")
STATE_KEYS = {"schema_version", "current", "previous"}
RECORD_KEYS = {"commit", "release", "environment", "ports", "n8n_image", "images"}
MANIFEST_KEYS = {"schema_version", "commit", "environment", "api_commit", "ui_commit",
                 "n8n_image", "images", "files", "n8n_exports"}
API_KEYS = {"OPENAI_API_KEY": "openai.env", "EDUORIENTA_N8N_CHAVE_API": "n8n-api.env",
            "EDUORIENTA_N8N_CHAVE_EVENTO": "n8n-evento.env"}
CADASTRO_KEY = "EDUORIENTA_CADASTRO_CHAVE_ORIGEM"
PRIVATE_KEYS = {**API_KEYS, CADASTRO_KEY: "cadastro-origem.env"}
ORIENTACAO_URL = "http://n8n:5678/webhook/eduorienta/orientacoes"
N8N_ENVIRONMENT = {"TZ": "America/Cuiaba", "GENERIC_TIMEZONE": "America/Cuiaba",
                   "N8N_ENFORCE_SETTINGS_FILE_PERMISSIONS": "true", "N8N_LOG_LEVEL": "warn",
                   "N8N_LOG_OUTPUT": "console", "N8N_DIAGNOSTICS_ENABLED": "false"}

# Executado pela imagem candidata, antes de qualquer troca. Nao chama migrate.
SCHEMA_CHECK = """
from pathlib import Path
from app.persistence.database import Database, LATEST_SCHEMA_VERSION
path = Path('/app/data/operacional.sqlite3')
if not path.is_file() or path.is_symlink():
    raise SystemExit(1)
database = Database(path)
try:
    if database.schema_version() != LATEST_SCHEMA_VERSION:
        raise SystemExit(1)
finally:
    database.engine.dispose()
"""


class DeployError(RuntimeError):
    """Somente mensagens fixas; nunca interpola comando, ambiente ou excecao."""


@contextmanager
def recoverable_signals(deployment):
    """TERM/HUP iniciam recuperacao; sinais repetidos nao a interrompem.

    SIGKILL, queda do host e indisponibilidade do daemon exigem administracao.
    """
    previous = {}
    def interrupted(signum, frame):
        if not deployment.restoring:
            raise DeployError("Implantacao interrompida por sinal operacional.")
    try:
        for name in ("SIGTERM", "SIGHUP"):
            signum = getattr(signal, name, None)
            if signum is not None:
                previous[signum] = signal.signal(signum, interrupted)
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def no_symlinks(path: Path) -> None:
    for candidate in (path, *path.parents):
        if candidate.is_symlink():
            raise DeployError("Caminho simbolico proibido.")


def regular_file(path: Path) -> None:
    no_symlinks(path)
    if not path.is_file() or not stat.S_ISREG(path.stat().st_mode):
        raise DeployError("Arquivo regular obrigatorio ausente ou invalido.")


def validate_root(root: Path, environment: str, expected_base: Path = DEPLOY_BASE) -> Path:
    expected = expected_base / f"eduorienta-{environment}"
    if (environment not in {"homologacao", "producao"} or not root.is_absolute()
            or root != expected or ".." in root.parts or root.resolve() != expected):
        raise DeployError("Raiz ou ambiente de implantacao invalido.")
    no_symlinks(root)
    if not root.is_dir():
        raise DeployError("A raiz deve ser preparada previamente pelo operador.")
    return root


def validate_release(root: Path, release: Path, commit: str) -> Path:
    if not isinstance(commit, str) or not SHA.fullmatch(commit):
        raise DeployError("Commit deve ser um SHA completo.")
    expected = root / "releases" / commit
    if (not release.is_absolute() or release != expected or ".." in release.parts
            or release.resolve() != expected):
        raise DeployError("Release deve ser ROOT/releases/COMMIT.")
    no_symlinks(release)
    if not release.is_dir():
        raise DeployError("Release local ausente.")
    for path in release.rglob("*"):
        no_symlinks(path)
        if not path.is_dir() and not stat.S_ISREG(path.stat().st_mode):
            raise DeployError("Entrada irregular na release.")
    for name in REQUIRED_FILES:
        regular_file(release / name)
    return release


def fsync_directory(path: Path) -> None:
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def atomic_json(path: Path, value: dict, *, immutable: bool = False) -> None:
    no_symlinks(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        no_symlinks(path)
        if immutable:
            # link e exclusivo: manifesto existente nunca e substituido.
            if os.name == "nt":
                # rename Windows tambem recusa destino existente; permite os
                # testes offline em sandbox sem privilegio de criar hardlink.
                os.rename(temporary, path)
            else:
                os.link(temporary, path)
                temporary.unlink()
        else:
            os.replace(temporary, path)
        fsync_directory(path.parent)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


@contextmanager
def deployment_lock(root: Path):
    try:
        import fcntl
    except ImportError:
        raise DeployError("A implantacao exige host Linux.") from None
    path = root / "deploy.lock"
    no_symlinks(path)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise DeployError("Lock de implantacao invalido.")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DeployError("Outra implantacao esta em andamento.") from None
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def read_json(path: Path) -> dict:
    regular_file(path)
    try:
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate")
                result[key] = value
            return result
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except (OSError, ValueError, TypeError):
        raise DeployError("Arquivo JSON invalido; detalhes privados omitidos.") from None
    if not isinstance(value, dict):
        raise DeployError("Estrutura JSON invalida.")
    return value


def valid_ports(ports) -> bool:
    return (isinstance(ports, dict) and set(ports) == set(SERVICES)
            and all(type(port) is int and 1024 <= port <= 65535 for port in ports.values())
            and len(set(ports.values())) == 3)


def valid_images(images) -> bool:
    return (isinstance(images, dict) and set(images) == set(SERVICES)
            and all(isinstance(value, str) and IMAGE_ID.fullmatch(value) for value in images.values()))


class StackDeployment:
    def __init__(self, root: Path, environment: str, *, runner=subprocess.run,
                 health=None, expected_base: Path = DEPLOY_BASE, check_permissions=None,
                 clock=time.monotonic, normal_budget=1200, recovery_budget=600):
        self.clock = clock
        self.deadline = clock() + normal_budget
        self.recovery_budget = recovery_budget
        self.restoring = False
        self.switching = False
        self.root = validate_root(Path(root), environment, expected_base)
        self.environment = environment
        self.runner = runner
        self.health = health
        self.check_permissions = (sys.platform.startswith("linux") if check_permissions is None
                                  else check_permissions)
        self.config = self.read_config()
        self.ports = {name: self.config[name + "_port"] for name in SERVICES}

    def remaining(self) -> float:
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            raise DeployError("Prazo global da operacao esgotado.")
        return remaining

    def start_recovery(self) -> None:
        if not self.restoring:
            self.restoring = True
            self.deadline = self.clock() + self.recovery_budget

    def read_config(self) -> dict:
        secrets = self.root / "secrets"
        no_symlinks(secrets)
        if not secrets.is_dir():
            raise DeployError("Diretorio privado deve ser preparado previamente.")
        self.private_files = {key: secrets / name for key, name in PRIVATE_KEYS.items()
                          if (secrets / name).exists() or (secrets / name).is_symlink()}
        paths = (secrets / "deploy.json", secrets / "n8n.env", *self.private_files.values())
        for path in paths:
            regular_file(path)
        if self.check_permissions:
            for path, mode in ((secrets, 0o700), *((path, 0o600) for path in paths)):
                info = path.stat()
                if (info.st_uid != 0 or info.st_gid != 0 or stat.S_IMODE(info.st_mode) != mode
                        or (path.is_file() and info.st_nlink != 1)):
                    raise DeployError("Segredos exigem dono root e permissoes privadas 700/600.")
        # Um token literal por arquivo. Nao permitir interpolacao, variaveis
        # Compose adicionais, redirecionamentos de caminho nem configuracao do daemon.
        tokens = dict.fromkeys(PRIVATE_KEYS, "")
        for key, path in self.private_files.items():
            try:
                raw = path.read_bytes() if path.stat().st_size <= 1024 else b""
                pattern = r"[A-Za-z0-9_.-]{1,512}" if key == "OPENAI_API_KEY" else r"[A-Za-z0-9_.-]{32,128}"
                token = re.fullmatch(key + "=(" + pattern + r")\r?\n?", raw.decode("ascii"))
                if not token:
                    raise ValueError
                tokens[key] = token.group(1)
            except (OSError, ValueError):
                raise DeployError("Arquivo privado da stack invalido. Esperado um token literal por arquivo.") from None
        self.cadastro_key = tokens.pop(CADASTRO_KEY)
        self.api_keys = tokens
        evento = self.api_keys["EDUORIENTA_N8N_CHAVE_EVENTO"]
        servico = self.api_keys["EDUORIENTA_N8N_CHAVE_API"]
        if evento and (not servico or evento == servico):
            raise DeployError("Orientacao exige duas credenciais n8n distintas.")
        config = read_json(paths[0])
        if set(config) != {"api_port", "ui_port", "n8n_port", "n8n_image"}:
            raise DeployError("Configuracao privada possui chaves invalidas.")
        if not valid_ports({name: config[name + "_port"] for name in SERVICES}):
            raise DeployError("Portas devem ser distintas e estar entre 1024 e 65535.")
        if not isinstance(config["n8n_image"], str) or not IMAGE_PIN.fullmatch(config["n8n_image"]):
            raise DeployError("n8n exige imagem com versao exata; tags moveis sao proibidas.")
        return config

    def require_data(self) -> None:
        for name in ("", "data", "logs", "private", "chroma", "n8n"):
            path = self.root / "shared" / name
            no_symlinks(path)
            if not path.is_dir():
                raise DeployError("Dados persistentes devem ser preparados pelo operador.")
        regular_file(self.root / "shared" / "data" / "operacional.sqlite3")

    def record(self, release: Path, commit: str, images: dict | None = None) -> dict:
        validate_release(self.root, release, commit)
        return dict(commit=commit, release=str(release), environment=self.environment,
                    ports=dict(self.ports), n8n_image=self.config["n8n_image"], images=images or {})

    def validate_record(self, record) -> dict:
        if (not isinstance(record, dict) or set(record) not in (RECORD_KEYS, RECORD_KEYS | {"ui_commit"})
                or ("ui_commit" in record and (not isinstance(record["ui_commit"], str)
                                               or not SHA.fullmatch(record["ui_commit"])))
                or record["environment"] != self.environment or not valid_ports(record["ports"])
                or not valid_images(record["images"]) or not isinstance(record["release"], str)
                or not isinstance(record["n8n_image"], str) or not IMAGE_PIN.fullmatch(record["n8n_image"])):
            raise DeployError("Registro de estado invalido.")
        validate_release(self.root, Path(record["release"]), record["commit"])
        self.check_manifest(record)
        return record

    def state(self) -> dict:
        path = self.root / "stack-state.json"
        no_symlinks(path)
        if not path.exists():
            return dict(schema_version=2, current=None, previous=None)
        state = read_json(path)
        if (set(state) != STATE_KEYS or type(state["schema_version"]) is not int
                or state["schema_version"] != 2 or state["current"] is None):
            raise DeployError("Estado da stack invalido.")
        state["current"] = self.validate_record(state["current"])
        if state["previous"] is not None:
            state["previous"] = self.validate_record(state["previous"])
            if state["previous"]["commit"] == state["current"]["commit"]:
                raise DeployError("Estado possui releases duplicadas.")
        return state

    def environment_for(self, record: dict) -> dict[str, str]:
        # Nenhum .env implicito, COMPOSE_FILE, DOCKER_HOST ou segredo do processo chamador.
        environment = {name: os.environ[name] for name in ("PATH", "SystemRoot") if name in os.environ}
        environment.update(APP_ENV=self.environment, APP_COMMIT=record["commit"],
                           SHARED_DIR=str(self.root / "shared"),
                           N8N_ENV_FILE=str(self.root / "secrets" / "n8n.env"),
                           N8N_IMAGE=record["images"].get("n8n", record["n8n_image"]),
                           API_IMAGE=record["images"].get("api", self.image_reference(record, "api")),
                           UI_IMAGE=record["images"].get("ui", self.image_reference(record, "ui")),
                           COMPOSE_DISABLE_ENV_FILE="1", PYTHONDONTWRITEBYTECODE="1")
        environment.update({name.upper() + "_PORT": str(port) for name, port in record["ports"].items()})
        return environment

    def run(self, command: list[str], record: dict, *, timeout=120) -> str:
        timeout = min(timeout, self.remaining())
        try:
            result = self.runner(command, check=False, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 timeout=timeout, cwd=record["release"], env=self.environment_for(record))
        except (OSError, subprocess.SubprocessError):
            raise DeployError("Comando operacional falhou; saida privada omitida.") from None
        if result.returncode:
            raise DeployError("Comando operacional falhou; saida privada omitida.")
        self.remaining()
        return result.stdout or ""

    def compose(self, record: dict, *arguments: str, timeout=120, private_api=False) -> str:
        command = ["docker", "compose", "--project-name", f"eduorienta-{self.environment}",
                   "--env-file", os.devnull]
        if private_api:
            for path in self.private_files.values():
                command.extend(("--env-file", str(path)))
        for path in self.compose_files(record):
            command.extend(("--file", str(path)))
        return self.run([*command, *arguments], record, timeout=timeout)

    @staticmethod
    def compose_files(record: dict) -> list[Path]:
        overlay = Path(__file__).with_name("deploy_stack.images.yml")
        regular_file(overlay)
        return [*(Path(record["release"]) / name for name in COMPOSE_FILES), overlay]

    def validate_compose(self, record: dict) -> bool:
        """Codigo recebido so pode executar nos tres containers restritos.

        Os modelos e valores resolvidos ficam apenas em memoria. Compose v2
        pode expandir env_file no JSON mesmo com --no-env-resolution; a origem
        e conferida antes e a expansao comparada com um modelo confiavel.
        """
        source = self.compose(record, "config", "--no-interpolate", "--no-normalize",
                              "--no-env-resolution", "--no-path-resolution", "--format", "json")
        try:
            model = json.loads(source)
            self._n8n_source_policy(model)
            com_cadastro = self._cadastro_source_policy(model)
            if com_cadastro and not self.cadastro_key:
                raise DeployError("Prepare o arquivo privado cadastro-origem.env antes de publicar o autocadastro.")
            self.compose(record, "config", "--quiet")
            raw = self.compose(record, "config", "--no-env-resolution", "--format", "json")
            config = json.loads(raw)
            resolved = self.trusted_n8n_environment(record) if "env_file" not in config["services"]["n8n"] else None
            self._compose_policy(config, record, resolved_n8n=resolved, com_cadastro=com_cadastro)
            if self.private_files:
                # Comparar o modelo completo, inclusive healthchecks e argumentos de build.
                # Inserir os tokens nao pode alterar nenhum outro campo ou servico.
                private = self.compose(record, "config", "--no-env-resolution", "--format", "json", private_api=True)
                config["services"]["api"]["environment"].update(self.api_keys)
                if com_cadastro:
                    for name in ("api", "ui"):
                        config["services"][name]["environment"][CADASTRO_KEY] = self.cadastro_key
                if json.loads(private) != config:
                    raise ValueError("private")
            return com_cadastro
        except (ValueError, TypeError, KeyError, AttributeError):
            raise DeployError("Compose efetivo viola o contrato restrito da stack.") from None

    @staticmethod
    def _cadastro_source_policy(source: dict) -> bool:
        environments = []
        for name in ("api", "ui"):
            environment = source["services"][name]["environment"]
            if isinstance(environment, list):
                entries = [entry.partition("=") for entry in environment]
                environment = {key: value if separator else None for key, separator, value in entries}
                if len(entries) != len(environment):
                    raise ValueError("cadastro")
            if not isinstance(environment, dict):
                raise ValueError("cadastro")
            environments.append(environment)
        enabled = any(CADASTRO_KEY in env for env in environments)
        if enabled and any(env.get(CADASTRO_KEY) != "${" + CADASTRO_KEY + ":-}" for env in environments):
            raise ValueError("cadastro")
        return enabled

    def _n8n_source_policy(self, source: dict) -> None:
        if any("env_file" in source["services"][name] for name in ("api", "ui")):
            raise ValueError("source")
        service = source["services"]["n8n"]
        entries = service["env_file"]
        if not isinstance(entries, list) or len(entries) != 1 or service.get("environment") != N8N_ENVIRONMENT:
            raise ValueError("source")
        entry = entries[0]
        if isinstance(entry, dict):
            if set(entry) - {"path", "required"} or entry.get("required", True) is not True:
                raise ValueError("source")
            entry = entry["path"]
        if (not isinstance(entry, str) or not (entry == str(self.root / "secrets" / "n8n.env")
                or re.fullmatch(r"\$\{N8N_ENV_FILE(?::\?[^}\r\n]*)?\}", entry))):
            raise ValueError("source")

    def trusted_n8n_environment(self, record: dict) -> dict:
        """Compose interpreta dotenv da fonte privada; nao ha parser caseiro.

        O temporario exclusivo600 contem somente caminho fixo e constantes,
        nunca valores secretos. Sua saida permanece apenas em memoria.
        """
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root / "secrets",
                                             prefix=".stack-env-model.", suffix=".json", delete=False) as stream:
                temporary = Path(stream.name)
                model = {"services": {"n8n": {"image": record["n8n_image"],
                         "env_file": [{"path": str(self.root / "secrets" / "n8n.env"), "required": True}],
                         "environment": N8N_ENVIRONMENT}}}
                json.dump(model, stream)
                stream.flush()
                os.fsync(stream.fileno())
            raw = self.run(["docker", "compose", "--project-name", f"eduorienta-{self.environment}",
                            "--env-file", os.devnull, "--file", str(temporary), "config", "--format", "json"], record)
            environment = json.loads(raw)["services"]["n8n"]["environment"]
            if (not isinstance(environment, dict)
                    or any(not isinstance(key, str) or not isinstance(value, str) for key, value in environment.items())):
                raise ValueError("environment")
            return environment
        finally:
            if temporary is not None:
                regular_file(temporary)
                temporary.unlink()

    def _compose_policy(self, config: dict, record: dict, *, resolved_n8n=None, com_cadastro=False) -> None:
        def require(condition):
            if not condition:
                raise ValueError("policy")

        project = f"eduorienta-{self.environment}"
        require(isinstance(config, dict) and set(config) <= {"name", "services", "networks"})
        require(config.get("name", project) == project and set(config["services"]) == set(SERVICES))
        networks = config["networks"]
        require(set(networks) == {"default"} and isinstance(networks["default"], dict))
        network = networks["default"]
        require(set(network) <= {"driver", "name", "ipam"} and network.get("driver") == "bridge"
                and network.get("name") == project + "_default" and network.get("ipam", {}) == {})
        shared = self.root / "shared"
        mounts = {"api": {"/app/data": shared / "data", "/app/logs": shared / "logs",
                          "/app/private": shared / "private", "/app/index": shared / "chroma"},
                  "ui": {}, "n8n": {"/home/node/.n8n": shared / "n8n"}}
        expected_environments = {
            "api": {"EDUORIENTA_APP_ENV": self.environment, "EDUORIENTA_APP_COMMIT": record["commit"],
                    "EDUORIENTA_DATABASE_PATH": "/app/data/operacional.sqlite3", "EDUORIENTA_PRIVATE_PATH": "/app/private",
                    "EDUORIENTA_INDEX_PATH": "/app/index", "EDUORIENTA_ACERVO_FICTICIO": "",
                    "EDUORIENTA_N8N_ORIENTACAO_URL": ORIENTACAO_URL, **dict.fromkeys(API_KEYS, "")},
            "ui": {"EDUORIENTA_APP_ENV": self.environment, "EDUORIENTA_API_URL": "http://api:8000",
                   "EDUORIENTA_API_TIMEOUT": "5", "EDUORIENTA_UI_PERFIS_DEMO": "false", "HOME": "/tmp"},
            "n8n": N8N_ENVIRONMENT if resolved_n8n is None else resolved_n8n,
        }
        if com_cadastro:
            for name in ("api", "ui"):
                expected_environments[name][CADASTRO_KEY] = ""
        common = {"image", "user", "restart", "environment", "ports", "volumes", "networks",
                  "tmpfs", "security_opt", "cap_drop", "healthcheck", "read_only", "command", "entrypoint"}
        for service in SERVICES:
            item = config["services"][service]
            allowed = common | ({"env_file", "logging"} if service == "n8n" else {"build", "depends_on"})
            require(isinstance(item, dict) and set(item) <= allowed)
            require(item.get("command") is None and item.get("entrypoint") is None)
            require(item["user"] == ("1000:1000" if service == "n8n" else "10001:10001"))
            require(item.get("restart") == "unless-stopped" and item.get("cap_drop") == ["ALL"])
            require(item.get("security_opt") == ["no-new-privileges:true"])
            require(item.get("environment") == expected_environments[service])
            require(item.get("networks") in ({"default": None}, {"default": {}}))
            require(item.get("tmpfs") == ["/tmp"])
            if service != "n8n":
                require(item.get("read_only") is True)
                build = item["build"]
                require(set(build) == {"context", "dockerfile"}
                        and build["context"] == record["release"]
                        and build["dockerfile"] == ("Dockerfile" if service == "api" else "Dockerfile.ui"))
                require(item["image"] == record["images"].get(service, self.image_reference(record, service)))
            else:
                require(item["image"] == record["images"].get("n8n", record["n8n_image"]))
                if resolved_n8n is None:
                    env_file = item["env_file"]
                    require(env_file in ([{"path": str(self.root / "secrets" / "n8n.env"), "required": True}],
                                         [{"path": str(self.root / "secrets" / "n8n.env")}]))
                logging = item.get("logging", {})
                require(logging == {"driver": "local", "options": {"max-size": "10m", "max-file": "3"}})
            bindings = item["ports"]
            require(isinstance(bindings, list) and len(bindings) == 1)
            binding = bindings[0]
            require(set(binding) <= {"host_ip", "published", "target", "protocol", "mode"})
            require(binding["host_ip"] == "127.0.0.1" and str(binding["published"]) == str(record["ports"][service])
                    and binding["target"] == {"api": 8000, "ui": 8501, "n8n": 5678}[service]
                    and binding.get("protocol", "tcp") == "tcp" and binding.get("mode", "ingress") == "ingress")
            volumes = item.get("volumes", [])
            require(isinstance(volumes, list) and len(volumes) == len(mounts[service]))
            seen = set()
            for volume in volumes:
                require(set(volume) <= {"type", "source", "target", "read_only", "bind"})
                target = volume["target"]
                require(target in mounts[service] and target not in seen and volume["type"] == "bind"
                        and volume["source"] == str(mounts[service][target]) and not volume.get("read_only", False))
                require(volume.get("bind", {}) in ({}, {"create_host_path": True}, {"create_host_path": False}))
                seen.add(target)
            if "depends_on" in item:
                dependencies = item["depends_on"]
                require(service == "ui" and set(dependencies) == {"api"}
                        and dependencies["api"] in ({"condition": "service_healthy", "required": True},
                                                   {"condition": "service_healthy"}))
            healthcheck = item["healthcheck"]
            require(isinstance(healthcheck, dict) and set(healthcheck) <=
                    {"test", "interval", "timeout", "retries", "start_period", "start_interval"})
            require(isinstance(healthcheck.get("test"), list) and healthcheck["test"][0] == "CMD")

    @staticmethod
    def image_reference(record: dict, service: str) -> str:
        return (record["n8n_image"] if service == "n8n"
                else f"eduorienta-{record['environment']}-{service}:{record['commit']}")

    def inspect_image(self, reference: str, record: dict) -> str:
        raw = self.run(["docker", "image", "inspect", "--format", "{{json .Id}}", reference], record, timeout=30)
        try:
            value = json.loads(raw)
        except (ValueError, TypeError):
            raise DeployError("Identidade de imagem Docker invalida.") from None
        if not isinstance(value, str) or not IMAGE_ID.fullmatch(value):
            raise DeployError("Identidade de imagem Docker invalida.")
        return value

    def resolve_images(self, record: dict) -> dict:
        return {name: self.inspect_image(self.image_reference(record, name), record) for name in SERVICES}

    def require_images(self, record: dict) -> None:
        # Up/run usam IDs nos tres servicos. Retag em qualquer ambiente nao
        # substitui as imagens originais de uma release ja registrada.
        for name in SERVICES:
            reference = record["images"][name]
            if self.inspect_image(reference, record) != record["images"][name]:
                raise DeployError("Imagem local diverge da release; intervencao manual necessaria.")

    def sources(self, release: Path) -> tuple[dict, list]:
        files, exports = {}, []
        for path in sorted(release.rglob("*")):
            if path.is_dir():
                continue
            regular_file(path)
            relative = path.relative_to(release).as_posix()
            if relative in {"stack-manifest.json", "manifest.json"}:
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            files[relative] = digest
            if relative.startswith("workflows/n8n/") and path.suffix == ".json":
                exports.append(dict(path=relative, sha256=digest))
        return files, exports

    def ui_revision(self, record: dict) -> str:
        # Uma UI de login atualizada separadamente pode ter outra revisao na adocao.
        raw = self.run(["docker", "image", "inspect", "--format", "{{json .Config.Labels}}",
                        record["images"]["ui"]], record, timeout=30)
        try:
            labels = json.loads(raw)
            revision = ({} if labels is None else labels).get("org.opencontainers.image.revision", record["commit"])
            if not SHA.fullmatch(revision):
                raise ValueError
            return revision
        except (AttributeError, TypeError, ValueError):
            raise DeployError("Revisao da imagem UI invalida.") from None

    def manifest_value(self, record: dict) -> dict:
        files, exports = self.sources(Path(record["release"]))
        return dict(schema_version=2, commit=record["commit"], environment=self.environment,
                    api_commit=record["commit"], ui_commit=record.get("ui_commit", record["commit"]),
                    n8n_image=record["n8n_image"], images=record["images"],
                    files=files, n8n_exports=exports)

    def check_manifest(self, record: dict) -> None:
        manifest = read_json(Path(record["release"]) / "stack-manifest.json")
        if (set(manifest) != MANIFEST_KEYS or type(manifest["schema_version"]) is not int
                or manifest != self.manifest_value(record)):
            raise DeployError("Release ou manifesto diverge do registro imutavel.")

    def prepare(self, record: dict, *, adopt=False) -> dict:
        path = Path(record["release"]) / "stack-manifest.json"
        no_symlinks(path)
        if path.exists():
            manifest = read_json(path)
            images = manifest.get("images")
            if not valid_images(images):
                raise DeployError("Manifesto possui imagens invalidas.")
            record["images"] = images
            revision = self.ui_revision(record)
            if revision != record["commit"]:
                record["ui_commit"] = revision
            self.check_manifest(record)
            self.require_images(record)
        else:
            if not adopt:
                self.validate_compose(record)
                self.compose(record, "build", "api", "ui", timeout=1200)
                self.run(["docker", "pull", record["n8n_image"]], record, timeout=600)
                record["images"] = self.resolve_images(record)
            else:
                record["images"] = self.active_images(record, com_cadastro=self.validate_compose(record))
                revision = self.ui_revision(record)
                if revision != record["commit"]:
                    record["ui_commit"] = revision
                if self.inspect_image(record["n8n_image"], record) != record["images"]["n8n"]:
                    raise DeployError("Imagem n8n ativa diverge da versao privada configurada.")
        self.validate_compose(record)
        self.require_images(record)
        return record

    def preflight(self, record: dict) -> bool:
        self.require_images(record)
        com_cadastro = self.validate_compose(record)
        self.compose(record, "run", "--rm", "--no-deps", "--pull", "never", "-T",
                     "--entrypoint", "python", "api", "-B", "-c", SCHEMA_CHECK, timeout=120)
        return com_cadastro

    def verify(self, record: dict, *, com_cadastro: bool) -> None:
        if self.health is not None:
            if not self.health(record):
                raise DeployError("Verificacao de saude da stack falhou.")
        else:
            command = [sys.executable, "-B", str(Path(__file__).with_name("check_vps_runtime.py")),
                       "--project-name", f"eduorienta-{self.environment}"]
            for path in self.compose_files(record):
                command.extend(("--compose-file", str(path)))
            command.extend(("--timeout", "120"))
            self.run(command, record, timeout=420)
        # O smoke checa metadata API, tres healths, rede e bindings; aqui liga
        # os containers saudaveis aos IDs guardados no manifesto.
        if self.active_images(record, com_cadastro=com_cadastro) != record["images"]:
            raise DeployError("Container ativo diverge da imagem registrada.")

    def check_private_keys(self, record: dict, name: str, identifier: str, *, com_cadastro: bool) -> None:
        raw = self.run(["docker", "inspect", "--format", "{{json .Config.Env}}", identifier], record, timeout=30)
        try:
            pairs = json.loads(raw)
            if not isinstance(pairs, list):
                raise ValueError
            env = dict(pair.split("=", 1) for pair in pairs)
            if com_cadastro and name in ("api", "ui"):
                if env.get(CADASTRO_KEY) != self.cadastro_key:
                    raise ValueError
            elif CADASTRO_KEY in env:
                raise ValueError
            for key, value in self.api_keys.items():
                if (name == "api" and env.get(key, "") != value) or (name != "api" and key in env):
                    raise ValueError
        except (AttributeError, TypeError, ValueError):
            raise DeployError("Variaveis privadas divergentes na stack. Valores omitidos.") from None

    def active_images(self, record: dict, *, com_cadastro: bool) -> dict:
        images = {}
        for name in SERVICES:
            identifiers = self.compose(record, "ps", "--quiet", name).split()
            if len(identifiers) != 1 or not re.fullmatch(r"[0-9a-f]{64}", identifiers[0]):
                raise DeployError("Esperado um container por servico.")
            self.check_private_keys(record, name, identifiers[0], com_cadastro=com_cadastro)
            raw = self.run(["docker", "inspect", "--format", "{{json .Image}}", identifiers[0]], record, timeout=30)
            try:
                image = json.loads(raw)
            except ValueError:
                raise DeployError("Identidade do container invalida.") from None
            if not isinstance(image, str) or not IMAGE_ID.fullmatch(image):
                raise DeployError("Identidade da imagem do container invalida.")
            images[name] = image
        return images

    def up(self, record: dict) -> None:
        self.require_images(record)
        com_cadastro = self.validate_compose(record)
        if not self.restoring:
            self.switching = True
        self.compose(record, "up", "-d", "--no-build", "--pull", "never", "--wait",
                     "--wait-timeout", "180", *SERVICES, timeout=240, private_api=True)
        self.verify(record, com_cadastro=com_cadastro)

    def save_manifest(self, record: dict) -> None:
        path = Path(record["release"]) / "stack-manifest.json"
        no_symlinks(path)
        if path.exists():
            self.check_manifest(record)
        else:
            atomic_json(path, self.manifest_value(record), immutable=True)

    def restore_state(self, state: dict, target: dict) -> None:
        """Reconcilia inclusive uma falha de fsync posterior ao os.replace.

        Sob o lock, somente o resultado exato desta tentativa pode substituir
        o estado original. Nunca apaga/sobrescreve um estado desconhecido.
        """
        self.remaining()
        path = self.root / "stack-state.json"
        no_symlinks(path)
        observed = read_json(path) if path.exists() else None
        original = state if state["current"] is not None else None
        if observed == original:
            return
        attempted = dict(schema_version=2, current=target, previous=state["current"])
        if observed != attempted:
            raise DeployError("Estado inesperado durante recuperacao; intervencao manual necessaria.")
        if original is None:
            path.unlink()
            fsync_directory(path.parent)
        else:
            atomic_json(path, original)

    def execute(self, release: Path | None = None, commit: str | None = None, *,
                rollback=False, adopt=False) -> dict:
        if rollback and adopt:
            raise DeployError("Adocao e rollback sao modos exclusivos.")
        self.require_data()
        state = self.state()
        current = state["current"]
        if current and current["ports"] != self.ports:
            raise DeployError("Configuracao de portas diverge do estado registrado.")
        if current and current["n8n_image"] != self.config["n8n_image"]:
            raise DeployError("Mudanca de versao n8n exige migracao manual administrada.")
        if rollback:
            if release is not None or commit is not None or state["previous"] is None:
                raise DeployError("Rollback exige anterior registrado e dispensa release/commit.")
            target = state["previous"]
            if target["n8n_image"] != current["n8n_image"]:
                raise DeployError("Rollback de versao n8n exige operacao manual administrada.")
            if target["ports"] != self.ports:
                raise DeployError("Configuracao de portas diverge da release anterior.")
            self.check_manifest(target)
            self.require_images(target)
            self.validate_compose(target)
        else:
            if release is None or commit is None:
                raise DeployError("Implantacao ou adocao exige release e commit.")
            if adopt and current is not None:
                raise DeployError("Adocao exige ausencia de estado registrado.")
            target = self.prepare(self.record(Path(release), commit), adopt=adopt)
        if current and target["images"]["n8n"] != current["images"]["n8n"]:
            raise DeployError("Mudanca de imagem n8n exige migracao manual administrada.")
        # Exige a versao atual restauravel ANTES de qualquer troca.
        if current is not None:
            cadastro_atual = self.preflight(current)
            if self.active_images(current, com_cadastro=cadastro_atual) != current["images"]:
                raise DeployError("Stack ativa diverge da versao de retorno. Troca recusada.")
        cadastro_alvo = self.preflight(target)
        if adopt:
            self.verify(target, com_cadastro=cadastro_alvo)
            try:
                self.remaining()
                self.save_manifest(target)
                result = dict(schema_version=2, current=target, previous=None)
                atomic_json(self.root / "stack-state.json", result)
                self.remaining()
            except (DeployError, OSError, subprocess.SubprocessError):
                self.start_recovery()
                try:
                    self.restore_state(state, target)
                except (DeployError, OSError, subprocess.SubprocessError):
                    raise DeployError("Adocao e recuperacao do estado falharam; intervencao manual necessaria.") from None
                raise DeployError("Registro da adocao falhou; estado preservado.") from None
            return result
        # Build/pull/config/schema acima nao alteram os tres servicos atuais.
        try:
            self.up(target)
            self.remaining()
            self.save_manifest(target)
            if target == current:
                self.switching = False
                return state
            result = dict(schema_version=2, current=target, previous=current)
            atomic_json(self.root / "stack-state.json", result)
            self.remaining()
            self.switching = False
            return result
        except (DeployError, OSError, subprocess.SubprocessError):
            if not self.switching:
                raise
            self.start_recovery()
            restore_failed = False
            try:
                if current is not None:
                    self.check_manifest(current)
                    self.preflight(current)
                    self.up(current)
                else:
                    self.compose(target, "stop", "--timeout", "30", *SERVICES, timeout=90)
            except (DeployError, OSError, subprocess.SubprocessError):
                restore_failed = True
            try:
                self.restore_state(state, target)
            except (DeployError, OSError, subprocess.SubprocessError):
                restore_failed = True
            if restore_failed:
                raise DeployError("Implantacao e restauracao falharam; intervencao manual necessaria; estado e runtime exigem verificacao.") from None
            raise DeployError("Implantacao falhou; stack anterior restaurada ou tentativa inicial parada; estado preservado.") from None


def public_result(state: dict, mode: str) -> dict:
    return dict(environment=state["current"]["environment"], commit=state["current"]["commit"],
                previous=state["previous"]["commit"] if state["previous"] else None, mode=mode)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--environment", choices=("homologacao", "producao"), required=True)
    parser.add_argument("--release", type=Path)
    parser.add_argument("--commit")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--rollback", action="store_true")
    modes.add_argument("--adopt", action="store_true")
    args = parser.parse_args(argv)
    try:
        if not sys.platform.startswith("linux"):
            raise DeployError("A implantacao exige host Linux.")
        validate_root(args.root, args.environment)
        with deployment_lock(args.root):
            deployment = StackDeployment(args.root, args.environment)
            with recoverable_signals(deployment):
                result = deployment.execute(args.release, args.commit, rollback=args.rollback, adopt=args.adopt)
        mode = "rollback" if args.rollback else "adopt" if args.adopt else "deploy"
        print(json.dumps(public_result(result, mode), ensure_ascii=False))
        return 0
    except (DeployError, OSError, ValueError, TypeError, subprocess.SubprocessError):
        error = sys.exc_info()[1]
        message = str(error) if isinstance(error, DeployError) else "Falha operacional; detalhes privados omitidos."
        print("ERRO: " + message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
