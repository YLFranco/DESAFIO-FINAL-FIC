"""Constrói e mantém o índice operacional da IA04 a partir do acervo autorizado pela IA01."""

import argparse
import csv
import hmac
import json
import sys
from pathlib import Path
from zipfile import BadZipFile

RAIZ = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(RAIZ))

from pydantic import ValidationError

from app.core.config import read_settings
from app.services.indice.chunking import de_extracao
from app.services.indice.embeddings import EmbeddingOpenAI
from app.services.indice.indice import SERVICOS, IndiceAcervo
from app.services.indice.modelos import ErroAutorizacao, ErroIndice, FonteAutorizada
from app.services.indice.revogacoes import MarcoRevogacoes, Revogacoes
from scripts import extrair_acervo_pdf as extracao
from scripts.validar_acervo import CAMPOS, interpretar_data, ler, validar

ACERVO = RAIZ / "acervo"
# Motivos do validador que dizem respeito ao recorte consultado ou ao ZIP, e não à fonte.
# A integridade dos bytes é conferida na indexação e fica presa ao SHA-256 de cada trecho.
MOTIVOS_DE_RECORTE = {"ciclo incompatível", "serviço incompatível", "integridade do ZIP não verificada"}


class PoliticaIA01:
    """Lê a decisão vigente da curadoria com o próprio validador da IA01, sem regra paralela."""

    def __init__(self, acervo=ACERVO, *, natureza="operacional"):
        if (natureza == "operacional") != (Path(acervo).resolve() == ACERVO):
            raise ErroAutorizacao("O acervo do projeto é o único aceito no índice operacional, e só nele.")
        self.acervo, self.natureza = Path(acervo), natureza

    def conhece(self, fonte_id):
        """Evita registrar a retirada de um ID digitado errado. Catálogo ilegível não impede retirar."""
        try:
            return any(r["id_fonte"] == fonte_id for r in ler(self.acervo, "inventario_fontes", CAMPOS, []))
        except (OSError, ValueError, csv.Error):
            return True

    def vigentes(self):
        try:
            resultado = validar(self.acervo, incluir_inventario=True)
        except (OSError, ValueError, csv.Error):
            raise ErroAutorizacao("Catálogo da IA01 ausente ou ilegível.") from None
        if resultado["erros"]:
            raise ErroAutorizacao("O catálogo da IA01 tem inconsistências; nenhuma fonte foi liberada.")
        fontes = {}
        for r in resultado["inventario"]:
            impedimentos = set(resultado["nao_elegiveis"].get(r["id_fonte"], ())) - MOTIVOS_DE_RECORTE
            if r["status_autorizacao"] != "APROVADO" or impedimentos or r["servicos"] == "Fora de escopo":
                continue
            try:
                fontes[r["id_fonte"]] = FonteAutorizada(
                    id=r["id_fonte"], titulo=r["titulo"], orgao=r["orgao"], versao=r["versao"], sha256=r["sha256"],
                    servicos=frozenset(SERVICOS if r["servicos"] == "Todos" else
                                       (s for s in SERVICOS if s in r["servicos"].split("|"))),
                    ano_letivo=None if r["ano_letivo"] == "NA" else int(r["ano_letivo"]),
                    url=r["url_origem"], data_acesso=interpretar_data(r["data_coleta"], aceita_br=True))
            except (ValidationError, ValueError):
                raise ErroAutorizacao(f"{r['id_fonte']}: metadados incompatíveis com a indexação.") from None
        return fontes


def documentos_autorizados(pacote, fontes):
    """Extrai do ZIP controlado cada fonte vigente e confere o comprovante da IA02."""
    for fonte in fontes:
        servico = min(fonte.servicos)
        ciclo = str(fonte.ano_letivo or 2027)
        for doc in extracao.extrair_acervo(pacote, ids=[fonte.id], servico=servico, ciclo=ciclo):
            esperado = extracao._comprovante(doc, servico, ciclo)
            if not doc._comprovante_ia01 or not hmac.compare_digest(doc._comprovante_ia01, esperado):
                raise ErroAutorizacao(f"{fonte.id}: extração sem comprovante operacional válido.")
            yield de_extracao(doc)


