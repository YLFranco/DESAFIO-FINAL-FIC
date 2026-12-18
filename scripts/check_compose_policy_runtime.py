"""Regressao com a CLI Compose real e segredo exclusivamente sintetico.

Nao consulta o daemon, nao inicia containers e nao acessa /srv ou dados reais.
Cada modelo e criado sob TemporaryDirectory e validado pelo engine real.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from deploy_stack import CADASTRO_KEY, PRIVATE_KEYS, DeployError, REQUIRED_FILES, StackDeployment


ROOT = Path(__file__).resolve().parents[1]
COMMIT = "a" * 40
SYNTHETIC = "SYNTHETIC-CLI-FIXTURE-NOT-A-REAL-SECRET"


def exercise(binary: Path | None) -> int:
    def runner(command, **options):
        if command[:2] != ["docker", "compose"]:
            raise RuntimeError("A fixture permite somente geracao de configuracao Compose.")
        if binary is not None:
            command = [str(binary), *command[2:]]
        return subprocess.run(command, **options)

    version_command = ([str(binary)] if binary is not None else ["docker", "compose"])
    result = subprocess.run([*version_command, "version", "--short"], capture_output=True,
                            stdin=subprocess.DEVNULL, text=True, timeout=30, check=True)
    version = result.stdout.strip()
    if not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+(?:[+-][A-Za-z0-9._-]+)?", version):
        raise ValueError("Versao da CLI invalida.")
    with tempfile.TemporaryDirectory(prefix="eduorienta-compose-policy-") as directory:
        base = Path(directory).resolve()
        root = base / "eduorienta-homologacao"
        secrets = root / "secrets"
        secrets.mkdir(parents=True, mode=0o700)
        config = secrets / "deploy.json"
        config.write_text(json.dumps(dict(api_port=18001, ui_port=18501, n8n_port=15678,
                                         n8n_image="n8nio/n8n:3.6.4")), encoding="utf-8")
        config.chmod(0o600)
        secret = secrets / "n8n.env"
        # Aspas, comentario e $ literal exercitam o parser dotenv da propria CLI.
        secret.write_text("# fixture sintetica\nN8N_ENCRYPTION_KEY='" + SYNTHETIC
                          + "-$LITERAL'\n", encoding="utf-8")
        secret.chmod(0o600)
        for key, name in PRIVATE_KEYS.items():
            private = secrets / name
            private.write_text(key + "=" + SYNTHETIC + "-" + key + "\n", encoding="ascii")
            private.chmod(0o600)
        other = secrets / "other.env"
        other.write_text("N8N_ENCRYPTION_KEY=SYNTHETIC-OTHER\n", encoding="utf-8")
        other.chmod(0o600)
        release = root / "releases" / COMMIT
        for name in REQUIRED_FILES:
            path = release / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if name.startswith("deploy/"):
                shutil.copyfile(ROOT / name, path)
            else:
                path.write_text("# fixture\n", encoding="utf-8")
        engine = StackDeployment(root, "homologacao", runner=runner, expected_base=base,
                                 check_permissions=False, normal_budget=180)
        record = engine.record(release, COMMIT)
        engine.validate_compose(record)
        path = release / "deploy/compose.vps.yml"
        source = path.read_text(encoding="utf-8")
        placeholder = "${N8N_ENV_FILE:?caminho absoluto do arquivo secreto n8n obrigatorio}"
        if source.count(placeholder) != 1 or source.count("      TZ: America/Cuiaba") != 1:
            raise ValueError("Modelo Compose de fixture mudou; atualizar regressao.")
        cadastro = "      " + CADASTRO_KEY + ": ${" + CADASTRO_KEY + ":-}\n"
        if source.count(cadastro) != 2:
            raise ValueError("Modelo de autocadastro da fixture mudou.")
        path.write_text(source.replace(cadastro, ""), encoding="utf-8")
        if engine.validate_compose(record):
            raise ValueError("Release anterior foi identificada como autocadastro.")
        mutations = (
            source.replace(cadastro, "", 1),
            source.replace("http://127.0.0.1:8501/_stcore/health", "http://127.0.0.1:8501/${EDUORIENTA_N8N_CHAVE_EVENTO:-}"),
            source.replace("http://127.0.0.1:8501/_stcore/health", "http://127.0.0.1:8501/${OPENAI_API_KEY:-}"),
            source.replace(placeholder, str(other)),
            source.replace("        required: true", "        required: false"),
            source.replace("      TZ: America/Cuiaba", "      TZ: Other/Zone"),
            source.replace("      TZ: America/Cuiaba", "      TZ: America/Cuiaba\n"
                           "      N8N_ENCRYPTION_KEY: " + SYNTHETIC + "-$LITERAL"),
            source.replace("        required: true", "        required: true\n      - path: " + str(other)),
            source.replace("      EDUORIENTA_DATABASE_PATH:", "      UNEXPECTED_API_ENV: injected\n"
                           "      EDUORIENTA_DATABASE_PATH:"),
        )
        for mutation in mutations:
            path.write_text(mutation, encoding="utf-8")
            try:
                engine.validate_compose(record)
            except DeployError:
                pass
            else:
                raise RuntimeError("Politica aceitou configuracao adversarial da fixture.")
        path.write_text(source, encoding="utf-8")
        engine.validate_compose(record)
    print("OK: Compose " + version + "; modelo real aceito e " + str(len(mutations))
          + " alteracoes adversariais recusadas; somente segredo sintetico, sem containers.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compose-binary", type=Path,
                        help="Binario oficial Compose ja conferido; padrao: docker compose.")
    args = parser.parse_args(argv)
    try:
        if not sys.platform.startswith("linux"):
            raise ValueError("A regressao real exige CLI Linux.")
        binary = args.compose_binary.resolve(strict=True) if args.compose_binary else None
        return exercise(binary)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        print("ERRO: regressao da politica Compose falhou; configuracoes e saidas privadas omitidas.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
