"""Adaptação interna de anexos ao contrato público v1."""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.contracts.v1.enums import ErroCodigo, EstadoCampo
from app.contracts.v1.models import CampoExtraidoV1, DetalheErroV1, ErroV1, ExtracaoV1, OrigemExtracaoV1

from .modelos import BBox, Documento, VERSAO_EXTRACAO, VinculoAnexo
from .pdf import FORMATOS_PDF, identidade_documento


@dataclass(frozen=True)
class CampoLocal:
    nome: str
    valor: str | int | None
    estado: EstadoCampo
    pagina: int
    metodo: str
    bbox: BBox
    elemento: str


def _referencia_elemento(pagina, elemento):
    for b in pagina.blocos:
        if b.id == elemento and b.pagina == pagina.numero and not b.descarte and b.texto_bruto:
            return b.metodo, b.bbox, b.confirmacao
    for t in pagina.tabelas:
        if t.pagina != pagina.numero:
            continue
        if t.id == elemento:
            return t.metodo, t.bbox, "a_confirmar" if t.alertas else "observado"
        celula = re.fullmatch(re.escape(t.id) + r":linha([1-9][0-9]*):coluna([1-9][0-9]*)", elemento)
        if celula:
            lin, col = (int(v)-1 for v in celula.groups())
            if lin < len(t.celulas) and col < len(t.celulas[lin]) and t.celulas[lin][col]:
                return t.metodo, t.celulas[lin][col], "a_confirmar" if t.alertas else "observado"
    raise ValueError("Elemento de origem inexistente ou descartado.")


def _falha_integridade(doc: Documento, anexo):
    """Recusa do extrator: bytes observados divergem dos metadados declarados no mesmo anexo.

    Só vale para o formato exato produzido por ``_extrair_stream``: falha sem páginas,
    original preservado e um único diagnóstico ``integridade_divergente``, com divergência real.
    """
    return (doc.estado == "falha" and not doc.paginas and doc.hash_preservado is True
            and doc.tamanho_bytes is not None
            and (anexo.sha256 != doc.sha256 or anexo.tamanho_bytes != doc.tamanho_bytes)
            and [(d.codigo, d.tipo, d.pagina) for d in doc.diagnosticos]
            == [(ErroCodigo.ARQUIVO_INVALIDO, "integridade_divergente", None)])


def adaptar_anexo(doc: Documento, anexo, campos: Iterable[CampoLocal] = ()):
    if (doc.origem != "anexo_particular" or doc.referencia_id != anexo.id
            or anexo.formato not in FORMATOS_PDF or doc.versao_extracao != VERSAO_EXTRACAO):
        raise ValueError("Extração e anexo precisam pertencer ao mesmo contexto PDF e versão.")
    esperado = VinculoAnexo(protocolo=anexo.protocolo, formato=anexo.formato,
                            sha256=anexo.sha256, tamanho_bytes=anexo.tamanho_bytes)
    if (doc.vinculo_anexo != esperado
            or doc.documento_id != identidade_documento(doc.origem, anexo.id, doc.sha256)):
        raise ValueError("Identidade do anexo não corresponde à extração.")
    sem_hash = doc.sha256 is None
    divergente = not sem_hash and _falha_integridade(doc, anexo)
    if sem_hash:
        if doc.estado != "falha":
            raise ValueError("Resultado extraído exige verificação de hash.")
    elif (anexo.sha256 != doc.sha256 or anexo.tamanho_bytes != doc.tamanho_bytes
          or doc.hash_preservado is not True) and not divergente:
        raise ValueError("Integridade do anexo não corresponde à extração.")

    def adaptar(c):
        pagina = next((p for p in doc.paginas if p.numero == c.pagina and p.estado != "falha"), None)
        if pagina is None or pagina.bbox is None:
            raise ValueError("O campo precisa apontar para uma página lida.")
        metodo, origem, confirmacao = _referencia_elemento(pagina, c.elemento)
        x0, y0, x1, y1 = c.bbox
        a, b, d, e = pagina.bbox
        if c.metodo != metodo or c.bbox != origem or not (a <= x0 < x1 <= d and b <= y0 < y1 <= e):
            raise ValueError("Método ou caixa incompatível com o elemento na página.")
        if (metodo == "tesseract" or confirmacao != "observado") and c.estado not in {
                EstadoCampo.A_CONFIRMAR, EstadoCampo.ILEGIVEL}:
            raise ValueError("O elemento exige confirmação ou marcação de ilegibilidade.")
        caixa = ", ".join(f"{v:.2f}" for v in origem)
        return CampoExtraidoV1(nome=c.nome, valor=c.valor, estado=c.estado, origem=OrigemExtracaoV1(
            anexo_id=anexo.id, formato=anexo.formato, pagina=c.pagina,
            localizador=f"{c.elemento}, {metodo}, bbox [{caixa}] pt"))

    erro = None
    if doc.estado != "concluida":
        codigo = ErroCodigo.EXTRACAO_INCOMPLETA
        if doc.estado == "falha" and any(d.codigo == ErroCodigo.ARQUIVO_INVALIDO for d in doc.diagnosticos):
            codigo = ErroCodigo.ARQUIVO_INVALIDO
        erro = ErroV1(codigo=codigo, mensagem="Processamento do anexo incompleto ou inválido.",
                      correlacao_id=doc.execucao_id,
                      detalhes=[DetalheErroV1(local=["paginas", d.pagina] if d.pagina else ["anexo"],
                                               tipo=d.tipo, mensagem=d.mensagem) for d in doc.diagnosticos])
    metodos = list(dict.fromkeys(m for p in doc.paginas for m in p.metodos))
    alertas = sorted({a for p in doc.paginas for a in p.alertas})
    if sem_hash:
        alertas.append("O hash dos bytes não pôde ser verificado. O erro está vinculado aos metadados da solicitação.")
    if divergente:
        alertas.append("Os bytes observados divergem do hash ou tamanho declarados. Nenhum campo foi extraído.")
    if any(p.classificacao == "mista" for p in doc.paginas):
        alertas.append("O PDF contém página mista. O formato declarado do anexo foi preservado.")
    return ExtracaoV1(id=str(doc.execucao_id), anexo_id=anexo.id, formato=anexo.formato,
                      versao=doc.versao_extracao, metodo=" + ".join(metodos) or "validação_pdf",
                      extraida_em=doc.concluido_em, estado=doc.estado,
                      campos=[adaptar(c) for c in campos] if doc.estado != "falha" else [],
                      alertas=alertas, erro=erro)


