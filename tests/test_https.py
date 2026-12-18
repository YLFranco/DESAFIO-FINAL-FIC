"""Fronteira publica do Nginx e rejeicao de entradas que alterariam a configuracao."""

from dataclasses import dataclass
from pathlib import PurePosixPath
import shlex
import socket
import subprocess
import sys
import unittest

from scripts import render_https as https
from scripts import check_https_runtime as smoke


DOMAIN = "homolog.eduorienta.example"
ALIAS = "www.eduorienta.example"
UI_PORT, API_PORT = 18501, 18001


@dataclass
class Directive:
    name: str
    args: list[str]
    children: list


def directives(config):
    """Le diretivas/blocos para conferir destinos e escopos, sem comparar template."""
    lexer = shlex.shlex(config, posix=True, punctuation_chars="{};")
    lexer.whitespace_split = True
    tokens = []
    for token in lexer:
        tokens.extend(token if token and set(token) <= set("{};") else [token])

    def block(index, nested=False):
        result = []
        while index < len(tokens):
            if tokens[index] == "}":
                if not nested:
                    raise AssertionError("Fechamento de bloco sem abertura")
                return result, index + 1
            words = []
            while index < len(tokens) and tokens[index] not in {"{", "}", ";"}:
                words.append(tokens[index])
                index += 1
            if not words or index >= len(tokens):
                raise AssertionError("Diretiva incompleta")
            terminator = tokens[index]
            index += 1
            children = []
            if terminator == "{":
                children, index = block(index, True)
            elif terminator != ";":
                raise AssertionError("Diretiva sem terminador")
            result.append(Directive(words[0], words[1:], children))
        if nested:
            raise AssertionError("Bloco sem fechamento")
        return result, index

    return block(0)[0]


def walk(nodes, location=None):
    for node in nodes:
        current = node.args if node.name == "location" else location
        yield node, current
        yield from walk(node.children, current)


