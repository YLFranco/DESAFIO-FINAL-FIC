"""Executar via stdin/codigo no container descartavel do CI que inclua a IA04."""

from datetime import date
import hashlib
from pathlib import Path
import re
import sys

from app.contracts.v1.enums import Categoria
from app.core.config import read_settings
from app.services.indice.embeddings import EmbeddingSimulado
from app.services.indice.indice import IndiceAcervo
from app.services.indice.modelos import DocumentoFonte, FonteAutorizada, PaginaFonte


def require(ok):
    if not ok:
        raise ValueError("Persistencia Chroma da fixture invalida.")


mode, marker = sys.argv[1:]
require(mode in ("write", "read") and re.fullmatch("[0-9a-f]{32}", marker))
root = read_settings().index_path
require(root == Path("/app/index") and root.is_dir() and not root.is_symlink())
# O runner inteiro e descartado ao final. Nunca apagar diretorios do indice.
path = root / ("qa-ci-" + marker)
if mode == "write":
    path.mkdir(mode=0o700)
require(path.is_dir() and not path.is_symlink())
texto = "Art. 1. QA-COR identifica ALFA em uma fonte ficticia " + marker
digest = hashlib.sha256(texto.encode()).hexdigest()


class PoliticaQA:
    natureza = "ficticio"

    def vigentes(self):
        return {name: FonteAutorizada(id=name, titulo="Teste " + name, orgao="QA", versao="v1",
                sha256=digest, servicos=frozenset([Categoria("SED10")]), ano_letivo=2027,
                url="https://example.org/qa", data_acesso=date(2026, 12, 11)) for name in ("F90", "F91")}


indice = IndiceAcervo(path, EmbeddingSimulado(), PoliticaQA())
try:
    if mode == "write":
        indice.sincronizar([DocumentoFonte(fonte_id=name, versao="v1", sha256=digest, versao_extracao=3,
                            paginas=[PaginaFonte(numero=1, texto=texto)]) for name in ("F90", "F91")])
        indice.revogar("F91", "Curador QA", "Teste sintetico")
    require(indice.estado()["revogadas"] == ["F91"])
    require({r.fonte.id for r in indice.buscar("QA-COR", servico="SED10", ano_letivo=2027)} == {"F90"})
finally:
    indice.fechar()
