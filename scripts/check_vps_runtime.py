"""Smoke real de API, Streamlit e n8n ja iniciados pelo operador/CI Linux.

Exige Docker Compose e APP_ENV, APP_COMMIT, API_PORT, UI_PORT e N8N_PORT.
O chamador prepara volumes, arquivo secreto externo do n8n, imagens, up inicial
e qualquer migracao explicita. Nao cria contas, nao migra bancos e nao imprime
ambiente, respostas, configuracao ou logs privados.

Sem --exercise-persistence, consulta healths, rede interna, bindings e origens
reais das montagens persistentes do ambiente, sem criar marcadores.
Com a flag, cria quatro marcadores UUID ficticios para reiniciar e recriar
api/ui/n8n, conferindo persistencia apos cada etapa. A limpeza remove apenas os
arquivos exatos desta execucao, com conteudo conferido; nao remove diretorios
ou volumes.

Evidencia operacional local, nao aceite de HTTPS/VPS por outra rede, isolamento
entre ambientes, restauracao, OCR/RAG ou workflows de negocio.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener
from uuid import uuid4


SERVICES = {"api": ("8000/tcp", "API_PORT"), "ui": ("8501/tcp", "UI_PORT"), "n8n": ("5678/tcp", "N8N_PORT")}
API_ROOTS = ("/app/data", "/app/private", "/app/index")
N8N_ROOT = "/home/node/.n8n"
MAX_BODY = 64 * 1024

# Os programas executam dentro dos containers, sem shell e sem dados privados.
PYTHON_NETWORK = """
import json, sys, urllib.request
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('redirect')
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
for url in sys.argv[3:]:
    with opener.open(url, timeout=5) as response:
        raw = response.read(65537)
        if response.status != 200 or len(raw) > 65536:
            raise ValueError('response')
        body = json.loads(raw)
        if not isinstance(body, dict) or body.get('status') != 'ok':
            raise ValueError('status')
        if url.startswith('http://api:'):
            if body.get('commit') != sys.argv[1] or body.get('ambiente') != sys.argv[2]:
                raise ValueError('health')
"""

N8N_NETWORK = """
(async () => {
  const response = await fetch('http://api:8000/health', {
    signal: AbortSignal.timeout(5000), redirect: 'error'
  });
  if (response.status !== 200) throw Error('status');
  const body = await response.json();
  if (body.status !== 'ok' || body.commit !== process.argv[1] || body.ambiente !== process.argv[2]) {
    throw Error('health');
  }
})().catch(() => process.exit(1));
"""

API_MARKER = """
import os, re, stat, sys
from pathlib import Path
mode, marker = sys.argv[1:]
def require(condition):
    if not condition:
        raise ValueError('fixture')
require(mode in {'write', 'read', 'clean'} and re.fullmatch(r'[0-9a-f]{32}', marker))
expected = ('eduorienta-runtime-fixture:' + marker).encode('ascii')
for root in (Path('/app/data'), Path('/app/private'), Path('/app/index')):
    require(root.is_dir() and not root.is_symlink())
    path = root / ('.runtime-smoke-' + marker + '.marker')
    if mode == 'clean' and not path.exists() and not path.is_symlink():
        continue
    if mode == 'write':
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(path, flags, 0o600), 'wb') as stream:
            stream.write(expected)
            stream.flush()
            os.fsync(stream.fileno())
    else:
        require(stat.S_ISREG(path.lstat().st_mode) and not path.is_symlink())
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
            require(stream.read(len(expected) + 1) == expected)
        if mode == 'clean':
            path.unlink()
