"""Ensaio da API08 com API e n8n descartáveis. Não recebe credenciais nem acessa a stack."""

import argparse
import json
import os
from pathlib import Path
import re
from secrets import token_urlsafe
import subprocess
import sys
import time
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
N8N = "n8nio/n8n:3.6.4"
EXPORTS = ("ia07_atendimento", "ia09_minuta_gerencial", "ui04_orientacao")
RESTRICOES = ("--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges:true",
              "--cpus=1", "--pids-limit=210", "--pull=never")


def docker(*args, dados=None, env=None, timeout=65):
    # Saídas da CLI de importação podem incluir dados sensíveis.
    r = subprocess.run(["docker", *args], input=dados or b"", capture_output=True,
                       env={**os.environ, **(env or {})}, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"Docker {args[0]} falhou. Saída privada omitida.")
    return r.stdout.decode().strip()


def preparar_exports():
    credenciais = [
        {"id": "qa-api-workflow", "name": "EduOrienta · Serviço de atendimento", "type": "httpHeaderAuth",
         "data": {"name": "X-EduOrienta-Workflow-Key", "value": token_urlsafe(32)}},
        {"id": "qa-webhook-workflow", "name": "EduOrienta · Entrada de eventos", "type": "httpHeaderAuth",
         "data": {"name": "X-EduOrienta-Evento", "value": token_urlsafe(32)}},
    ]
    ids = {c["name"]: c["id"] for c in credenciais}
    fluxos = []
    for nome in EXPORTS:
        fluxo = json.loads((ROOT / "workflows" / "n8n" / (nome + ".json")).read_text(encoding="utf-8"))
        fluxo["id"] = "qa-" + nome
        for no in fluxo["nodes"]:
            for credencial in no.get("credentials", {}).values():
                credencial["id"] = ids[credencial["name"]]
            params = no["parameters"]
            if "url" in params:
                if not params["url"].startswith("http://api:8000/api/v1/interno/workflows/"):
                    raise ValueError("Destino imprevisto no export de teste.")
                params["url"] = params["url"].replace("http://api:8000", "http://127.0.0.1:8000")
        fluxos.append(fluxo)
    return credenciais, fluxos


def iniciar(cid):
    docker("exec", "-d", cid, "node", "-e", """
        const child = require("child_process").spawn("n8n", ["start"], {stdio: "ignore"});
        require("fs").writeFileSync("/tmp/pid", String(child.pid));
    """)
    for _ in range(45):
        time.sleep(1)
        estado = docker("exec", cid, "node", "-e", """
            fetch("http://127.0.0.1:5678/healthz/readiness", {signal: AbortSignal.timeout(1500)})
                .then(r => console.log(r.status)).catch(() => console.log("aguarde"));
        """, timeout=5)
        if estado == "200":
            time.sleep(1)
            return
    raise RuntimeError("O n8n descartável não ficou pronto.")


def importar(cid, tipo, dados):
    docker("exec", "-i", cid, "node", "-e",
           "process.stdin.pipe(require('fs').createWriteStream('/tmp/qa.json',{mode:0o600}))",
           dados=json.dumps(dados).encode())
    try:
        docker("exec", cid, "n8n", "import:" + tipo, "--input=/tmp/qa.json")
    finally:
        docker("exec", cid, "node", "-e", "require('fs').unlinkSync('/tmp/qa.json')")


def ensaiar(imagem):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", imagem):
        raise ValueError("Informe o ID local da imagem da API gerada a partir desta composição.")
    if not (ROOT / "tests/test_compat_workflows.py").is_file():
        raise ValueError("A jornada integrada da UI02 e os workflows da IA07–09 precisam estar presentes.")
    credenciais, fluxos = preparar_exports()
    prefixo = "eduorienta-qa-" + uuid4().hex
    cid = docker(
        "run", "--detach", "--name", prefixo + "-n8n", "--network=none", "--user=1000:1000",
        *RESTRICOES, "--memory=1130m", "--tmpfs=/tmp:rw,size=160m",
        "--tmpfs=/home/node/.cache:rw,uid=1000,gid=1000,size=170m",
        "--tmpfs=/home/node/.n8n:rw,uid=1000,gid=1000,size=190m",
        "-e", "N8N_ENCRYPTION_KEY", "-e", "N8N_DIAGNOSTICS_ENABLED=false", "-e", "N8N_LOG_LEVEL=warn",
        "-e", "N8N_VERSION_NOTIFICATIONS_ENABLED=false", "-e", "N8N_LISTEN_ADDRESS=127.0.0.1",
        "-e", "N8N_COMMUNITY_PACKAGES_ENABLED=false", "--entrypoint=node", N8N, "-e", "setTimeout(()=>{},600000)",
        env={"N8N_ENCRYPTION_KEY": token_urlsafe(32)},
    )
    if not re.fullmatch("[0-9a-f]{64}", cid):
        raise RuntimeError("ID de contêiner inválido.")
    try:
        # Na versão 3.6.4 o primeiro start prepara a chave ativa antes de import:credentials.
        iniciar(cid)
        docker("exec", cid, "node", "-e", """
            const pid = Number(require("fs").readFileSync("/tmp/pid"));
            process.kill(pid, "SIGTERM");
            const fim = Date.now() + 20000;
            const timer = setInterval(() => {
                if (!require("fs").existsSync("/proc/" + pid)) clearInterval(timer);
                else if (Date.now() > fim) process.exit(1);
            }, 250);
        """)
        importar(cid, "credentials", credenciais)
        importar(cid, "workflow", fluxos)
        for fluxo in fluxos:
            docker("exec", cid, "n8n", "publish:workflow", "--id=" + fluxo["id"])
        iniciar(cid)
        env = {"EDUORIENTA_TESTE_SERVICO": credenciais[0]["data"]["value"],
               "EDUORIENTA_TESTE_ENTRADA": credenciais[1]["data"]["value"]}
        opcoes = []
        for pasta in ("tests", "ui", "workflows", "scripts"):
            caminho = ROOT / pasta
            if caminho.is_symlink() or not caminho.is_dir() or caminho.resolve().parent != ROOT:
                raise ValueError("Pasta de teste inválida.")
            opcoes.extend(("-v", f"{caminho}:/app/{pasta}:ro"))
        print("Executando chat, atendimento e revisão gerencial com", N8N, flush=True)
        try:
            docker("run", "--rm", "--name", prefixo + "-api", "--network=container:" + cid, "--user=10001:10001",
                   *RESTRICOES, "--memory=1050m", "--tmpfs=/tmp:rw,size=220m", "-e", "HOME=/tmp",
                   "-e", "OPENBLAS_NUM_THREADS=1", "-e", "OMP_THREAD_LIMIT=1", "-e", "RAYON_NUM_THREADS=1",
                   "-e", "EDUORIENTA_TESTE_N8N=isolado", "-e", "EDUORIENTA_TESTE_SERVICO",
                   "-e", "EDUORIENTA_TESTE_ENTRADA", *opcoes, imagem,
                   "python", "-B", "-m", "unittest", "-v", "tests.aceite_api08", env=env, timeout=110)
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "rm", "-f", prefixo + "-api"], capture_output=True, timeout=30)
            raise
    finally:
        docker("rm", "-f", cid)
    print("OK. Os três ensaios passaram com dados fictícios e os contêineres foram removidos.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--imagem-api", required=True)
    try:
        ensaiar(parser.parse_args().imagem_api)
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as erro:
        print("Falha no ensaio API08.", str(erro) if isinstance(erro, (RuntimeError, ValueError)) else type(erro).__name__,
              file=sys.stderr)
        sys.exit(1)
