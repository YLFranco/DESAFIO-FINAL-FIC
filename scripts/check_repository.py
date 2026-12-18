"""Verificacoes locais de estilo Python e exports n8n, sem dependencias extras."""

import argparse
import io
import json
import math
from pathlib import Path
import re
import sys
import tabnanny
import tokenize
from urllib.parse import parse_qsl, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SECRET_NAMES = {
    "apikey", "accesstoken", "refreshtoken", "clientsecret", "password",
    "authorization", "privatekey", "secret", "token", "credentialdata",
}
ENV_EXPRESSION = re.compile(r"^\s*=\s*\{\{\s*\$env\.[A-Z_][A-Z0-9_]*\s*\}\}\s*$")
TOKEN_LITERAL = re.compile(
    r"\bBearer\s+(?!\{\{|\$env)[A-Za-z0-9_.+/=-]{8,}"
    r"|\bsk-[A-Za-z0-9_-]{12,}|\bgh[pousr]_[A-Za-z0-9]{16,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{16,}", re.IGNORECASE,
)


def normalized(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def is_number(value):
    try:
        return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("chave JSON repetida")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("numero JSON nao finito")


def secret_errors(value, location="workflow"):
    """Detecta padroes conhecidos, sem imprimir valores potencialmente secretos."""
    errors = []
    if isinstance(value, dict):
        pair_name = value.get("name")
        if isinstance(pair_name, str) and normalized(pair_name) in SECRET_NAMES:
            item = value.get("value")
            if item and (not isinstance(item, str) or not ENV_EXPRESSION.fullmatch(item)):
                errors.append(location + ": segredo literal em parametro/cabecalho")
        for key, item in value.items():
            if normalized(key) in SECRET_NAMES and item:
                if not isinstance(item, str) or not ENV_EXPRESSION.fullmatch(item):
                    errors.append(location + ": campo secreto literal")
            errors.extend(secret_errors(item, location + ".campo"))
    elif isinstance(value, list):
        for item in value:
            errors.extend(secret_errors(item, location + "[]"))
    elif isinstance(value, str):
        if TOKEN_LITERAL.search(value):
            errors.append(location + ": padrao conhecido de token literal")
        if value.startswith(("http://", "https://")):
            try:
                url = urlsplit(value)
                if url.username or url.password:
                    errors.append(location + ": credencial embutida em URL")
                for key, item in parse_qsl(url.query):
                    if normalized(key) in SECRET_NAMES and item and not ENV_EXPRESSION.fullmatch(item):
                        errors.append(location + ": segredo em consulta de URL")
            except ValueError:
                errors.append(location + ": URL invalida")
    return errors


def validate_workflow(document):
    errors = []
    if not isinstance(document, dict):
        return ["workflow deve ser um objeto JSON"]
    if not isinstance(document.get("name"), str) or not document["name"].strip():
        errors.append("nome do workflow ausente")
    nodes, connections = document.get("nodes"), document.get("connections")
    if not isinstance(nodes, list) or not nodes:
        return errors + ["nodes deve conter ao menos um no"]
    if not isinstance(connections, dict):
        return errors + ["connections deve ser um objeto"]
    names, ids = set(), set()
    for node in nodes:
        if not isinstance(node, dict):
            errors.append("no deve ser um objeto")
            continue
        name, identifier = node.get("name"), node.get("id")
        if not isinstance(name, str) or not name.strip() or name in names:
            errors.append("nome de no ausente ou repetido")
        else:
            names.add(name)
        if not isinstance(identifier, str) or not identifier.strip() or identifier in ids:
            errors.append("id de no ausente ou repetido")
        else:
            ids.add(identifier)
        if not isinstance(node.get("type"), str) or not node["type"].strip():
            errors.append("tipo de no ausente")
        if not is_number(node.get("typeVersion")) or node["typeVersion"] <= 0:
            errors.append("typeVersion invalida")
        position = node.get("position")
        if not isinstance(position, list) or len(position) != 2 or not all(map(is_number, position)):
            errors.append("posicao de no invalida")
        if not isinstance(node.get("parameters"), dict):
            errors.append("parameters deve ser um objeto")
        credentials = node.get("credentials", {})
        if not isinstance(credentials, dict):
            errors.append("credentials deve conter apenas referencias")
        else:
            for reference in credentials.values():
                if (not isinstance(reference, dict) or not reference
                        or not set(reference) <= {"id", "name"}
                        or not all(isinstance(item, str) and item.strip() for item in reference.values())):
                    errors.append("credentials deve conter apenas id/nome, sem valores secretos")
    for source, outputs in connections.items():
        if source not in names or not isinstance(outputs, dict):
            errors.append("origem de conexao invalida")
            continue
        for groups in outputs.values():
            if not isinstance(groups, list):
                errors.append("saidas de conexao devem ser listas")
                continue
            for group in groups:
                if not isinstance(group, list):
                    errors.append("grupo de conexoes invalido")
                    continue
                for edge in group:
                    if (not isinstance(edge, dict) or not isinstance(edge.get("node"), str)
                            or edge["node"] not in names
                            or not isinstance(edge.get("type"), str) or not edge["type"]
                            or not isinstance(edge.get("index"), int)
                            or isinstance(edge.get("index"), bool) or edge["index"] < 0):
                        errors.append("destino de conexao invalido")
    if document.get("pinData"):
        errors.append("pinData deve estar vazio; nao exportar dados de execucao")
    if document.get("staticData"):
        errors.append("staticData deve estar vazio; estado de operacao nao pertence ao Git")
    if document.get("credentials"):
        errors.append("exportar workflows, nunca exportar o arquivo de credenciais")
    errors.extend(secret_errors(document))
    return errors


def check_python(path):
    errors = []
    try:
        with tokenize.open(path) as source:
            text = source.read()
        compile(text, str(path), "exec")
        tabnanny.process_tokens(tokenize.generate_tokens(io.StringIO(text).readline))
    except (OSError, SyntaxError, UnicodeError, tokenize.TokenError, tabnanny.NannyNag) as error:
        return ["Python invalido ou indentacao ambigua: " + type(error).__name__]
    for number, line in enumerate(text.splitlines(), 1):
        if line.rstrip(" \t") != line:
            errors.append(f"linha {number}: espaco ao final")
        if "\t" in re.match(r"^[ \t]*", line).group():
            errors.append(f"linha {number}: indentacao com tabulacao")
    if text and not text.endswith("\n"):
        errors.append("arquivo sem quebra de linha final")
    return errors


def check_repository(root):
    errors, python_count, workflow_count = [], 0, 0
    for directory in ("app", "scripts", "tests", "ui"):
        for path in sorted((root / directory).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            python_count += 1
            errors.extend(f"{path.relative_to(root)}: {item}" for item in check_python(path))
    for path in sorted((root / "workflows" / "n8n").rglob("*.json")):
        workflow_count += 1
        try:
            document = json.loads(path.read_text(encoding="utf-8-sig"),
                                  object_pairs_hook=no_duplicate_keys, parse_constant=reject_constant)
            issues = validate_workflow(document)
        except (OSError, UnicodeError, ValueError, RecursionError):
            issues = ["JSON invalido, repetido ou ilegivel"]
        errors.extend(f"{path.relative_to(root)}: {item}" for item in issues)
    return errors, python_count, workflow_count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    errors, python_count, workflow_count = check_repository(args.root.resolve())
    print(f"Python: {python_count} arquivos conferidos; n8n: {workflow_count} exports conferidos.")
    if workflow_count == 0:
        print("n8n: nenhum export em workflows/n8n; integridade de workflow ainda nao exercitada.")
    for error in errors:
        print(error, file=sys.stderr)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