"""

N8N_MARKER = """
const fs = require('node:fs');
const mode = process.argv[1], marker = process.argv[2];
if (!['write', 'read', 'clean'].includes(mode) || !/^[0-9a-f]{32}$/.test(marker)) process.exit(1);
const root = '/home/node/.n8n', path = root + '/.runtime-smoke-' + marker + '.marker';
const expected = Buffer.from('eduorienta-runtime-fixture:' + marker, 'ascii');
try {
  if (!fs.lstatSync(root).isDirectory() || fs.lstatSync(root).isSymbolicLink()) throw Error('root');
  if (mode === 'write') {
    const fd = fs.openSync(path, fs.constants.O_WRONLY | fs.constants.O_CREAT | fs.constants.O_EXCL |
                           fs.constants.O_NOFOLLOW, 0o600);
    try { fs.writeFileSync(fd, expected); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
  } else {
    let entry;
    try { entry = fs.lstatSync(path); } catch (error) {
      if (mode === 'clean' && error.code === 'ENOENT') process.exit(0);
      throw error;
    }
    if (!entry.isFile() || entry.isSymbolicLink()) throw Error('file');
    const fd = fs.openSync(path, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
    try {
      if (fs.fstatSync(fd).size !== expected.length || !fs.readFileSync(fd).equals(expected)) throw Error('marker');
    } finally { fs.closeSync(fd); }
    if (mode === 'clean') fs.unlinkSync(path);
  }
} catch (_) { process.exit(1); }
"""


class RuntimeCheckError(RuntimeError):
    """Erro sanitizado; nunca inclui stdout/stderr, corpos ou ambiente."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeCheckError("Health redirecionou; esperado endpoint local direto.")


def read_settings() -> tuple[str, str, dict[str, int]]:
    environment, commit = os.environ.get("APP_ENV", ""), os.environ.get("APP_COMMIT", "")
    if environment not in {"homologacao", "producao"} or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise RuntimeCheckError("APP_ENV ou APP_COMMIT invalido; esperado ambiente explicito e SHA completo.")
    ports = {}
    for service, (_, variable) in SERVICES.items():
        value = os.environ.get(variable, "")
        if not re.fullmatch(r"[0-9]{4,5}", value) or not 1024 <= int(value) <= 65535:
            raise RuntimeCheckError(f"{variable} deve ser uma porta entre 1024 e 65535.")
        ports[service] = int(value)
    if len(set(ports.values())) != len(ports):
        raise RuntimeCheckError("API_PORT, UI_PORT e N8N_PORT precisam ser distintas.")
    return environment, commit, ports


class RuntimeCheck:
    def __init__(self, project: str, files: list[Path], timeout: int):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", project):
            raise RuntimeCheckError("Nome de projeto Compose invalido.")
        if any(not path.is_file() for path in files):
            raise RuntimeCheckError("Arquivo Compose local ausente ou invalido.")
        self.base = ["docker", "compose", "--project-name", project]
        for path in files:
            self.base.extend(("--file", str(path.resolve())))
        self.timeout = timeout
        self.environment, self.commit, self.ports = read_settings()
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def command(self, arguments: list[str], step: str, *, timeout: int = 30) -> str:
        try:
            result = subprocess.run(arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, check=False, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            raise RuntimeCheckError(f"Nao foi possivel concluir {step}; saida privada omitida.") from None
        if result.returncode:
            raise RuntimeCheckError(f"Falhou {step}; saida privada omitida.")
        return result.stdout

    def compose(self, arguments: list[str], step: str, *, timeout: int = 30) -> str:
        return self.command([*self.base, *arguments], step, timeout=timeout)

    def inspect(self, identifier: str, field: str):
        raw = self.command(["docker", "inspect", "--format", "{{json ." + field + "}}", identifier],
                           "inspecao restrita do container")
        try:
            return json.loads(raw)
        except ValueError:
            raise RuntimeCheckError("Inspecao Docker retornou estrutura invalida.") from None

    def containers(self) -> dict[str, str]:
        containers = {}
        for service in SERVICES:
            identifiers = self.compose(["ps", "--quiet", service], f"localizacao de {service}").split()
            if len(identifiers) != 1 or not re.fullmatch(r"[0-9a-f]{64}", identifiers[0]):
                raise RuntimeCheckError(f"Esperado exatamente um container ativo para {service}.")
            containers[service] = identifiers[0]
            ports = self.inspect(identifiers[0], "NetworkSettings.Ports")
            if not isinstance(ports, dict):
                raise RuntimeCheckError(f"Bindings invalidos em {service}.")
            expected, seen = SERVICES[service][0], False
            for destination, bindings in ports.items():
                for binding in bindings or []:
                    try:
                        address = ipaddress.ip_address(binding["HostIp"])
                        valid = (address.is_loopback and destination == expected
                                 and binding["HostPort"] == str(self.ports[service]))
                    except (ValueError, KeyError, TypeError):
                        valid = False
                    if not valid:
                        raise RuntimeCheckError(f"Porta de {service} publicada fora do loopback/porta esperados.")
                    seen = seen or address == ipaddress.ip_address("127.0.0.1")
            if not seen:
                raise RuntimeCheckError(f"Binding IPv4 de loopback ausente em {service}.")
        return containers

    def host_health(self) -> None:
        paths = {"api": "/health", "ui": "/_stcore/health", "n8n": "/healthz/readiness"}
        for service, path in paths.items():
            with self.opener.open(f"http://127.0.0.1:{self.ports[service]}{path}", timeout=5) as response:
                raw = response.read(MAX_BODY + 1)
                if response.status != 200 or len(raw) > MAX_BODY:
                    raise RuntimeCheckError("Health local retornou resposta invalida.")
            if service == "ui":
                valid = raw.strip().lower() == b"ok"
            else:
                body = json.loads(raw)
                valid = isinstance(body, dict) and body.get("status") == "ok"
                if valid and service == "api":
                    valid = body.get("commit") == self.commit and body.get("ambiente") == self.environment
            if not valid:
                raise RuntimeCheckError("Health local nao corresponde ao servico/commit/ambiente esperados.")

    def health(self) -> None:
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self.host_health()
                break
            except (RuntimeCheckError, URLError, OSError, ValueError):
                if time.monotonic() >= deadline:
                    raise RuntimeCheckError("Prazo esgotado nos tres healths locais; respostas privadas omitidas.") from None
                time.sleep(min(1, max(0, deadline - time.monotonic())))
        self.compose(["exec", "-T", "n8n", "node", "-e", N8N_NETWORK, self.commit, self.environment],
                     "rede interna n8n para API")
        self.compose(["exec", "-T", "api", "python", "-B", "-c", PYTHON_NETWORK, self.commit, self.environment,
                      "http://n8n:5678/healthz/readiness"], "rede interna API para n8n")
        self.compose(["exec", "-T", "ui", "python", "-B", "-c", PYTHON_NETWORK, self.commit, self.environment,
                      "http://api:8000/health", "http://n8n:5678/healthz/readiness"],
                     "rede interna UI para API e n8n")

    def require_mounts(self, containers: dict[str, str]) -> None:
        if self.environment not in {"homologacao", "producao"}:
            raise RuntimeCheckError("Ambiente invalido para conferir montagens persistentes.")
        # Docker retorna caminhos Linux; comparar texto exato evita que Windows
        # normalize fontes POSIX nos testes e recusa aliases com .., // ou / final.
        # O engine tambem rejeita symlinks nos caminhos do host antes do deploy.
        shared = "/srv/eduorienta-" + self.environment + "/shared/"
        expected = {"api": {"/app/data": "data", "/app/logs": "logs",
                            "/app/private": "private", "/app/index": "chroma"},
                    "ui": {},
                    "n8n": {N8N_ROOT: "n8n"}}
        if not isinstance(containers, dict) or any(not isinstance(containers.get(name), str) for name in expected):
            raise RuntimeCheckError("Containers obrigatorios ausentes na verificacao de montagens.")
        sources = set()
        for service, destinations in expected.items():
            mounts = self.inspect(containers[service], "Mounts")
            if not isinstance(mounts, list) or any(not isinstance(mount, dict) for mount in mounts):
                raise RuntimeCheckError(f"Volumes invalidos em {service}.")
            seen_destinations = set()
            for mount in mounts:
                destination = mount.get("Destination")
                if not isinstance(destination, str) or destination in seen_destinations:
                    raise RuntimeCheckError("Destino de montagem invalido ou duplicado.")
                seen_destinations.add(destination)
                temporary = (destination == "/tmp" and mount.get("Type") == "tmpfs"
                             and mount.get("RW") is True and mount.get("Source", "") == "")
                if destination not in destinations and not temporary:
                    # Um bind filho pode ocultar o SQLite mesmo com /app/data
                    # correto; binds pais tambem podem substituir codigo/dados.
                    raise RuntimeCheckError("Montagem extra fora dos destinos permitidos da stack.")
            for destination, directory in destinations.items():
                matches = [mount for mount in mounts if mount.get("Destination") == destination]
                if len(matches) != 1 or matches[0].get("Type") != "bind" or matches[0].get("RW") is not True:
                    raise RuntimeCheckError(f"Bind mount persistente gravavel obrigatorio ausente em {service}.")
                source = matches[0].get("Source")
                if not isinstance(source, str) or source != shared + directory or source in sources:
                    raise RuntimeCheckError("Origem real da montagem diverge do diretorio persistente exclusivo do ambiente.")
                sources.add(source)

    def marker(self, service: str, mode: str, identifier: str) -> None:
        program = ["python", "-B", "-c", API_MARKER] if service == "api" else ["node", "-e", N8N_MARKER]
        self.compose(["exec", "-T", service, *program, mode, identifier], f"marcador fixture em {service} ({mode})")

    def exercise(self, containers: dict[str, str]) -> None:
        self.require_mounts(containers)
        marker, attempted = uuid4().hex, []
        try:
            for service in ("api", "n8n"):
                attempted.append(service)
                self.marker(service, "write", marker)
            self.compose(["restart", "--timeout", "30", *SERVICES], "reinicio explicito dos tres servicos",
                         timeout=self.timeout + 30)
            self.health()
            restarted = self.containers()
            if restarted != containers:
                raise RuntimeCheckError("Os containers mudaram durante o reinicio; esperados os mesmos IDs.")
            self.require_mounts(restarted)
            for service in attempted:
                self.marker(service, "read", marker)
            self.compose(["up", "-d", "--no-deps", "--force-recreate", "--no-build", "--wait",
                          "--wait-timeout", str(self.timeout), *SERVICES], "recriacao explicita dos tres servicos",
                         timeout=self.timeout + 30)
            self.health()
            recreated = self.containers()
            if any(recreated[service] == containers[service] for service in SERVICES):
                raise RuntimeCheckError("Um dos tres containers nao foi recriado.")
            self.require_mounts(recreated)
            for service in attempted:
                self.marker(service, "read", marker)
        finally:
            failed = []
            for service in attempted:
                try:
                    self.marker(service, "clean", marker)
                except RuntimeCheckError:
                    failed.append(service)
            if failed:
                print("Limpeza de fixture incompleta em " + ", ".join(failed)
                      + "; marcador exato: .runtime-smoke-" + marker + ".marker", file=sys.stderr)
                if sys.exc_info()[0] is None:
                    raise RuntimeCheckError("Verificacao concluida com falha na limpeza dos marcadores.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project-name", required=True, help="Projeto Compose explicito dos tres servicos ja iniciados.")
    parser.add_argument("--compose-file", "-f", action="append", type=Path, required=True,
                        help="Arquivo Compose local; repetir na mesma ordem do up inicial (base e overlay).")
    parser.add_argument("--timeout", type=int, default=120,
                        help="Prazo por etapa de health/reinicio/recriacao: 1 a 600 segundos.")
    parser.add_argument("--exercise-persistence", action="store_true",
                        help="Autoriza criar quatro arquivos fixture, reiniciar e recriar api/ui/n8n e limpar so esses arquivos.")
    args = parser.parse_args(argv)
    try:
        if not sys.platform.startswith("linux"):
            raise RuntimeCheckError("Este smoke real deve executar no host Linux com Docker Compose.")
        if not 1 <= args.timeout <= 600:
            raise RuntimeCheckError("--timeout deve estar entre 1 e 600 segundos.")
        check = RuntimeCheck(args.project_name, args.compose_file, args.timeout)
        check.health()
        containers = check.containers()
        check.require_mounts(containers)
        if args.exercise_persistence:
            check.exercise(containers)
        print("OK: tres healths, commit/ambiente, rede interna, portas de loopback e origens persistentes conferidos."
              + (" Persistencia conferida apos reiniciar e recriar os tres servicos; marcadores removidos."
                 if args.exercise_persistence else " Persistencia nao exercitada (flag ausente)."))
        return 0
    except (RuntimeCheckError, OSError, ValueError, TypeError):
        # O texto de falhas de bibliotecas/Compose pode conter configuracao privada.
        error = sys.exc_info()[1]
        message = str(error) if isinstance(error, RuntimeCheckError) else "Falha operacional; detalhes privados omitidos."
        print("ERRO: " + message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