class HTTPSRendererTests(unittest.TestCase):
    def render(self, **kwargs):
        return https.render_https(DOMAIN, UI_PORT, API_PORT, **kwargs)

    def test_bootstrap_so_serve_acme_e_recusa_atendimento_antes_do_tls(self):
        nodes = directives(https.render_http(DOMAIN, UI_PORT, API_PORT,
                                             redirect_domains=(ALIAS,)))
        flat = list(walk(nodes))
        self.assertFalse([node for node, _ in flat if node.name == "proxy_pass"])
        self.assertTrue(any(node.name == "return" and node.args[0] == "503" for node, _ in flat))
        acme = [node for node, _ in flat if node.name == "location"
                and "/.well-known/acme-challenge/" in node.args]
        self.assertTrue(acme)
        self.assertTrue(any(node.name in {"root", "alias"} for node, _ in walk(acme)))

    def test_api_publica_somente_health_exato_e_ui_recebe_demais_requisicoes(self):
        nodes = directives(self.render())
        proxies = [(node.args[0], location) for node, location in walk(nodes) if node.name == "proxy_pass"]
        self.assertTrue(proxies)
        api = [(target, location) for target, location in proxies if f":{API_PORT}" in target]
        self.assertTrue(api)
        for target, location in api:
            self.assertEqual(location, ["=", "/health"])
            self.assertEqual(target, f"http://127.0.0.1:{API_PORT}/health")
        for target, _ in proxies:
            self.assertIn(target, {f"http://127.0.0.1:{UI_PORT}", f"http://127.0.0.1:{UI_PORT}/",
                                   f"http://127.0.0.1:{API_PORT}/health"})
        self.assertTrue(any(location == ["/"] and f":{UI_PORT}" in target for target, location in proxies))

    def test_upgrade_websocket_e_encaminhado_ao_streamlit(self):
        roots = [node for node, _ in walk(directives(self.render()))
                 if node.name == "location" and node.args == ["/"]
                 and any(child.name == "proxy_pass" and f":{UI_PORT}" in child.args[0]
                         for child, _ in walk(node.children))]
        self.assertTrue(roots)
        for root in roots:
            flat = list(walk(root.children))
            self.assertTrue(any(n.name == "proxy_http_version" and n.args == ["1.1"] for n, _ in flat))
            headers = {n.args[0].lower(): n.args[1:] for n, _ in flat if n.name == "proxy_set_header"}
            self.assertEqual(headers.get("upgrade"), ["$http_upgrade"])
            self.assertIn("connection", headers)
            self.assertTrue(any(n.name == "proxy_buffering" and n.args == ["off"] for n, _ in flat))

    def test_redirect_preserva_caminho_com_destino_canonico_independente_do_host(self):
        nodes = directives(self.render(redirect_domains=(ALIAS,)))
        redirects = [n.args[1] for n, _ in walk(nodes) if n.name == "return" and n.args[0] in {"301", "308"}]
        self.assertTrue(redirects)
        self.assertTrue(all(target == f"https://{DOMAIN}$request_uri" for target in redirects))
        guards = [n for n, _ in walk(nodes) if n.name == "if"]
        self.assertTrue(guards)
        self.assertTrue(any(n.name == "return" and n.args == ["444"] for guard in guards
                            for n, _ in walk(guard.children)))

    def test_certificados_ficam_no_segmento_e_raiz_solicitados(self):
        root = "/tmp/eduorienta-cert-fixture"
        name = "cert-demo-0001"
        nodes = directives(self.render(certificate_name=name, certificate_root=root))
        paths = [n.args[0] for n, _ in walk(nodes) if n.name in {"ssl_certificate", "ssl_certificate_key"}]
        self.assertTrue(paths)
        self.assertEqual({PurePosixPath(p).parent for p in paths}, {PurePosixPath(root) / name})
        self.assertEqual({PurePosixPath(p).name for p in paths}, {"fullchain.pem", "privkey.pem"})
        defaults = [n.args[0] for n, _ in walk(directives(self.render()))
                    if n.name in {"ssl_certificate", "ssl_certificate_key"}]
        self.assertTrue(all(PurePosixPath(p).parent == PurePosixPath("/etc/letsencrypt/live") / DOMAIN
                            for p in defaults))

    def test_includes_de_ambientes_diferentes_nao_duplicam_globais_nginx(self):
        def names(config):
            return {(node.name, node.args[1] if node.name == "map" else node.args[0])
                    for node in directives(config) if node.name in {"map", "log_format"}}

        homolog = names(self.render())
        production = names(https.render_https("eduorienta.example", 8501, 8000))
        self.assertTrue(homolog)
        self.assertTrue(production)
        self.assertFalse(homolog & production)

    def test_access_log_nao_inclui_conteudo_cabecalhos_ou_identidade_do_cliente(self):
        import re

        safe = {"$time_iso8601", "$status", "$body_bytes_sent", "$request_time"}
        formats = [node for node, _ in walk(directives(self.render())) if node.name == "log_format"]
        self.assertTrue(formats)
        for node in formats:
            variables = set(re.findall(r"\$[a-zA-Z0-9_]+", " ".join(node.args[1:])))
            self.assertTrue(variables)
            self.assertTrue(variables <= safe, variables - safe)

    def test_dominios_nao_injetam_diretivas_nem_regex_de_host(self):
        invalid = ("", "evil.example;return 200;", "evil.example\nserver {}", "evil.example\rtest",
                   "evil.example/path", "https://evil.example", "evil.example:443", "*.evil.example",
                   "evil..example", "-evil.example", "evil-.example", "$host.example", "evil_.example",
                   'evil.example"', "evil.example\\test", "evil.example.", "evil example", "évil.example")
        for name in invalid:
            for renderer in (https.render_http, https.render_https):
                with self.subTest(name=name, renderer=renderer.__name__), self.assertRaises(ValueError):
                    renderer(name, UI_PORT, API_PORT)

    def test_portas_recusam_injecao_fora_do_intervalo_e_mesmo_destino(self):
        for value in (0, -1, 65536, True, 18501.0, "18501;return 200", "18501\nserver {}"):
            for changes in ((value, API_PORT), (UI_PORT, value)):
                with self.subTest(ports=changes), self.assertRaises(ValueError):
                    https.render_https(DOMAIN, *changes)
        with self.assertRaises(ValueError):
            https.render_https(DOMAIN, UI_PORT, UI_PORT)

    def test_paths_e_nome_do_certificado_recusam_travessia_e_injecao(self):
        names = ("../other", "x/other", "/etc/private", "x..other", "x;return 200", "x\nserver {}", '$host')
        for name in names:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.render(certificate_name=name)
        paths = ("relative/path", "/tmp/../etc", "/tmp/./cert", "/tmp/a b", "/tmp/a;return 200",
                 "/tmp/a\nserver {}", '/tmp/a"', "/tmp/$host", "C:\\cert")
        for path in paths:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.render(certificate_root=path)
            with self.subTest(acme_root=path), self.assertRaises(ValueError):
                https.render_http(DOMAIN, UI_PORT, API_PORT, acme_root=path)

    def test_aliases_nao_reintroduzem_injecao_ou_ambiguidade(self):
        for aliases in ((DOMAIN,), (ALIAS, ALIAS), (ALIAS, "evil.example;return 200"),
                        (ALIAS, "evil.example\nserver {}"), ("*.eduorienta.example",)):
            for renderer in (https.render_http, https.render_https):
                with self.subTest(aliases=aliases, renderer=renderer.__name__), self.assertRaises(ValueError):
                    renderer(DOMAIN, UI_PORT, API_PORT, redirect_domains=aliases)

    def test_cli_invalida_nao_emite_configuracao_parcial(self):
        result = subprocess.run([sys.executable, "-B", "-m", "scripts.render_https", "--mode", "https",
                                 "--domain", "evil.example;return 200", "--ui-port", str(UI_PORT),
                                 "--api-port", str(API_PORT)], capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")


class HTTPSBoundarySmokeTests(unittest.TestCase):
    def test_normalizacao_da_barra_so_pode_levar_ao_health_publico(self):
        for status in (301, 308):
            smoke.check_boundary("/health/", status, {"location": "/health"})
            for destination in ("/api/v1/contratos", "//other.example/health", "/health?private=1",
                                "https://other.example/health"):
                with self.subTest(status=status, destination=destination), self.assertRaises(smoke.HTTPSCheckError):
                    smoke.check_boundary("/health/", status, {"location": destination})
        with self.assertRaises(smoke.HTTPSCheckError):
            smoke.check_boundary("/health/", 302, {"location": "/health"})

    def test_fronteira_privada_nao_aceita_json_ou_redirect(self):
        for path in smoke.BOUNDARY_PATHS:
            smoke.check_boundary(path, 200, {"content-type": "text/html; charset=utf-8"})
            smoke.check_boundary(path, 404, {"content-type": "text/plain"})
            for mime in ("application/json", "application/json; charset=utf-8", "application/problem+json"):
                with self.subTest(path=path, mime=mime), self.assertRaises(smoke.HTTPSCheckError):
                    smoke.check_boundary(path, 200, {"content-type": mime})
            if path != "/health/":
                with self.subTest(path=path), self.assertRaises(smoke.HTTPSCheckError):
                    smoke.check_boundary(path, 301, {"location": "/health"})

    def test_redirect_do_health_nao_pode_transportar_json(self):
        with self.assertRaises(smoke.HTTPSCheckError) as raised:
            smoke.check_boundary("/health/", 301, {"location": "/health", "content-type": "application/json"})
        self.assertIn("/health/", str(raised.exception))
        self.assertIn("status=301", str(raised.exception))
        self.assertIn("content-type=application/json", str(raised.exception))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Preflight e exclusivo do runner Linux")
    def test_reuseaddr_nao_aceita_listener_ativo(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            with self.assertRaises(OSError):
                smoke.require_free_ports((listener.getsockname()[1],))


if __name__ == "__main__":
    unittest.main()
