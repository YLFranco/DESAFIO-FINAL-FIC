"""Smoke Linux/CI de Nginx, TLS e WebSocket com API/Streamlit ja iniciados.

Executar como root apos instalar nginx, openssl e curl no runner. Requer portas
80/443 livres; nao para servicos existentes nem altera arquivos em /etc.
Usa somente dominios .example e certificados fixture temporarios, confiados
explicitamente. O teste nao emite certificado publico nem representa aceite
de um dominio real. A API e a UI reais devem estar nas portas de loopback
informadas. Nao exige Docker neste script nem chama a VPS.
"""

from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from hashlib import sha1
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.render_https import DEFAULT_ACME_ROOT, render_http, render_https  # noqa: E402

DOMAIN = "homolog.eduorienta.example"
ALIAS = "www.eduorienta.example"
MAX_BODY = 64 * 1024
BOUNDARY_PATHS = ("/api/v1/contratos", "/health/", "/rest/settings", "/webhook/fixture")


class HTTPSCheckError(RuntimeError):
    """Diagnostico fixo, sem corpos, credenciais ou saidas de subprocessos."""


def require(condition, message):
    if not condition:
        raise HTTPSCheckError(message)


def checked(command, step):
    result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, check=False, timeout=30)
    require(result.returncode == 0, "Falhou " + step + "; saida omitida.")
    return result.stdout


def require_free_ports(ports=(80, 443)):
    for port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as channel:
            # Permite repetir o fixture apos TIME_WAIT, sem SO_REUSEPORT e sem
            # aceitar uma porta que continua ocupada por um listener ativo.
            channel.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            channel.bind(("127.0.0.1", port))


def check_boundary(path, status, headers):
    require(path in BOUNDARY_PATHS, "Rota nao pertence ao fixture de fronteira.")
    content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    json_response = content_type == "application/json" or content_type.endswith("+json")
    valid = status in {200, 404} and not json_response
    if path == "/health/" and status in {301, 308}:
        # Streamlit normaliza a barra final. O unico destino aceito e o health
        # que ja e publico; nao seguir redirects nem aceitar outra rota/host.
        valid = headers.get("location") == "/health" and not json_response
    label = content_type if re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", content_type) else "ausente/outra"
    require(valid, f"Fronteira fixture {path}: status={status}, content-type={label}.")


def fixture_certificate(root):
    directory = root / "certificates" / DOMAIN
    directory.mkdir(parents=True, mode=0o700)
    configuration = root / "certificate.cnf"
    configuration.write_text(f"""[req]
prompt = no
distinguished_name = subject
x509_extensions = extensions
[subject]
CN = {DOMAIN}
[extensions]
basicConstraints = critical,CA:TRUE
keyUsage = critical,digitalSignature,keyEncipherment,keyCertSign
extendedKeyUsage = serverAuth
subjectAltName = DNS:{DOMAIN},DNS:{ALIAS}
""", encoding="ascii")
    certificate = directory / "fullchain.pem"
    key = directory / "privkey.pem"
    checked(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-nodes", "-days", "1",
             "-config", str(configuration), "-keyout", str(key), "-out", str(certificate)],
            "geracao do certificado fixture")
    key.chmod(0o600)
    checked(["openssl", "verify", "-CAfile", str(certificate), str(certificate)], "confianca do fixture")
    return certificate


def configuration(fragment, root, acme_root):
    # Somente o fixture muda binds/logs/ACME para locais privados do runner.
    # O restante do include e o renderer de producao, inclusive TLS e proxies.
    fragment = re.sub(r"(?m)^(\s*)listen 80;", r"\1listen 127.0.0.1:80;", fragment)
    fragment = re.sub(r"(?m)^(\s*)listen 443 ssl;", r"\1listen 127.0.0.1:443 ssl;", fragment)
    fragment = fragment.replace("listen [::]:80;", "listen [::1]:80;")
    fragment = fragment.replace("listen [::]:443 ssl;", "listen [::1]:443 ssl;")
    fragment = re.sub(r"(?m)^(\s*)access_log /var/log/nginx/[^;]+;",
                      lambda match: match[1] + "access_log off;", fragment)
    fragment = fragment.replace("root " + DEFAULT_ACME_ROOT + ";", "root " + str(acme_root) + ";")
    listeners = re.findall(r"(?m)^\s*listen\s+([^;]+);", fragment)
    require(listeners and all(value.startswith(("127.0.0.1:", "[::1]:")) for value in listeners),
            "Fixture tentou abrir listener fora do loopback.")
    return f"""worker_processes 1;
pid {root}/nginx.pid;
error_log {root}/nginx-error.log warn;
events {{ worker_connections 64; }}
http {{
    access_log off;
    default_type application/octet-stream;
{fragment}
}}
"""


