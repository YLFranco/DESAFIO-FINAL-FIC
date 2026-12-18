"""Lê o ZIP controlado da IA01, com inspeção explícita para fontes pendentes."""

import argparse
import csv
import hashlib
import hmac
import secrets
import json
import re
import sys
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

RAIZ = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(RAIZ))

from app.services.documentos.artefatos import _gravar
from app.services.documentos.modelos import Limites, VERSAO_EXTRACAO
from app.services.documentos.pdf import _extrair_stream, _nova_extracao, identidade_documento
from scripts.validar_acervo import ZIP_SHA, validar


# Comprovante efêmero, emitido apenas pelo fluxo operacional deste processo.
_CHAVE_EXECUCAO = secrets.token_bytes(32)


def _comprovante(doc, servico, ciclo):
    dados = f"{servico}:{ciclo}\0{doc.model_dump_json()}".encode()
    return hmac.digest(_CHAVE_EXECUCAO, dados, "sha256")


@contextmanager
def _acervo_verificado(pacote, servico, ciclo):
    acervo = RAIZ / "acervo"
    with pacote.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != ZIP_SHA:
            raise ValueError("SHA-256 do ZIP difere da âncora da IA01.")
        stream.seek(0)
        with ZipFile(stream) as z:
            validacao = validar(acervo, z, servico, ciclo)
            if validacao["erros"]:
                raise ValueError("A validação integral da IA01 encontrou inconsistências.")
            with (acervo / "inventario_fontes.csv").open(encoding="utf-8-sig", newline="") as f:
                fontes = {r["id_fonte"]: r for r in csv.DictReader(f)
                          if r["situacao_coleta"] == "LOCAL" and r["arquivo_local"].lower().endswith(".pdf")}
            yield z, fontes, set(validacao["elegiveis"])


def extrair_acervo(pacote, *, inspecao=False, ids=(), servico="SED10", ciclo="2027", limites=None):
    """Entrega PDFs conferidos. Apenas o fluxo operacional emite comprovante."""
    limites = limites or Limites()
    with _acervo_verificado(pacote, servico, ciclo) as (z, fontes, elegiveis):
        selecionadas = tuple(ids) or tuple(fontes)
        if set(selecionadas) - fontes.keys():
            raise ValueError("Há fonte solicitada sem PDF local no manifesto.")
        if not inspecao and set(selecionadas) - elegiveis:
            raise PermissionError("A IA01 não liberou todas as fontes solicitadas para o escopo.")
        for i in dict.fromkeys(selecionadas):
            r = fontes[i]
            doc = _nova_extracao("acervo_institucional", i, limites, r["versao"], inspecao, not inspecao)
            with z.open(r["arquivo_local"]) as f, BytesIO(f.read(limites.bytes_pdf + 1)) as copia:
                _extrair_stream(copia, doc, r["sha256"])
            if not inspecao and doc.hash_preservado and doc.estado != "falha":
                doc._comprovante_ia01 = _comprovante(doc, servico, ciclo)
            yield doc


