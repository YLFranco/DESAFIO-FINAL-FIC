"""Administracao explicita do banco operacional; nunca apaga ou recria dados."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import read_settings
from app.persistence.database import Database, DatabaseError, LATEST_SCHEMA_VERSION


def backup_before_upgrade(path, version):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    backup = path.with_name(f"{path.name}.pre-v{version}-{stamp}-{uuid4().hex[:8]}.sqlite3")
    # Nao sobrescrever uma copia preexistente, mesmo em uma colisao de nome.
    with backup.open("xb"):
        pass
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(backup)) as destination:
            source.backup(destination)
            if destination.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise DatabaseError("Copia anterior nao passou na verificacao de integridade")
    return backup


def execute(command, path):
    database = Database(path)
    try:
        before = database.schema_version()
        backup = None
        if command == "migrate":
            if 0 < before < LATEST_SCHEMA_VERSION:
                backup = backup_before_upgrade(database.path, before)
            version = database.migrate()
        else:
            version = before
        return dict(arquivo=str(database.path), versao=version, versao_aplicacao=LATEST_SCHEMA_VERSION,
                    atual=version == LATEST_SCHEMA_VERSION, backup=str(backup) if backup else None)
    finally:
        database.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["status", "migrate"])
    parser.add_argument("--database", type=Path)
    args = parser.parse_args(argv)
    try:
        path = args.database if args.database is not None else read_settings().database_path
        print(json.dumps(execute(args.command, path), ensure_ascii=False, indent=2))
        return 0
    except (DatabaseError, SQLAlchemyError, sqlite3.Error, OSError) as error:
        # Erros tecnicos nao imprimem SQL, parametros ou dados operacionais.
        message = str(error) if isinstance(error, DatabaseError) else type(error).__name__
        print("Operacao de banco nao concluida: " + message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