def executar(args, politica, provedor):
    pasta = args.indice or read_settings().index_path
    if args.comando == "marco-revogacoes":
        revogacoes = Revogacoes(pasta)
        with revogacoes.travada():
            return revogacoes.ler().marco().model_dump(mode="json")
    if args.comando == "recuperar":
        try:
            marco = MarcoRevogacoes.model_validate_json(args.marco_revogacoes.read_bytes())
        except (OSError, ValidationError):
            raise ErroAutorizacao("Marco de revogações ausente ou inválido.") from None
        revogacoes = Revogacoes(pasta)
        with revogacoes.travada():
            if revogacoes.ler().marco() != marco:
                raise ErroAutorizacao("A cópia de revogações diverge do marco externo atual.")
    indice = IndiceAcervo(pasta, provedor, politica)
    try:
        if args.comando in {"sincronizar", "reconstruir", "recuperar"}:
            revogadas = indice.revogacoes.ativas()
            fontes = [f for i, f in sorted(politica.vigentes().items()) if i not in revogadas]
            if args.comando == "recuperar" and not fontes:
                # Mesmo sem PDFs elegíveis, atesta a cópia controlada da curadoria.
                with extracao._acervo_verificado(args.zip, "SED10", "2027"):
                    pass
            operar = indice.sincronizar if args.comando == "sincronizar" else indice.reconstruir
            resultado = operar(documentos_autorizados(args.zip, fontes))
            return {"fontes": resultado, "estado": indice.estado(), "tokens_embedding": getattr(
                provedor, "tokens_usados", 0)}
        if args.comando in {"revogar", "restaurar"}:
            if not politica.conhece(args.fonte):
                raise ValueError(f"{args.fonte}: fonte inexistente no inventário da IA01.")
            mudou = getattr(indice, args.comando)(args.fonte, args.responsavel, args.justificativa)
            resultado = {"fonte_id": args.fonte, "registrado": mudou}
            if args.comando == "revogar":
                # O bloqueio já vale. A remoção física pode esperar o fim de outra escrita.
                try:
                    resultado["removidas"] = indice.expurgar()
                except ErroIndice as erro:
                    resultado["expurgo_pendente"] = str(erro)
            return resultado
        if args.comando == "expurgar":
            return {"removidas": indice.expurgar()}
        return indice.estado()
    finally:
        indice.fechar()


def main(argumentos=None, *, politica=None, provedor=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--indice", type=Path, help="Padrão: EDUORIENTA_INDEX_PATH")
    sub = parser.add_subparsers(dest="comando", required=True)
    for nome in ("sincronizar", "reconstruir"):
        sub.add_parser(nome).add_argument("zip", type=Path)
    recuperar = sub.add_parser("recuperar", help="Reconstrói uma cópia conferida pelo marco externo atual")
    recuperar.add_argument("zip", type=Path)
    recuperar.add_argument("--marco-revogacoes", type=Path, required=True)
    sub.add_parser("marco-revogacoes", help="Emite o marco do registro atual para guarda separada")
    for nome in ("revogar", "restaurar"):
        p = sub.add_parser(nome)
        p.add_argument("fonte")
        p.add_argument("--responsavel", required=True)
        p.add_argument("--justificativa", required=True)
    sub.add_parser("expurgar")
    sub.add_parser("estado")
    args = parser.parse_args(argumentos)
    try:
        resultado = executar(args, politica or PoliticaIA01(), provedor or EmbeddingOpenAI())
    except (ErroIndice, OSError, BadZipFile, ValueError) as exc:
        mensagem = str(exc) if isinstance(exc, (ErroIndice, PermissionError)) or type(exc) is ValueError else (
            type(exc).__name__)
        print(json.dumps({"erro": mensagem}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