@contextmanager
def nginx(config, root):
    checked(["nginx", "-t", "-p", str(root) + "/", "-c", str(config)], "nginx -t")
    process = subprocess.Popen(["nginx", "-p", str(root) + "/", "-c", str(config), "-g", "daemon off;"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        deadline = time.monotonic() + 15
        while True:
            require(process.poll() is None, "Nginx fixture encerrou antes de atender.")
            try:
                with socket.create_connection(("127.0.0.1", 80), timeout=1):
                    break
            except OSError:
                require(time.monotonic() < deadline, "Nginx fixture nao abriu loopback no prazo.")
                time.sleep(0.1)
        yield
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGQUIT)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)


def request(host, path, context=None, raw_host=None):
    connection = socket.create_connection(("127.0.0.1", 443 if context else 80), timeout=5)
    if context:
        connection = context.wrap_socket(connection, server_hostname=host)
    try:
        connection.sendall((f"GET {path} HTTP/1.1\r\nHost: {raw_host or host}\r\n"
                            "Connection: close\r\n\r\n").encode("ascii"))
        response = http.client.HTTPResponse(connection)
        try:
            response.begin()
        except http.client.RemoteDisconnected:
            return 0, {}, b""
        data = response.read(MAX_BODY + 1)
        require(len(data) <= MAX_BODY, "Resposta fixture excedeu o limite.")
        return response.status, {key.lower(): value for key, value in response.getheaders()}, data
    finally:
        connection.close()


def websocket(context):
    key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
    with socket.create_connection(("127.0.0.1", 443), timeout=5) as plain:
        with context.wrap_socket(plain, server_hostname=DOMAIN) as connection:
            connection.sendall((f"GET /_stcore/stream HTTP/1.1\r\nHost: {DOMAIN}\r\n"
                                "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                                f"Origin: https://{DOMAIN}\r\nSec-WebSocket-Protocol: streamlit\r\n\r\n")
                               .encode("ascii"))
            data = b""
            while b"\r\n\r\n" not in data and len(data) <= MAX_BODY:
                chunk = connection.recv(4096)
                if not chunk:
                    break
                data += chunk
            headers = data.split(b"\r\n\r\n", 1)[0].decode("ascii")
            rows = headers.split("\r\n")
            require(rows[0].split(" ")[1:2] == ["101"], "Upgrade WebSocket nao retornou 101.")
            fields = dict((key.lower(), value.strip()) for key, value in
                          (row.split(":", 1) for row in rows[1:] if ":" in row))
            expected = base64.b64encode(sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11")
                                            .encode("ascii")).digest()).decode("ascii")
            require(fields.get("sec-websocket-accept") == expected,
                    "WebSocket nao confirmou a chave do handshake.")
            require(fields.get("upgrade", "").lower() == "websocket", "Upgrade WebSocket ausente.")


