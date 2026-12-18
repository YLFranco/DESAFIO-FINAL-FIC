"""Exporta os contratos publicos; --check detecta divergencia sem alterar arquivos."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.contracts.v1 import CONTRACTS, CONTRACT_VERSION
from app.core.config import Settings
from app.main import create_app


def render(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Falhar se os contratos exportados estiverem desatualizados")
    args = parser.parse_args()
    output = ROOT / "contracts" / "v1"
    documents = {name + ".schema.json": model.model_json_schema() for name, model in CONTRACTS.items()}
    documents["catalogo.json"] = {"versao_contratos": CONTRACT_VERSION, "contratos": sorted(CONTRACTS)}
    documents["openapi.json"] = create_app(Settings()).openapi()
    differences = []
    for name, value in documents.items():
        target = output / name
        content = render(value)
        if args.check:
            if not target.is_file() or target.read_text(encoding="utf-8") != content:
                differences.append(name)
        else:
            output.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
    unexpected = set(path.name for path in output.glob("*.json")) - set(documents)
    differences.extend(sorted(unexpected))
    if differences:
        print("Contratos divergentes: " + ", ".join(differences), file=sys.stderr)
        return 1
    print(f"{len(CONTRACTS)} contratos v{CONTRACT_VERSION}: " + ("exportacao conferida" if args.check else "JSON Schema e OpenAPI exportados"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
