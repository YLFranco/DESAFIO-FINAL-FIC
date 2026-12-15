"""Persistência local com diretório privado por execução."""

from pathlib import Path
from tempfile import TemporaryDirectory

RAIZ = Path(__file__).resolve().parents[3]


def _gravar(doc, raiz):
    raiz.mkdir(parents=True, exist_ok=True, mode=0o700)
    destino = raiz / f"v{doc.versao_extracao}-{doc.execucao_id}"
    if destino.exists():
        raise FileExistsError("A execução já possui artefatos.")
    with TemporaryDirectory(dir=raiz, prefix=".ia02-") as tmp:
        rascunho = Path(tmp) / "artefatos"
        rascunho.mkdir(mode=0o700)
        (rascunho / "resultado.json").write_text(doc.model_dump_json(indent=2) + "\n", encoding="utf-8")
        metadados = doc.model_dump_json(exclude={"paginas", "diagnosticos"}, indent=2)
        (rascunho / "metadados.json").write_text(metadados + "\n", encoding="utf-8")
        for nome in ("bruto", "tratado"):
            partes = []
            for p in doc.paginas:
                texto = getattr(p, f"texto_{nome}")
                if nome == "bruto":
                    ocr = [(r.id, i, b.texto_bruto) for r in p.imagens for i, t in enumerate(r.tentativas, 1)
                           for b in t.blocos]
                    texto += "".join(f"\n[OCR {r}, tentativa {i}] {bruto}" for r, i, bruto in ocr)
                partes.append(f"[Página {p.numero}]\n{texto}")
            (rascunho / f"texto_{nome}.txt").write_text("\n\n".join(partes) + "\n", encoding="utf-8")
        rascunho.rename(destino)
    return destino


def persistir_anexo(doc, destino_privado):
    destino = destino_privado.resolve()
    if doc.origem != "anexo_particular" or doc.inspecao:
        raise ValueError("O destino privado recebe apenas anexos.")
    if destino.is_relative_to(RAIZ) and not destino.is_relative_to(RAIZ / "data" / "privado"):
        raise ValueError("Use um destino privado externo ao projeto ou data/privado.")
    return _gravar(doc, destino)