def campos_das_fixtures_qa01(doc):
    """Regras dos rótulos acadêmicos da QA01. Uso somente em fixtures."""
    if doc.origem != "anexo_particular":
        raise ValueError("O mapeamento QA01 exige um anexo de teste.")
    encontrados = {}
    rotulos = {"Serviço de teste": ("categoria_de_teste", r"SED(?:0[1-9]|10)"),
               "Ciclo": ("ciclo", r"[0-9]{4}"),
               "Estudante de teste": ("estudante", r"EST-TESTE-[0-9]+")}
    for p in doc.paginas:
        for t in p.tabelas:
            if t.conferencia != "coerente_espacialmente":
                continue
            for i, linha in enumerate(t.linhas_tratadas):
                if len(linha) != 2 or linha[0] not in rotulos:
                    continue
                nome, regra = rotulos[linha[0]]
                if linha[1] and re.fullmatch(regra, linha[1]) and t.celulas[i][1]:
                    valor = int(linha[1]) if nome == "ciclo" else linha[1]
                    encontrados.setdefault(nome, CampoLocal(nome, valor, EstadoCampo.APRESENTADO_LEGIVEL,
                        p.numero, t.metodo, t.celulas[i][1], f"{t.id}:linha{i+1}:coluna2"))
        for r in p.imagens:
            blocos = [b for b in p.blocos if b.metodo == "tesseract"
                      and b.id.startswith(f"p{p.numero}-{r.id}-") and not b.descarte]
            for i, b in enumerate(blocos):
                texto = b.texto_bruto.strip().upper()
                for rotulo, nome, regra in (("ESTUDANTE", "estudante", r"EST-TESTE-[0-9]+"),
                                            ("CICLO", "ciclo", r"[0-9]{4}")):
                    achado = re.fullmatch(rf"{rotulo}[: ]+({regra})", texto)
                    if achado and b.confirmacao == "a_confirmar":
                        valor = int(achado[1]) if nome == "ciclo" else achado[1]
                        encontrados.setdefault(nome, CampoLocal(nome, valor, EstadoCampo.A_CONFIRMAR,
                                                                 p.numero, b.metodo, b.bbox, b.id))
                if re.fullmatch(r"ENDERE[CÇ]O[: ]*", texto) and i + 1 < len(blocos):
                    linha = blocos[i+1]
                    valor = linha.texto_bruto.strip().upper()
                    legivel = linha.confirmacao == "a_confirmar" and re.fullmatch(
                        r"(?:RUA|AVENIDA|TRAVESSA) [A-ZÀ-Ú][A-ZÀ-Ú ]+, *[0-9]+", valor)
                    estado = EstadoCampo.A_CONFIRMAR if legivel else EstadoCampo.ILEGIVEL
                    encontrados.setdefault("endereco_simulado", CampoLocal(
                        "endereco_simulado", valor if legivel else None, estado,
                        p.numero, linha.metodo, linha.bbox, linha.id))
    return list(encontrados.values())
