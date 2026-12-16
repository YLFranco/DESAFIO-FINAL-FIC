"""Exercicio real de promocao e rollback da stack, somente em fixture Linux.

O CI inicia API/UI/n8n, provisiona volumes, executa a migracao administrativa
e cria ROOT/.api04-runtime-fixture antes deste comando. Nao usar na VPS.
As releases B/C sao copias ficticias de A; C compila, mas anuncia commit errado
no /health. Nenhum hook e adicionado a aplicacao versionada.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
from urllib.error import URLError
from uuid import uuid4

from check_vps_runtime import RuntimeCheck, RuntimeCheckError


FIXTURE_SENTINEL = "eduorienta-api04-runtime-fixture\n"
COMMIT_B = "b" * 40
COMMIT_C = "c" * 40
INVALID_COMMIT = "0" * 40
ENGINE_WATCHDOG_SECONDS = 2400
# Somente textos literais revisados do engine. Nunca refletir stderr desconhecido,
# mesmo que comece por ERRO:, nem traceback, stdout ou saida dos subprocessos.
ENGINE_PUBLIC_ERRORS = frozenset({
    "A implantacao exige host Linux.",
    "A raiz deve ser preparada previamente pelo operador.",
    "Adocao e rollback sao modos exclusivos.",
    "Adocao exige ausencia de estado registrado.",
    "Arquivo JSON invalido; detalhes privados omitidos.",
    "Arquivo regular obrigatorio ausente ou invalido.",
    "Caminho simbolico proibido.",
    "Comando operacional falhou; saida privada omitida.",
    "Commit deve ser um SHA completo.",
    "Compose efetivo viola o contrato restrito da stack.",
    "Configuracao de portas diverge da release anterior.",
    "Configuracao de portas diverge do estado registrado.",
    "Configuracao privada possui chaves invalidas.",
    "Container ativo diverge da imagem registrada.",
    "Dados persistentes devem ser preparados pelo operador.",
    "Diretorio privado deve ser preparado previamente.",
    "Entrada irregular na release.",
    "Esperado um container por servico.",
    "Estado da stack invalido.",
    "Estado possui releases duplicadas.",
    "Estrutura JSON invalida.",
    "Identidade da imagem do container invalida.",
    "Identidade de imagem Docker invalida.",
    "Identidade do container invalida.",
    "Imagem local diverge da release; intervencao manual necessaria.",
    "Imagem n8n ativa diverge da versao privada configurada.",
    "Implantacao interrompida por sinal operacional.",
    "Implantacao ou adocao exige release e commit.",
    "Lock de implantacao invalido.",
    "Manifesto possui imagens invalidas.",
    "Mudanca de imagem n8n exige migracao manual administrada.",
    "Mudanca de versao n8n exige migracao manual administrada.",
    "Outra implantacao esta em andamento.",
    "Portas devem ser distintas e estar entre 1024 e 65535.",
    "Prazo global da operacao esgotado.",
    "Raiz ou ambiente de implantacao invalido.",
    "Registro da adocao falhou; estado preservado.",
    "Registro de estado invalido.",
    "Release deve ser ROOT/releases/COMMIT.",
    "Release local ausente.",
    "Release ou manifesto diverge do registro imutavel.",
    "Rollback de versao n8n exige operacao manual administrada.",
    "Rollback exige anterior registrado e dispensa release/commit.",
    "Segredos exigem dono root e permissoes privadas 700/600.",
    "Verificacao de saude da stack falhou.",
    "n8n exige imagem com versao exata; tags moveis sao proibidas.",
})

SQLITE_FIXTURE = """
import re, sys
from pathlib import Path
from app.persistence import Database
from app.persistence.models import Usuario
mode, marker = sys.argv[1:]
assert mode in {'write', 'read', 'clean'} and re.fullmatch(r'[0-9a-f]{32}', marker)
identifier, expected = 'CI-STACK-' + marker, 'DADO FICTICIO API04 ' + marker
db = Database(Path('/app/data/operacional.sqlite3'))
try:
    if mode == 'write':
        with db.transaction() as session:
            assert session.get(Usuario, identifier) is None
            session.add(Usuario(id=identifier, nome=expected))
    elif mode == 'read':
        with db.session() as session:
            row = session.get(Usuario, identifier)
            assert row is not None and row.nome == expected
    else:
        with db.transaction() as session:
            row = session.get(Usuario, identifier)
            if row is not None:
                assert row.nome == expected
                session.delete(row)
