"""Gera um include Nginx para o contexto http, sem instalar ou ativar servicos.

O modo http prepara HTTP-01: serve somente ACME e responde 503 no restante.
O modo https exige certificado ja emitido para o dominio e seus aliases;
publica a interface e somente /health da API, mantendo n8n fora do proxy.
Saida em stdout; o operador deve revisar e validar com nginx -t antes de ativar.
Dominios e caminhos de certificados reais pertencem a configuracao privada.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import re
import sys


DEFAULT_ACME_ROOT = "/var/lib/eduorienta-acme"
DEFAULT_CERTIFICATE_ROOT = "/etc/letsencrypt/live"
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
CERTIFICATE_NAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,253}[a-z0-9])?")
DIRECTORY = re.compile(r"/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+")


def _domain(value: str) -> str:
    if not isinstance(value, str) or not value.isascii() or not 3 <= len(value) <= 253:
        raise ValueError("Dominio exige FQDN ASCII minusculo, sem espacos ou caracteres de configuracao.")
    labels = value.split(".")
    if (len(labels) < 2 or any(not LABEL.fullmatch(label) for label in labels)
            or not any("a" <= char <= "z" for char in labels[-1])):
        raise ValueError("Dominio exige FQDN ASCII minusculo com rotulos validos; IP e curingas nao sao aceitos.")
    return value


def _ports(ui_port: int, api_port: int) -> None:
    if any(type(port) is not int or not 1024 <= port <= 65535 for port in (ui_port, api_port)):
        raise ValueError("Portas da interface e da API devem ser inteiros entre 1024 e 65535.")
    if ui_port == api_port:
        raise ValueError("Portas da interface e da API precisam ser distintas.")


def _directory(value: str) -> str:
    if (not isinstance(value, str) or not DIRECTORY.fullmatch(value)
            or any(part in {".", ".."} for part in value.split("/")[1:])):
        raise ValueError("Diretorio exige caminho absoluto POSIX seguro, sem espacos, escapes ou travessia.")
    return value


def _certificate_name(value: str) -> str:
    if not isinstance(value, str) or not CERTIFICATE_NAME.fullmatch(value) or ".." in value:
        raise ValueError("Nome do certificado exige um unico segmento ASCII minusculo seguro, sem travessia.")
    return value


def _redirects(domain: str, values) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise ValueError("Aliases exigem uma colecao de dominios.")
    try:
        aliases = tuple(_domain(value) for value in values)
    except TypeError:
        raise ValueError("Aliases exigem uma colecao de dominios validos.") from None
    if len(set(aliases)) != len(aliases) or domain in aliases:
        raise ValueError("Aliases precisam ser distintos entre si e do dominio canonico.")
    return aliases


def _scope(domain: str) -> str:
    return sha256(domain.encode("ascii")).hexdigest()[:32]


def _preamble(domain: str) -> str:
    scope = _scope(domain)
    return f"""# Include gerado para o contexto http; revisar e validar com nginx -t.
map $http_upgrade $euc_{scope} {{
    default upgrade;
    '' close;
}}

# Sem URI, query, corpo, cookies, credenciais ou cabecalhos do cliente.
log_format eduorienta_min_{scope} '$time_iso8601 $status $body_bytes_sent $request_time';
"""


def _server_start(domain: str, names: tuple[str, ...], port: int, *, tls=False) -> str:
    scope = _scope(domain)
    listen = f"{port} ssl" if tls else str(port)
    # A entrada e validada antes da interpolacao; pontos sao literais no PCRE.
    hosts = "|".join(name.replace(".", r"\.") for name in names)
    return f"""server {{
    listen {listen};
    listen [::]:{listen};
    server_name {' '.join(names)};

    if ($http_host !~* "^(?:{hosts})(?::{port})?$") {{
        return 444;
    }}

    access_log /var/log/nginx/eduorienta-{scope}.access.log eduorienta_min_{scope};
    client_max_body_size 12m;
"""


def _acme(root: str) -> str:
    return f"""
    location ^~ /.well-known/acme-challenge/ {{
        root {root};
        default_type text/plain;
        try_files $uri =404;
    }}
"""


def _http_server(domain: str, aliases: tuple[str, ...], acme_root: str, *, redirect=False) -> str:
    action = f"return 308 https://{domain}$request_uri;" if redirect else "return 503;"
    return (_server_start(domain, (domain, *aliases), 80) + _acme(acme_root)
            + f"""
    location / {{
        {action}
    }}
}}
""")


def _tls(certificate_root: str, certificate_name: str) -> str:
    directory = f"{certificate_root}/{certificate_name}"
    return f"""
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_certificate {directory}/fullchain.pem;
    ssl_certificate_key {directory}/privkey.pem;
