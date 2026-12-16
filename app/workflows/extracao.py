"""Adapta os extratores locais. O original fica na área privada da API."""

import json
from pathlib import Path
from subprocess import run
import sys
from tempfile import TemporaryDirectory

from app.contracts.v1.enums import EstadoCampo, FormatoEntrada
from app.contracts.v1.models import AnexoV1, ExtracaoV1
from app.operational.files import ArquivosPrivados
from app.services.documentos.adaptadores import CampoLocal, adaptar_anexo
from app.services.documentos.modelos import Limites
from app.services.documentos.pdf import FORMATOS_PDF, extrair_anexo
from app.services.estruturados import extrair_entrada
from .limites import IntegracaoPendente


def _campos_pdf(documento):
    for pagina in documento.paginas:
        if pagina.estado == "falha":
            continue
        for bloco in pagina.blocos:
            if bloco.descarte or not bloco.texto_bruto.strip():
                continue
            estado = {
                "observado": EstadoCampo.APRESENTADO_LEGIVEL,
                "a_confirmar": EstadoCampo.A_CONFIRMAR,
                "ilegivel": EstadoCampo.ILEGIVEL,
            }[bloco.confirmacao]
            yield CampoLocal(
                bloco.id, None if estado == EstadoCampo.ILEGIVEL else bloco.texto_bruto,
                estado, pagina.numero, bloco.metodo, bloco.bbox, bloco.id,
            )
        for tabela in pagina.tabelas:
            estado = (EstadoCampo.A_CONFIRMAR if tabela.alertas
                      else EstadoCampo.APRESENTADO_LEGIVEL)
            for indice, linha in enumerate(tabela.linhas_brutas):
                for coluna, texto in enumerate(linha):
                    caixa = tabela.celulas[indice][coluna]
                    if texto and texto.strip() and caixa is not None:
                        origem = f"{tabela.id}:linha{indice + 1}:coluna{coluna + 1}"
                        yield CampoLocal(origem, texto, estado, pagina.numero, tabela.metodo, caixa, origem)


def _extrair_docx(caminho, anexo):
    try:
        from app.services.documentos.docx import adaptar_anexo_docx, extrair_docx
        from app.services.documentos.modelos_midia import CampoMidia
    except ModuleNotFoundError as erro:
        if erro.name != "app.services.documentos.docx":
            raise
        raise IntegracaoPendente("O leitor DOCX aguarda integração da IA03.") from None
    documento = extrair_docx(caminho, anexo)
    campos = [
        CampoMidia(elemento.id, elemento.texto_tratado, EstadoCampo.APRESENTADO_LEGIVEL, elemento.id)
        for elemento in documento.elementos if elemento.texto_tratado
    ]
    return adaptar_anexo_docx(documento, anexo, campos)


def _extrair(copia, anexo, timeout):
    if anexo.formato in FORMATOS_PDF:
        limites = Limites(timeout_ocr_s=max(0.1, timeout / 2), orcamento_ocr_s=max(0.1, timeout / 2))
        documento = extrair_anexo(copia, anexo, limites=limites)
        return adaptar_anexo(documento, anexo, _campos_pdf(documento))
    if anexo.formato == FormatoEntrada.DOCX:
        return _extrair_docx(copia, anexo)
    return extrair_entrada(copia, anexo)


def extrair_com_timeout(arquivos: ArquivosPrivados, anexo, timeout):
    """Entradas e saídas usam pipes privados. A API remove a cópia após timeout."""
    if anexo.formato == FormatoEntrada.AUDIO:
        # Só usa transcrição autorizada que já esteja persistida pela IA03.
        raise IntegracaoPendente("O áudio aguarda uma transcrição autorizada da IA03.")
    original = arquivos.ler(anexo)
    raiz_temporaria = arquivos.raiz / "processamento"
    raiz_temporaria.mkdir(mode=0o700, exist_ok=True)
    if raiz_temporaria.is_symlink():
        raise ValueError("Diretório temporário privado inválido.")
    with TemporaryDirectory(prefix="extracao-", dir=raiz_temporaria) as temporario:
        copia = Path(temporario) / "original"
        copia.write_bytes(original)
        processo = run(
            [sys.executable, "-m", "app.workflows.extracao"],
            input=json.dumps({"copia": str(copia), "anexo": anexo.model_dump(mode="json"),
                              "timeout": timeout}).encode("utf-8"),
            capture_output=True, timeout=timeout,
        )
    if processo.returncode == 2:
        raise IntegracaoPendente("Anexo aguarda o adaptador autorizado da IA03.")
    if processo.returncode != 0:
        raise ValueError("Falha ao executar o extrator local.")
    return ExtracaoV1.model_validate_json(processo.stdout)


def main():
    try:
        entrada = json.load(sys.stdin.buffer)
        resultado = _extrair(Path(entrada["copia"]), AnexoV1.model_validate(entrada["anexo"]), entrada["timeout"])
    except IntegracaoPendente:
        return 2
    except (OSError, ValueError):
        return 1
    sys.stdout.buffer.write(resultado.model_dump_json().encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