def persistir_fonte(doc, raiz, *, pacote=None, servico="SED10", ciclo="2027"):
    if doc.origem != "acervo_institucional" or not re.fullmatch(r"F[0-9]+", doc.referencia_id):
        raise ValueError("O destino institucional exige um ID de fonte da IA01.")
    if doc.autorizado_ia01 is not (not doc.inspecao):
        raise PermissionError("Indicadores de autorização e inspeção inconsistentes.")
    if pacote is None:
        raise PermissionError("A persistência exige verificar o ZIP e a política da IA01.")
    if not doc.inspecao and not (
            doc._comprovante_ia01
            and hmac.compare_digest(doc._comprovante_ia01, _comprovante(doc, servico, ciclo))):
        raise PermissionError("Resultado sem comprovante operacional válido no escopo.")
    with _acervo_verificado(pacote, servico, ciclo) as (z, fontes, elegiveis):
        fonte = fontes.get(doc.referencia_id)
        if (not fonte or doc.versao_extracao != VERSAO_EXTRACAO
                or doc.versao_documento != fonte["versao"] or doc.sha256 != fonte["sha256"]
                or doc.tamanho_bytes != z.getinfo(fonte["arquivo_local"]).file_size
                or doc.hash_preservado is not True
                or doc.documento_id != identidade_documento(doc.origem, doc.referencia_id, doc.sha256)):
            raise ValueError("Identidade, versão ou integridade da extração não corresponde ao acervo.")
        if not doc.inspecao and doc.referencia_id not in elegiveis:
            raise PermissionError("Fonte sem elegibilidade vigente no escopo.")

    raiz = raiz.resolve()
    if raiz.is_relative_to(RAIZ) and not raiz.is_relative_to(RAIZ / "data" / "ia02"):
        raise ValueError("No projeto, os artefatos institucionais ficam em data/ia02.")
    if {"inspecao", "autorizado"}.intersection(p.casefold() for p in raiz.parts):
        raise ValueError("A raiz deve ficar acima das áreas de inspeção e autorização.")
    caminho = raiz / ("inspecao" if doc.inspecao else "autorizado") / doc.referencia_id / doc.sha256
    if caminho.resolve() != caminho:
        raise ValueError("O destino institucional não pode redirecionar entre áreas.")
    return _gravar(doc, caminho)


def resumo(doc):
    return {
        "fonte": doc.referencia_id, "sha256": doc.sha256, "hash_preservado": doc.hash_preservado,
        "estado": doc.estado, "inspecao": doc.inspecao, "autorizado_ia01": doc.autorizado_ia01,
        "paginas": [{"pagina": p.numero, "estado": p.estado, "classe": p.classificacao, "metodos": p.metodos,
                     "colunas": p.colunas, "diagnosticos": [d.tipo for d in p.diagnosticos],
                     "tabelas": [{"bbox": t.bbox, "linhas": len(t.celulas), "conferencia": t.conferencia}
                                 for t in p.tabelas],
                     "ocr": [{"bbox": r.bbox, "tentativas": len(r.tentativas),
                              "duplicados": sum(b.descarte == "duplicado_nativo"
                                                for t in r.tentativas for b in t.blocos),
                              "ilegivel": sum(b.confirmacao == "ilegivel" for t in r.tentativas for b in t.blocos)}
                             for r in p.imagens if r.tentativas]}
                    for p in doc.paginas],
        "diagnosticos": [d.tipo for d in doc.diagnosticos],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path)
    parser.add_argument("--inspecao", action="store_true", help="Artefatos locais de teste, fora do RAG")
    parser.add_argument("--fonte", action="append", default=[])
    parser.add_argument("--saida", type=Path, default=RAIZ / "data" / "ia02")
    parser.add_argument("--servico", default="SED10", choices=[f"SED{i:02}" for i in range(1, 11)])
    parser.add_argument("--ciclo", default="2027", choices=["2026", "2027"])
    args = parser.parse_args()
    try:
        resultados = []
        for doc in extrair_acervo(args.zip, inspecao=args.inspecao, ids=args.fonte,
                                  servico=args.servico, ciclo=args.ciclo):
            resultado = resumo(doc)
            try:
                persistir_fonte(doc, args.saida, pacote=args.zip, servico=args.servico, ciclo=args.ciclo)
            except (OSError, BadZipFile, ValueError) as exc:
                resultado["erro_persistencia"] = (str(exc) if isinstance(exc, (ValueError, PermissionError))
                                                  else type(exc).__name__)
            resultados.append(resultado)
        print(json.dumps(resultados, ensure_ascii=False, indent=2))
        return int(any(d["estado"] != "concluida" or "erro_persistencia" in d for d in resultados))
    except (OSError, BadZipFile, ValueError) as exc:
        print(json.dumps({"erro": str(exc) if isinstance(exc, (ValueError, PermissionError)) else type(exc).__name__}),
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
