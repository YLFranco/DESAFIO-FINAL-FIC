"""Executa as regressões da IA10 presentes na árvore e emite evidência sanitizada."""

from argparse import ArgumentParser
from contextlib import redirect_stderr, redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
from subprocess import run
import sys
from time import monotonic
import unittest


RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

CASOS = (
    ("Índice e autorização", "tests.test_ia04_indice", "Reindexação, retirada de fonte e reinício"),
    ("Orientação com fontes", "tests.test_ia05_rag", "QA-C13 a C15, ambiguidade e texto com instrução"),
    ("Ferramentas do agente", "tests.test_ia06_ferramentas", "Sessão, vínculo e ausência de aprovação/liberação"),
    ("Atendimento", "tests.test_ia07_atendimento", "Reenvio, falha após gravação e complemento"),
    ("Tentativas e prazo", "tests.test_ia08_limites", "QA-C20 parcial, limites e auditoria"),
    ("Minuta gerencial", "tests.test_ia09_minuta", "QA-C19 parcial, recorte e revisão separada"),
    ("Atendimento HTTP", "tests.test_ia07_workflow_http", "Autenticação, referência persistida e retomada sem duplicação"),
    ("Retomada humana", "tests.test_ia08_retomada", "Conferência da decisão persistida e saída da fila em divergência"),
    ("Minuta HTTP", "tests.test_ia09_workflow", "Versão e autenticação antes de registrar e gerar a minuta"),
    ("Dashboard e despachante HTTP", "tests.test_compat_workflows",
     "Prévia congelada, andamento, complemento, orientação geral e recuperação de interrupção"),
    ("Integração do índice com o atendimento", "tests.ia10_integracao", "Fora de escopo e isolamento QA-C16"),
)


def avaliar(modulo, esperado):
    if find_spec(modulo) is None:
        return {"esperado": esperado, "situacao": "pendente", "motivo": "suíte ausente nesta versão"}
    inicio = monotonic()
    buffer = StringIO()
    with redirect_stdout(buffer), redirect_stderr(buffer):
        suite = unittest.defaultTestLoader.loadTestsFromName(modulo)
        testes = unittest.TextTestRunner(stream=buffer, verbosity=0).run(suite)
    falhas, erros, ignorados = len(testes.failures), len(testes.errors), len(testes.skipped)
    if falhas or erros or not testes.testsRun:
        situacao = "falhou"
    else:
        situacao = "parcial" if ignorados else "aprovada"
    return {"esperado": esperado, "situacao": situacao, "executados": testes.testsRun,
            "aprovados": testes.testsRun - falhas - erros - ignorados,
            "falhas": falhas, "erros": erros, "ignorados": ignorados,
            "duracao_ms": int((monotonic() - inicio) * 1000)}


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--exigir-integracao", action="store_true", help="Exige aprovação de todos os grupos automatizados.")
    argumentos = parser.parse_args(argv)

    sha = run(["git", "rev-parse", "HEAD"], cwd=RAIZ, capture_output=True, text=True, check=True).stdout.strip()
    estado = run(["git", "status", "--porcelain"], cwd=RAIZ, capture_output=True, text=True, check=True).stdout
    integrado = all(find_spec(modulo) is not None for _, modulo, _ in CASOS[:5])
    grupos = {}
    for nome, modulo, esperado in CASOS:
        if modulo == "tests.ia10_integracao" and not integrado:
            grupos[nome] = {"esperado": esperado, "situacao": "pendente", "motivo": "dependências de integração ausentes"}
        else:
            grupos[nome] = avaliar(modulo, esperado)
    falhou = any(grupo["situacao"] == "falhou" or
                 (argumentos.exigir_integracao and grupo["situacao"] != "aprovada")
                 for grupo in grupos.values())
    grupos["Execução n8n e produção"] = {"situacao": "pendente", "motivo": "fora da execução offline deste avaliador"}
    fontes = (["QA-FONTE-01", "QA-FONTE-02", "QA-FONTE-03", "QA-FONTE-04"]
              if grupos["Orientação com fontes"].get("executados") else [])
    print(json.dumps({"commit": sha, "mudancas_locais": bool(estado.strip()), "natureza": "teste offline com dados fictícios",
                      "fontes_de_teste": fontes,
                      "consumo_e_custo": "não medidos", "grupos": grupos}, ensure_ascii=False, indent=2))
    return int(falhou)


if __name__ == "__main__":
    sys.exit(main())