finally:
    db.close()
"""


def public_engine_error(stderr: str) -> str:
    for message in ENGINE_PUBLIC_ERRORS:
        if stderr in {"ERRO: " + message, "ERRO: " + message + "\n", "ERRO: " + message + "\r\n"}:
            return message
    return "Engine falhou; diagnostico privado omitido."


class StackSmoke:
    def __init__(self, root: Path, environment: str, commit: str, timeout: int):
        self.root, self.environment, self.commit, self.timeout = root, environment, commit, timeout
        self.engine = Path(__file__).resolve().with_name("deploy_stack.py")
        self.release_a = root / "releases" / commit
        self.marker = uuid4().hex
        self.attempted: list[str] = []

    def validate_fixture(self) -> None:
        if not sys.platform.startswith("linux") or os.geteuid() != 0:
            raise RuntimeCheckError("Executar somente como root no runner Linux de fixture.")
        if self.environment not in {"homologacao", "producao"}:
            raise RuntimeCheckError("Ambiente de fixture invalido.")
        if not re.fullmatch(r"[0-9a-f]{40}", self.commit) or self.commit in {COMMIT_B, COMMIT_C, INVALID_COMMIT}:
            raise RuntimeCheckError("Commit A precisa ser SHA completo distinto dos commits de fixture.")
        expected = Path("/srv") / ("eduorienta-" + self.environment)
        if self.root != expected or self.root.resolve() != expected:
            raise RuntimeCheckError("Raiz de fixture deve ser /srv/eduorienta-AMBIENTE.")
        for path in (self.root, *self.root.parents, self.release_a, self.root / "secrets"):
            if path.is_symlink():
                raise RuntimeCheckError("Fixture nao admite links simbolicos nos caminhos operacionais.")
        sentinel = self.root / ".api04-runtime-fixture"
        if (sentinel.is_symlink() or not sentinel.is_file()
                or sentinel.read_text(encoding="utf-8") != FIXTURE_SENTINEL):
            raise RuntimeCheckError("Marcador explicito de fixture CI ausente; nao executar na VPS.")
        if (self.root / "stack-state.json").exists():
            raise RuntimeCheckError("Fixture exige stack sem estado previo; nao sobrescrever estado operacional.")
        if not self.engine.is_file() or not self.release_a.is_dir():
            raise RuntimeCheckError("Engine ou release A da fixture ausentes.")
        for commit in (COMMIT_B, COMMIT_C):
            path = self.root / "releases" / commit
            if path.exists() or path.is_symlink():
                raise RuntimeCheckError("Release B/C ja existe; usar runner limpo, sem remover releases automaticamente.")
        config = json.loads((self.root / "secrets" / "deploy.json").read_text(encoding="utf-8"))
        for name in ("api", "ui", "n8n"):
            value = config[name + "_port"]
            if type(value) is not int or not 1024 <= value <= 65535:
                raise RuntimeCheckError("Porta da configuracao privada invalida.")
            variable = name.upper() + "_PORT"
            if variable in os.environ and os.environ[variable] != str(value):
                raise RuntimeCheckError("Portas do CI divergem da configuracao privada.")
            os.environ[variable] = str(value)
        os.environ.update(APP_ENV=self.environment, SHARED_DIR=str(self.root / "shared"),
                          N8N_IMAGE=config["n8n_image"], N8N_ENV_FILE=str(self.root / "secrets" / "n8n.env"))

    def check(self, commit: str) -> RuntimeCheck:
        os.environ["APP_COMMIT"] = commit
        release = self.root / "releases" / commit
        return RuntimeCheck("eduorienta-" + self.environment,
                            [release / "deploy" / "compose.yml", release / "deploy" / "compose.vps.yml"],
                            self.timeout)

    def engine_arguments(self, commit: str | None = None, *, mode: str | None = None) -> list[str]:
        arguments = [sys.executable, "-B", str(self.engine), "--root", str(self.root),
                     "--environment", self.environment]
        if commit:
            arguments.extend(("--release", str(self.root / "releases" / commit), "--commit", commit))
        if mode:
            arguments.append("--" + mode)
        return arguments

    def deploy(self, commit: str | None = None, *, mode: str | None = None) -> None:
        try:
            result = subprocess.run(self.engine_arguments(commit, mode=mode), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                    check=False, timeout=ENGINE_WATCHDOG_SECONDS)
        except (OSError, subprocess.SubprocessError):
            raise RuntimeCheckError("Nao foi possivel concluir engine de stack; detalhes privados omitidos.") from None
        if result.returncode:
            raise RuntimeCheckError("Falhou engine de stack " + (mode or "deploy") + ": "
                                    + public_engine_error(result.stderr))

    def state(self, current: str, previous: str | None) -> dict:
        value = json.loads((self.root / "stack-state.json").read_text(encoding="utf-8"))
        if (not isinstance(value, dict) or not isinstance(value.get("current"), dict)
                or value.get("schema_version") != 2 or value["current"].get("commit") != current
                or (value.get("previous") or {}).get("commit") != previous):
            raise RuntimeCheckError("Estado schema2 nao corresponde a promocao/rollback esperados.")
        record = value["current"]
        manifest = json.loads((self.root / "releases" / current / "stack-manifest.json").read_text(encoding="utf-8"))
        if (manifest.get("schema_version") != 2 or manifest.get("commit") != current
                or record.get("images") != manifest.get("images")):
            raise RuntimeCheckError("Manifesto de stack e IDs de imagem divergem do estado.")
        return value

    def copy_release(self, commit: str, *, broken: bool = False) -> None:
        # Somente codigo da release A; segredos/dados estao fora e nao sao copiados.
        for entry in self.release_a.rglob("*"):
            if entry.is_symlink() or (not entry.is_dir() and not stat.S_ISREG(entry.lstat().st_mode)):
                raise RuntimeCheckError("Release A de fixture contem link ou arquivo especial.")
        target = self.root / "releases" / commit
        shutil.copytree(self.release_a, target, ignore=shutil.ignore_patterns(
            "stack-manifest.json", "manifest.json", "__pycache__", "*.pyc"))
        if broken:
            path = target / "app" / "main.py"
            source = path.read_text(encoding="utf-8")
            needle = "commit=config.app_commit,"
            if source.count(needle) != 1:
                raise RuntimeCheckError("Nao foi possivel preparar falha verificavel na fixture C.")
            path.write_text(source.replace(needle, f"commit='{INVALID_COMMIT}',"), encoding="utf-8")
        (target / ".api04-release-fixture").write_text(FIXTURE_SENTINEL, encoding="utf-8")

    def sqlite(self, check: RuntimeCheck, mode: str) -> None:
        check.compose(["exec", "-T", "api", "python", "-B", "-c", SQLITE_FIXTURE, mode, self.marker],
                      "registro SQLite ficticio " + mode)

    def verify(self, commit: str) -> RuntimeCheck:
        check = self.check(commit)
        check.health()
        check.require_mounts(check.containers())
        for service in ("api", "n8n"):
            check.marker(service, "read", self.marker)
        self.sqlite(check, "read")
        return check

    def failing_deploy(self) -> None:
        baseline = (self.root / "stack-state.json").read_bytes()
        observer = self.check(COMMIT_C)
        observed_invalid_health = False
        process = subprocess.Popen(self.engine_arguments(COMMIT_C), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + ENGINE_WATCHDOG_SECONDS
        try:
            while process.poll() is None:
                try:
                    with observer.opener.open(f"http://127.0.0.1:{observer.ports['api']}/health", timeout=2) as response:
                        body = json.loads(response.read(65537))
                    if (response.status == 200 and body.get("status") == "ok"
                            and body.get("commit") == INVALID_COMMIT
                            and body.get("ambiente") == self.environment):
                        identifiers = observer.compose(["ps", "--quiet", "api"], "observacao da fixture C").split()
                        if len(identifiers) == 1:
                            raw = observer.command(["docker", "image", "inspect", "--format", "{{json .Id}}",
                                                    f"eduorienta-{self.environment}-api:{COMMIT_C}"],
                                                   "identidade da imagem candidata C")
                            image = json.loads(raw)
                            if isinstance(image, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", image):
                                observed_invalid_health |= observer.inspect(identifiers[0], "Image") == image
                except (RuntimeCheckError, URLError, OSError, ValueError, AttributeError):
                    pass
                if time.monotonic() >= deadline:
                    raise RuntimeCheckError("Engine C excedeu o prazo; restauracao exige inspecao da fixture.")
                time.sleep(0.25)
            if process.returncode == 0 or not observed_invalid_health:
                raise RuntimeCheckError("Fixture C nao demonstrou build e runtime de commit invalido com exit de falha.")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
        if (self.root / "stack-state.json").read_bytes() != baseline:
            raise RuntimeCheckError("Falha C alterou o estado confirmado da release A.")
        self.state(self.commit, COMMIT_B)
        self.verify(self.commit)

    def run(self) -> None:
        self.validate_fixture()
        check = self.check(self.commit)
        check.health()
        check.require_mounts(check.containers())
        self.deploy(self.commit, mode="adopt")
        self.state(self.commit, None)
        try:
            for service in ("api", "n8n"):
                self.attempted.append(service)
                check.marker(service, "write", self.marker)
            self.attempted.append("sqlite")
            self.sqlite(check, "write")
            print("Fixture A adotada; quatro marcadores e registro SQLite ficticios criados.", flush=True)
            self.copy_release(COMMIT_B)
            self.deploy(COMMIT_B)
            self.state(COMMIT_B, self.commit)
            self.verify(COMMIT_B)
            print("Fixture B promovida; tres healths e persistencia conferidos.", flush=True)
            self.deploy(mode="rollback")
            self.state(self.commit, COMMIT_B)
            self.verify(self.commit)
            print("Rollback B para A confirmado nos tres servicos e nos dados ficticios.", flush=True)
            self.copy_release(COMMIT_C, broken=True)
            self.failing_deploy()
            print("Fixture C compilou e iniciou com health invalido; engine falhou e restaurou A.", flush=True)
        finally:
            failed = []
            # Nao interromper/remover stacks ou releases em uma falha de fixture.
            for target in reversed(self.attempted):
                try:
                    if target == "sqlite":
                        self.sqlite(check, "clean")
                    else:
                        check.marker(target, "clean", self.marker)
                except RuntimeCheckError:
                    failed.append(target)
            if failed:
                print("Limpeza de fixture incompleta; UUID " + self.marker + "; alvos " + ", ".join(failed), file=sys.stderr)
                if sys.exc_info()[0] is None:
                    raise RuntimeCheckError("Falha ao limpar apenas os marcadores desta fixture.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=None)
    parser.add_argument("--environment", default=os.environ.get("APP_ENV", "homologacao"))
    parser.add_argument("--commit", default=os.environ.get("APP_COMMIT", ""))
    parser.add_argument("--timeout", type=int, default=180, help="Prazo de health dos tres servicos, 1 a 600 segundos.")
    args = parser.parse_args(argv)
    try:
        if not 1 <= args.timeout <= 600:
            raise RuntimeCheckError("Timeout precisa estar entre 1 e 600 segundos.")
        root = args.root or Path("/srv") / ("eduorienta-" + args.environment)
        StackSmoke(root, args.environment, args.commit, args.timeout).run()
        print("OK: deploy/rollback reais de API/UI/n8n, falha C e persistencia na fixture Linux; nao e aceite VPS.")
        return 0
    except (RuntimeCheckError, OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        error = sys.exc_info()[1]
        message = str(error) if isinstance(error, RuntimeCheckError) else "Falha operacional da fixture; detalhes privados omitidos."
        print("ERRO: " + message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