"""


def _proxy(domain: str, *, websocket=False) -> str:
    connection = (f"$euc_{_scope(domain)}" if websocket else '""')
    upgrade = "$http_upgrade" if websocket else '""'
    return f"""        proxy_http_version 1.1;
        proxy_set_header Host {domain};
        proxy_set_header X-Forwarded-Host {domain};
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Port 443;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header Forwarded "";
        proxy_set_header Upgrade {upgrade};
        proxy_set_header Connection {connection};
        proxy_buffering off;
        proxy_request_buffering off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
"""


def render_http(domain: str, ui_port: int, api_port: int, acme_root=DEFAULT_ACME_ROOT, *, redirect_domains=()) -> str:
    """Prepara HTTP-01 para o dominio/aliases; nenhuma aplicacao e publicada."""
    domain = _domain(domain)
    _ports(ui_port, api_port)
    aliases, root = _redirects(domain, redirect_domains), _directory(acme_root)
    return _preamble(domain) + "\n" + _http_server(domain, aliases, root)


def render_https(domain: str, ui_port: int, api_port: int, certificate_name=None, redirect_domains=(), *,
                 certificate_root=DEFAULT_CERTIFICATE_ROOT) -> str:
    """Publica UI e health exato; aliases TLS redirecionam ao dominio canonico.

    certificate_root opcional existe para certificados fixture em diretorios
    temporarios de CI; a CLI usa exclusivamente o diretorio padrao do Certbot.
    """
    domain = _domain(domain)
    _ports(ui_port, api_port)
    aliases = _redirects(domain, redirect_domains)
    name = _certificate_name(domain if certificate_name is None else certificate_name)
    tls = _tls(_directory(certificate_root), name)
    main = _server_start(domain, (domain,), 443, tls=True) + tls
    main += f"""
    location = /health {{
        proxy_pass http://127.0.0.1:{api_port}/health;
{_proxy(domain)}    }}

    location / {{
        proxy_pass http://127.0.0.1:{ui_port};
{_proxy(domain, websocket=True)}    }}
}}
"""
    rendered = (_preamble(domain) + "\n" + _http_server(domain, aliases, DEFAULT_ACME_ROOT, redirect=True)
                + "\n" + main)
    if aliases:
        rendered += ("\n" + _server_start(domain, aliases, 443, tls=True) + tls
                     + f"""
    location / {{
        return 308 https://{domain}$request_uri;
    }}
}}
""")
    return rendered


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", required=True, help="FQDN canonico ASCII minusculo.")
    parser.add_argument("--ui-port", type=int, required=True, help="Porta de loopback da interface.")
    parser.add_argument("--api-port", type=int, required=True, help="Porta de loopback da API.")
    parser.add_argument("--mode", choices=("http", "https"), required=True)
    parser.add_argument("--certificate-name", help="Nome seguro do certificado existente; somente modo https.")
    parser.add_argument("--redirect-domain", action="append", default=[],
                        help="Alias para ACME e redirecionamento ao canonico; repetir para cada dominio.")
    args = parser.parse_args(argv)
    try:
        if args.mode == "http":
            if args.certificate_name is not None:
                raise ValueError("--certificate-name exige --mode https.")
            configuration = render_http(args.domain, args.ui_port, args.api_port,
                                        redirect_domains=args.redirect_domain)
        else:
            configuration = render_https(args.domain, args.ui_port, args.api_port,
                                         args.certificate_name, args.redirect_domain)
    except ValueError as error:
        parser.error(str(error))
    sys.stdout.write(configuration)
    return 0


if __name__ == "__main__":
    sys.exit(main())