def exercise(root, ui_port, api_port, commit, environment):
    certificate = fixture_certificate(root)
    acme_root = root / "acme"
    challenge = acme_root / ".well-known" / "acme-challenge"
    challenge.mkdir(parents=True)
    for directory in (acme_root, challenge.parent, challenge):
        directory.chmod(0o755)
    challenge_file = challenge / "fixture-check"
    challenge_file.write_text("eduorienta-acme-fixture", encoding="ascii")
    challenge_file.chmod(0o644)
    http_file, tls_file = root / "http.conf", root / "https.conf"
    http_file.write_text(configuration(render_http(DOMAIN, ui_port, api_port, str(acme_root),
                                                  redirect_domains=(ALIAS,)), root, acme_root), encoding="ascii")
    tls_file.write_text(configuration(render_https(DOMAIN, ui_port, api_port, redirect_domains=(ALIAS,),
                                                  certificate_root=str(root / "certificates")), root, acme_root),
                        encoding="ascii")
    with nginx(http_file, root):
        for host in (DOMAIN, ALIAS):
            require(request(host, "/")[0] == 503, "Bootstrap HTTP publicou aplicacao antes do TLS.")
            require(request(host, "/health")[0] == 503, "Bootstrap HTTP publicou a API.")
            status, _, body = request(host, "/.well-known/acme-challenge/fixture-check")
            require(status == 200 and body == b"eduorienta-acme-fixture", "Desafio ACME fixture nao foi servido.")
        require(request(DOMAIN, "/", raw_host="unlisted.eduorienta.example")[0] == 0,
                "Bootstrap aceitou Host fora da lista.")
    with nginx(tls_file, root):
        try:
            with socket.create_connection(("127.0.0.1", 443), timeout=5) as plain:
                with ssl.create_default_context().wrap_socket(plain, server_hostname=DOMAIN):
                    pass
        except ssl.SSLCertVerificationError:
            pass
        else:
            raise HTTPSCheckError("Fixture foi aceito sem a CA explicita.")
        context = ssl.create_default_context(cafile=str(certificate))
        data = checked(["curl", "--fail", "--silent", "--show-error", "--noproxy", "*", "--max-time", "10",
                        "--max-filesize", str(MAX_BODY), "--cacert", str(certificate), "--resolve",
                        f"{DOMAIN}:443:127.0.0.1", f"https://{DOMAIN}/health"], "TLS com curl --cacert")
        health = json.loads(data)
        require(isinstance(health, dict) and health.get("status") == "ok" and health.get("commit") == commit
                and health.get("ambiente") == environment, "Health HTTPS nao corresponde a API esperada.")
        status, headers, _ = request(DOMAIN, "/", context)
        require(status == 200 and "text/html" in headers.get("content-type", ""), "UI nao foi servida por TLS.")
        for path in BOUNDARY_PATHS:
            status, headers, _ = request(DOMAIN, path, context)
            check_boundary(path, status, headers)
        path = "/fixture-path?value=fixture"
        for host in (DOMAIN, ALIAS):
            status, headers, _ = request(host, path)
            require(status == 308 and headers.get("location") == "https://" + DOMAIN + path,
                    "Redirect HTTP nao preservou destino canonico e caminho.")
        status, headers, _ = request(ALIAS, path, context)
        require(status == 308 and headers.get("location") == "https://" + DOMAIN + path,
                "Alias TLS nao redirecionou ao dominio canonico.")
        require(request(DOMAIN, "/", context, raw_host="unlisted.eduorienta.example")[0] == 0,
                "TLS aceitou Host fora da lista.")
        websocket(context)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ui-port", required=True, type=int)
    parser.add_argument("--api-port", required=True, type=int)
    parser.add_argument("--commit", default=os.getenv("APP_COMMIT", ""))
    parser.add_argument("--environment", choices=("homologacao", "producao"), default="homologacao")
    args = parser.parse_args(argv)
    try:
        require(sys.platform.startswith("linux") and os.geteuid() == 0, "Executar no runner Linux como root.")
        require(re.fullmatch(r"[0-9a-f]{40}", args.commit), "Informar SHA completo do fixture da API.")
        require(all(shutil.which(tool) for tool in ("nginx", "openssl", "curl")), "nginx, openssl e curl sao obrigatorios.")
        render_https(DOMAIN, args.ui_port, args.api_port)
        require_free_ports()
        with tempfile.TemporaryDirectory(prefix="eduorienta-https-") as directory:
            root = Path(directory)
            root.chmod(0o755)  # O worker Nginx precisa ler somente o desafio ACME publico.
            exercise(root, args.ui_port, args.api_port, args.commit, args.environment)
        print("OK: nginx -t, ACME fixture, TLS com CA explicita, fronteira de rotas, redirects e WebSocket 101.")
        return 0
    except (HTTPSCheckError, OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException):
        error = sys.exc_info()[1]
        print("ERRO: " + (str(error) if isinstance(error, HTTPSCheckError)
                          else "Falha no smoke HTTPS; detalhes privados omitidos."), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
