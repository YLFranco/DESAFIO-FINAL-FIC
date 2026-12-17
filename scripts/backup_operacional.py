"""Backup parcial banco/anexos; nunca altera o ambiente ativo ao restaurar."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.operations.backup import BackupError, create_backup, restore_backup, verify_backup


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("criar", help="Snapshot consistente do banco e seus anexos imutaveis")
    create.add_argument("--database", type=Path, required=True)
    create.add_argument("--private-root", type=Path, required=True)
    create.add_argument("--destinos-root", type=Path, required=True)
    create.add_argument("--destino", type=Path, required=True)
    create.add_argument("--commit", default="local")
    verify = commands.add_parser("verificar", help="Validacao sem gravar")
    verify.add_argument("--backup", type=Path, required=True)
    restore = commands.add_parser("restaurar", help="Nova arvore isolada; sessoes sempre invalidadas")
    restore.add_argument("--backup", type=Path, required=True)
    restore.add_argument("--destinos-root", type=Path, required=True)
    restore.add_argument("--destino", type=Path, required=True)
    restore.add_argument("--preparar-api", action="store_true",
                         help="Linux/root: permite ao UID 10001 ler banco e anexos da nova copia")
    args = parser.parse_args(argv)
    try:
        if args.command == "criar":
            result = create_backup(args.database, args.private_root, args.destino,
                                   allowed_root=args.destinos_root, commit=args.commit)
        elif args.command == "verificar":
            result = verify_backup(args.backup)
        else:
            result = restore_backup(args.backup, args.destino, allowed_root=args.destinos_root,
                                    prepare_api=args.preparar_api)
        # Nao imprime nomes de pessoas, protocolos, caminhos internos ou conteudo dos dados.
        print(json.dumps(dict(
            resultado="verificado" if args.command == "verificar" else "concluido",
            escopo=result["escopo"], versao_esquema=result["versao_esquema"],
            quantidade_anexos=len(result["anexos"]), permissoes=result["permissoes"],
            sessoes_invalidadas=result.get("sessoes_invalidadas"),
            componentes_pendentes=result["componentes_pendentes"],
        ), ensure_ascii=False, indent=2))
        return 0
    except BackupError as error:
        print("Operacao nao concluida: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
