"""Ensaio Linux com dois containers isolados e dados exclusivamente ficticios."""

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.operations.backup import BackupError, DATABASE_FILE, create_backup, restore_backup, verify_backup


SEED = """
from tests.test_backup import BackupTests
from pathlib import Path
import json, os, shutil, sqlite3
assert os.getuid() == 10001 and os.getgid() == 10001
case = BackupTests()
case.setUp()
try:
    with sqlite3.connect(case.database) as con:
        con.execute("INSERT INTO sessoes_autenticadas (token_sha256, usuario_id, criada_em, expira_em) "
                    "VALUES (?, ?, ?, ?)", ("b"*64, "A", "2026-12-14T12:00:00+00:00", "2026-12-14T13:00:00+00:00"))
    con.close()
    protocol = case.request.protocolo
    expected = dict(protocol=protocol, attachment=case.attachment.id, draft=case.draft.id,
                    events=case.repo.listar_eventos(protocol))
    assert expected["events"]
    case.db.close()
    shutil.copytree(case.live, "/qa/ativo")
    Path("/qa/expected.json").write_text(json.dumps(expected), encoding="utf-8")
finally:
    case.doCleanups()
"""

CHECK = """
from app.persistence.database import Database
from app.persistence.repository import RepositorioOperacional
from pathlib import Path
from hashlib import sha256
import json, os, sys
assert os.getuid() == 10001 and os.getgid() == 10001
expected = json.load(sys.stdin)
db = Database(Path("/app/data/operacional.sqlite3"))
try:
    repo = RepositorioOperacional(db)
    protocol = expected["protocol"]
    assert repo.obter_solicitacao(protocol).protocolo == protocol
    assert repo.listar_eventos(protocol) == expected["events"]
    assert repo.obter_minuta(expected["draft"], 1).revisao.decisao == "aprovada"
    attachment = repo.obter_anexo(expected["attachment"])
    assert attachment.protocolo == protocol
    data = (Path("/app/private/anexos") / (attachment.id + ".bin")).read_bytes()
    assert len(data) == attachment.tamanho_bytes and sha256(data).hexdigest() == attachment.sha256
    with db.session() as session:
        assert session.connection().exec_driver_sql("SELECT count(*) FROM sessoes_autenticadas").scalar() == 0
finally:
    db.close()
"""


def run(image, code, mounts, payload=b""):
    command = ["docker", "run", "--rm", "-i", "--pull", "never", "--network", "none",
               "--user", "10001:10001", "--read-only", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges:true", "--tmpfs", "/tmp:rw,size=128m",
               "--memory", "640m", "--cpus", "1", "--pids-limit", "128"]
    for source, target, readonly in mounts:
        command.extend(["--mount", f"type=bind,src={source},dst={target}" + (",readonly" if readonly else "")])
    result = subprocess.run([*command, image, "python", "-B", "-c", code], input=payload,
                            capture_output=True, timeout=120)
    if result.returncode:
        stage = "geracao" if code == SEED else "abertura da restauracao"
        raise BackupError("Falha na " + stage + " pelo container. Saida privada omitida.")


def exercise(image):
    if not sys.platform.startswith("linux") or os.geteuid() != 0 or not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise BackupError("Exige Linux, root e ID completo de uma imagem local da API.")
    with tempfile.TemporaryDirectory(prefix="eduorienta-api10-", dir="/tmp") as folder:
        base = Path(folder)
        source, storage, recovery = (base / name for name in ("fonte", "pacotes", "copias"))
        for path in (source, storage, recovery):
            path.mkdir(mode=0o700)
        os.chown(source, 10001, 10001)
        run(image, SEED, [(ROOT / "tests", "/app/tests", True),
                          (ROOT / "app/operations", "/app/app/operations", True), (source, "/qa", False)])
        active = source / "ativo"
        package, copy = storage / "qa", recovery / "qa"
        created = create_backup(active / DATABASE_FILE, active / "private", package, allowed_root=storage)
        result = restore_backup(package, copy, allowed_root=recovery, prepare_api=True)
        if result["sessoes_invalidadas"] != 1 or not created["anexos"] or verify_backup(package) != created:
            raise BackupError("Pacote, sessao ou anexo da fixture divergiu.")
        expected = source / "expected.json"
        if expected.is_symlink() or not expected.is_file() or expected.stat().st_size > 1024 * 1024:
            raise BackupError("Referencia ficticia invalida.")
        run(image, CHECK, [(copy / DATABASE_FILE, "/app/data/operacional.sqlite3", True),
                           (copy / "private", "/app/private", True)], expected.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="ID SHA256 de uma imagem confiavel da API")
    args = parser.parse_args()
    try:
        exercise(args.image)
    except (BackupError, OSError, subprocess.SubprocessError) as exc:
        print(str(exc) if isinstance(exc, BackupError) else "Falha operacional. Saida privada omitida.", file=sys.stderr)
        return 1
    print("OK: UID 10001 abriu copia isolada, protocolo, anexo, historico e aprovacao. Sessao invalidada.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
