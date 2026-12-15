"""Provisionamento local explicito; senha lida no terminal, nunca em argumento/Git."""

import argparse
from getpass import getpass
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import read_settings
from app.contracts.v1.enums import Perfil, Vinculo
from app.operational.auth import provisionar
from app.persistence import Database, DatabaseError
from app.persistence.repository import RepositorioOperacional, PersistenciaError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path)
    comandos = parser.add_subparsers(dest="comando", required=True)
    criar = comandos.add_parser("criar")
    criar.add_argument("--id", required=True)
    criar.add_argument("--nome", required=True)
    criar.add_argument("--perfil", choices=[p.value for p in Perfil], action="append", required=True)
    vinculo = comandos.add_parser("vinculo")
    vinculo.add_argument("--titular", required=True)
    vinculo.add_argument("--solicitante", required=True)
    vinculo.add_argument("--tipo", choices=[p.value for p in Vinculo], required=True)
    vinculo.add_argument("--verificado", action="store_true", required=True)
    args = parser.parse_args(argv)
    db = Database(args.database or read_settings().database_path)
    try:
        if args.comando == "criar":
            senha = getpass("Senha (12 a 1024 caracteres): ")
            if senha != getpass("Repita a senha: "):
                raise ValueError("As senhas nao coincidem.")
            provisionar(db, args.id, args.nome, args.perfil, senha)
        else:
            RepositorioOperacional(db).registrar_vinculo(args.titular, args.solicitante, args.tipo,
                                                        verificado=args.verificado)
        print("Provisionamento concluido.")
        return 0
    except (ValueError, DatabaseError, PersistenciaError, OSError):
        print("Provisionamento recusado. Confira os argumentos, a migracao e os cadastros.", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
