"""Adaptadores locais e limitados. O chamador deve autorizar anexo e caminho.

Nenhum conteúdo é executado, transmitido, indexado ou gravado por este módulo.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import csv
import hashlib
import io
import json
from pathlib import Path
import re
from typing import Iterable
from uuid import uuid4
from zipfile import ZipFile

from app.contracts.v1.enums import ErroCodigo, EstadoCampo, FormatoEntrada
from app.contracts.v1.models import (
    AnexoV1, CampoExtraidoV1, DetalheErroV1, ErroV1, ExtracaoV1, OrigemExtracaoV1,
)

from .normalizacao import ALIASES, DESTINOS, chave, normalizar, valor_json


@dataclass(frozen=True)
class LimitesLeitura:
    max_bytes: int = 5 * 1024 * 1024
    max_registros: int = 10_000
    max_colunas: int = 128
    max_campos: int = 50_000
    max_profundidade_json: int = 20
    max_nos_json: int = 100_000
    max_membros_zip: int = 512
    max_bytes_expandidos: int = 32 * 1024 * 1024
    max_razao_zip: int = 200

    def __post_init__(self):
        if any(type(v) is not int or v < 1 for v in vars(self).values()):
            raise ValueError("Limites devem ser inteiros positivos.")


class EntradaInvalida(Exception):
    def __init__(self, tipo: str, mensagem: str, local=()):
        self.tipo, self.mensagem, self.local = tipo, mensagem, list(local)
        super().__init__(mensagem)


class _Resultado:
    def __init__(self, anexo, limites):
        self.anexo, self.limites = anexo, limites
        self.campos, self.alertas, self.detalhes = [], [], []
        self.vistos, self.referencias = {}, {}
        self.registros = 0

    def origem(self, localizador, **local):
        return OrigemExtracaoV1(anexo_id=self.anexo.id, formato=self.anexo.formato,
                                localizador=localizador, **local)

    def problema(self, tipo, mensagem, local=()):
        # Diagnósticos não ecoam valores particulares, exceções nem caminhos locais.
        if len(self.detalhes) < 200:
            self.detalhes.append(DetalheErroV1(local=["anexos", self.anexo.id, *local],
                                              tipo=tipo, mensagem=mensagem))
        elif "Diagnósticos adicionais limitados a 200 ocorrências." not in self.alertas:
            self.alertas.append("Diagnósticos adicionais limitados a 200 ocorrências.")

    def campo(self, nome, valor, origem, problema=None):
        if len(self.campos) >= self.limites.max_campos:
            raise EntradaInvalida("limite_campos", "Limite de campos extraídos excedido.")
        estado = EstadoCampo.A_CONFIRMAR if problema else (
            EstadoCampo.AUSENTE_NO_MATERIAL if valor is None else EstadoCampo.APRESENTADO_LEGIVEL)
        self.campos.append(CampoExtraidoV1(nome=nome, valor=valor, estado=estado, origem=origem))
        if problema:
            if problema == "numero_nao_finito":
                local = [nome]
                if origem.planilha is not None and origem.celula is not None:
                    local += ["aba", origem.planilha, "celula", origem.celula]
                self.problema(problema, "Número não finito mantido como null para conferência na origem preservada.", local)
            else:
                self.problema(problema, "Valor conservado para conferência, sem correção presumida.", [nome])

    def registro(self, pares, origem_base):
        """pares: (cabeçalho, valor original, origem, problema de célula)."""
        self.registros += 1
        if self.registros > self.limites.max_registros:
            raise EntradaInvalida("limite_registros", "Limite de registros excedido.")
        prefixo = f"r{self.registros:06d}_"
        inicio = len(self.campos)
        mapeados = {}
        for indice, (cabecalho, bruto, origem, problema) in enumerate(pares, 1):
            destino = DESTINOS.get(chave(cabecalho))
            nome = destino if destino and destino not in mapeados else f"extra_{indice:03d}"
            valor, tipo = normalizar(destino or "", bruto)
            if destino in mapeados:
                problema = "alias_duplicado"
                self.campos[mapeados[destino]].estado = EstadoCampo.A_CONFIRMAR
            elif destino:
                mapeados[destino] = len(self.campos)
            self.campo(prefixo + nome, valor, origem, problema or tipo)
        for nome in ALIASES:
            if nome not in mapeados:
                self.campo(prefixo + nome, None, origem_base)
        # Não remover repetições: cada linha mantém sua origem e seus valores.
        atuais = self.campos[inicio:]
        assinatura = json.dumps(sorted((c.nome[len(prefixo):], c.valor) for c in atuais),
                                ensure_ascii=False, sort_keys=True, allow_nan=False)
        referencia = next((c.valor for c in atuais if c.nome == prefixo + "referencia"), None)
        anterior = self.vistos.get(assinatura)
        if anterior is not None:
            self.problema("registro_duplicado", f"Registro repete o registro {anterior[0]}; ambos preservados.",
                          [prefixo.rstrip("_")])
        elif isinstance(referencia, str) and referencia in self.referencias:
            anterior = self.referencias[referencia]
            self.problema("referencia_conflitante", f"Referência repetida com conteúdo diferente do registro {anterior[0]}.",
                          [prefixo.rstrip("_")])
        if anterior is not None:
            for campo in [*self.campos[anterior[1]:anterior[2]], *atuais]:
                # Ausências continuam explicitamente ausentes.
                if campo.valor is not None:
                    campo.estado = EstadoCampo.A_CONFIRMAR
        posicao = (self.registros, inicio, len(self.campos))
        self.vistos.setdefault(assinatura, posicao)
        if isinstance(referencia, str):
            self.referencias.setdefault(referencia, posicao)

    def finalizar(self):
        if not self.campos and not self.detalhes:
            self.problema("sem_registros", "A entrada não contém campos ou registros legíveis.")
        ausentes = sum(c.estado == EstadoCampo.AUSENTE_NO_MATERIAL for c in self.campos)
        if ausentes:
            self.alertas.append(f"{ausentes} campos vazios ou ausentes mantidos como null; nenhuma informação presumida.")
        erro = None
        if self.detalhes:
            erro = ErroV1(codigo=ErroCodigo.EXTRACAO_INCOMPLETA if self.campos else ErroCodigo.ARQUIVO_INVALIDO,
                          mensagem="Consulte os diagnósticos da entrada particular.",
                          detalhes=self.detalhes, correlacao_id=uuid4())
        return ExtracaoV1(id="EXT-" + uuid4().hex, anexo_id=self.anexo.id, formato=self.anexo.formato,
                          versao=1, metodo="dat01_local_v1", extraida_em=datetime.now(timezone.utc),
                          estado=("parcial" if self.campos else "falha") if erro else "concluida",
                          campos=self.campos, alertas=self.alertas, erro=erro)


def _decodificar(conteudo):
    try:
        texto = conteudo.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EntradaInvalida("codificacao_invalida", "Esperado UTF-8 (BOM opcional); não houve substituição de caracteres.") from exc
    if "\x00" in texto:
        raise EntradaInvalida("texto_binario", "Texto contém bytes nulos; confira formato e codificação.")
    return texto


def _texto(texto, resultado):
    pares = []
    for numero, linha in enumerate(texto.splitlines(), 1):
        if not linha.strip():
            continue
        origem = resultado.origem(f"Linha {numero}, trecho integral.", linha=numero)
        resultado.campo(f"texto_l{numero:06d}", linha, origem)
        rotulo = re.fullmatch(r"\s*([^:]{1,80}):\s*(.*)", linha)
        if rotulo and chave(rotulo[1]) in DESTINOS:
            pares.append((rotulo[1], rotulo[2], origem, None))
            continue
        # Somente menções literais com contexto documentado; não inferir serviço.
        for expressao, nome in ((r"\bmatrícula de ([0-9]{4})\b", "ano_letivo"),
                                (r"\bEstudante de teste ([\w-]+)\b", "estudante_id")):
            for achado in re.finditer(expressao, linha, re.IGNORECASE):
                trecho = resultado.origem(f"Linha {numero}, caracteres {achado.start(1) + 1}–{achado.end(1)}.", linha=numero)
                pares.append((nome, achado[1], trecho, None))
    if resultado.campos:
        resultado.registro(pares, resultado.origem("Texto completo; campo não localizado.", linha=1))


class _ObjetoJSON(list):
    """Pares, para não perder chaves repetidas durante json.loads."""


def _json(texto, resultado):
    def constante(_):
        raise EntradaInvalida("numero_nao_finito", "JSON não aceita NaN ou infinito.")

    try:
        objeto = json.loads(texto, object_pairs_hook=_ObjetoJSON, parse_constant=constante)
    except json.JSONDecodeError as exc:
        raise EntradaInvalida("json_invalido", "JSON malformado.", ["linha", exc.lineno, "coluna", exc.colno]) from exc
    except (RecursionError, ValueError) as exc:
        raise EntradaInvalida("json_invalido", "JSON excessivamente profundo ou número inválido.") from exc
    nos = 0

    def conferir(valor, profundidade=0):
        nonlocal nos
        nos += 1
        if profundidade > resultado.limites.max_profundidade_json or nos > resultado.limites.max_nos_json:
            raise EntradaInvalida("limite_json", "Limites de profundidade ou elementos JSON excedidos.")
        if isinstance(valor, _ObjetoJSON):
            nomes = [k for k, _ in valor]
            try:
                for nome in nomes:
                    nome.encode("utf-8")
            except UnicodeError as exc:
                raise EntradaInvalida("unicode_invalido", "JSON contém escape Unicode inválido em chave.") from exc
            if len(nomes) != len(set(nomes)):
                # Rejeitar todo documento: não escolher silenciosamente uma ocorrência.
                raise EntradaInvalida("chave_json_duplicada", "Objeto JSON contém chave repetida; original não alterado.")
            return {k: conferir(v, profundidade + 1) for k, v in valor}
        if isinstance(valor, list):
            return [conferir(v, profundidade + 1) for v in valor]
        if isinstance(valor, str):
            try:
                valor.encode("utf-8")
            except UnicodeError as exc:
                raise EntradaInvalida("unicode_invalido", "JSON contém escape Unicode inválido em valor.") from exc
        try:
            return valor_json(valor)
        except ValueError as exc:
            raise EntradaInvalida("numero_nao_finito", "JSON contém número não finito.") from exc

    objeto = conferir(objeto)
    base = "$"
    if isinstance(objeto, dict) and "registro" in objeto:
        registros, base = [objeto["registro"]], '$["registro"]'
    elif isinstance(objeto, dict) and "registros" in objeto:
        registros, base = objeto["registros"], '$["registros"]'
    else:
        registros = [objeto] if isinstance(objeto, dict) else objeto
    if not isinstance(registros, list):
        raise EntradaInvalida("estrutura_json", "Esperado objeto, lista de objetos, registro ou registros.")
    if isinstance(objeto, dict) and base != "$":
        if "registro" in objeto and "registros" in objeto:
            raise EntradaInvalida("estrutura_json_ambigua", "Use registro ou registros, sem ambos no mesmo documento.")
        for indice, (nome, valor) in enumerate(objeto.items(), 1):
            if nome not in {"registro", "registros"}:
                caminho = "$[" + json.dumps(nome, ensure_ascii=False) + "]"
                resultado.campo(f"documento_extra_{indice:03d}", valor,
                                resultado.origem(caminho, caminho_json=caminho))
    for indice, registro in enumerate(registros):
        caminho = base if base == '$["registro"]' or (base == "$" and isinstance(objeto, dict)) else f"{base}[{indice}]"
        if not isinstance(registro, dict):
            resultado.problema("registro_invalido", "Item não é um objeto; próximo item será processado.", [caminho])
            continue
        if not registro:
            resultado.problema("registro_vazio", "Objeto de registro vazio; próximo item será processado.", [caminho])
            continue
        if len(registro) > resultado.limites.max_colunas:
            resultado.problema("limite_colunas", "Objeto excede limite de campos por registro.", [caminho])
            continue
        pares = []
        for nome, valor in registro.items():
            local = caminho + "[" + json.dumps(nome, ensure_ascii=False) + "]"
            pares.append((nome, valor, resultado.origem(local, caminho_json=local), None))
        resultado.registro(pares, resultado.origem(caminho + "; campo ausente.", caminho_json=caminho))


def _cabecalho(valores, resultado, local):
    if not valores or len(valores) > resultado.limites.max_colunas:
        raise EntradaInvalida("cabecalho_invalido", "Cabeçalho vazio ou excede limite de colunas.", local)
    if any(not isinstance(v, str) or not v.strip() for v in valores):
        raise EntradaInvalida("cabecalho_invalido", "Todos os cabeçalhos precisam de nomes textuais não vazios.", local)
    nomes = [chave(v) for v in valores]
    destinos = [DESTINOS.get(n, n) for n in nomes]
    if any(not n for n in nomes) or len(destinos) != len(set(destinos)):
        raise EntradaInvalida("cabecalho_duplicado", "Cabeçalhos repetidos ou aliases ambíguos; tabela não interpretada.", local)
    return valores


def _csv(texto, resultado):
    # Inferência limitada ao cabeçalho, para linhas malformadas não mudarem o dialeto.
    try:
        dialeto = csv.Sniffer().sniff(texto.splitlines()[0], delimiters=",;\t")
        separador = dialeto.delimiter
    except (csv.Error, IndexError):
        separador = ","
    leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=separador, strict=True)
    try:
        cabecalho = _cabecalho(next(leitor, []), resultado, ["linha", 1])
        anterior = leitor.line_num
        for valores in leitor:
            inicio, fim = anterior + 1, leitor.line_num
            anterior = fim
            if not valores:
                continue
            if len(valores) != len(cabecalho):
                resultado.problema("quantidade_colunas", "Registro possui quantidade de células diferente do cabeçalho.", ["linha", inicio])
                continue
            origem_base = resultado.origem(f"Linhas físicas {inicio}–{fim}, campo não encontrado no cabeçalho.", linha=inicio)
            pares = [(nome, valor, resultado.origem(f"Linhas físicas {inicio}–{fim}, coluna {i} ({nome}).", linha=inicio), None)
                     for i, (nome, valor) in enumerate(zip(cabecalho, valores), 1)]
            resultado.registro(pares, origem_base)
    except csv.Error as exc:
        raise EntradaInvalida("csv_invalido", "CSV malformado; não é seguro presumir onde termina o registro.",
                              ["linha", max(leitor.line_num, 1)]) from exc


def _conferir_zip(conteudo, limites):
    try:
        with ZipFile(io.BytesIO(conteudo)) as arquivo:
            membros = arquivo.infolist()
            if len(membros) > limites.max_membros_zip or sum(m.file_size for m in membros) > limites.max_bytes_expandidos:
                raise EntradaInvalida("limite_zip", "XLSX excede limites de membros ou bytes expandidos.")
            if len({m.filename for m in membros}) != len(membros):
                raise EntradaInvalida("zip_ambiguo", "XLSX contém membros repetidos.")
            for membro in membros:
                if membro.flag_bits & 1 or membro.file_size > max(membro.compress_size, 1) * limites.max_razao_zip:
                    raise EntradaInvalida("zip_invalido", "XLSX criptografado ou com razão de compressão excessiva.")
                if membro.filename.lower().endswith((".xml", ".rels")):
                    xml = arquivo.read(membro)
                    # A proibição ocorre antes de openpyxl analisar qualquer XML.
                    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", xml, re.IGNORECASE) or b"\x00" in xml:
                        raise EntradaInvalida("xml_invalido", "XML com declaração de entidades ou codificação não suportada.")
    except EntradaInvalida:
        raise
    except Exception as exc:
        raise EntradaInvalida("xlsx_invalido", "XLSX não é um pacote ZIP íntegro suportado.") from exc


def _xlsx(conteudo, resultado):
    _conferir_zip(conteudo, resultado.limites)
    try:
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise EntradaInvalida("dependencia_indisponivel", "Instale as dependências DAT01 para ler XLSX.") from exc
    try:
        livro = load_workbook(io.BytesIO(conteudo), read_only=True, data_only=False, keep_links=False)
    except Exception as exc:
        raise EntradaInvalida("xlsx_invalido", "Não foi possível abrir a estrutura do XLSX.") from exc
    try:
        for aba in livro.worksheets:
            try:
                # Ignorar dimensões declaradas permite localizar dados com dimensões incorretas;
                # limites de iteração abaixo continuam obrigatórios.
                aba.reset_dimensions()
                linhas = aba.iter_rows()
                primeira = next(linhas, ())
                if any(c.data_type in {"f", "e"} for c in primeira):
                    raise EntradaInvalida("cabecalho_invalido", "Cabeçalho não pode conter fórmulas ou erros.", ["aba", aba.title])
                cabecalho = _cabecalho([c.value for c in primeira], resultado, ["aba", aba.title, "linha", 1])
                for numero, celulas in enumerate(linhas, 2):
                    if numero > resultado.limites.max_registros + 1:
                        raise EntradaInvalida("limite_linhas", "Aba excede limite de linhas físicas.", ["aba", aba.title])
                    if all(c.value is None for c in celulas):
                        continue
                    if len(celulas) > len(cabecalho):
                        resultado.problema("quantidade_colunas", "Registro possui células fora do cabeçalho.", ["aba", aba.title, "linha", numero])
                        continue
                    pares = []
                    for indice, nome in enumerate(cabecalho, 1):
                        celula = f"{get_column_letter(indice)}{numero}"
                        origem = resultado.origem(f"Aba {aba.title}, célula {celula} ({nome}).",
                                                  linha=numero, planilha=aba.title, celula=celula)
                        c = celulas[indice - 1] if indice <= len(celulas) else None
                        problema = {"f": "formula_nao_avaliada", "e": "erro_celula"}.get(c.data_type) if c else None
                        pares.append((nome, c.value if c else None, origem, problema))
                    faixa = f"A1:{get_column_letter(len(cabecalho))}1"
                    resultado.registro(pares, resultado.origem(f"Aba {aba.title}, cabeçalho {faixa}; campo ausente.",
                                                               planilha=aba.title, celula=faixa))
            except EntradaInvalida as exc:
                resultado.problema(exc.tipo, exc.mensagem, exc.local)
                if exc.tipo in {"limite_registros", "limite_campos"}:
                    break
            except Exception:
                resultado.problema("aba_invalida", "Não foi possível ler a aba; demais abas continuam.", ["aba", aba.title])
    finally:
        livro.close()


def _conferir_bytes(conteudo, anexo, limites):
    if len(conteudo) > limites.max_bytes:
        raise EntradaInvalida("limite_arquivo", "Entrada excede o limite de bytes.")
    if len(conteudo) != anexo.tamanho_bytes or hashlib.sha256(conteudo).hexdigest() != anexo.sha256:
        raise EntradaInvalida("integridade_divergente", "Tamanho ou SHA-256 diverge do anexo autorizado; leitura recusada.")


def extrair_entrada(caminho: Path, anexo: AnexoV1, *, limites: LimitesLeitura | None = None) -> ExtracaoV1:
    """Lê um arquivo já autorizado pelo chamador; verifica os bytes contra AnexoV1.

    Caminho é local de armazenamento, nunca derivado de nome_original. Não escreve
    arquivos e não substitui autenticação/isolamento da API06 (#8).
    """
    limites = limites or LimitesLeitura()
    resultado = _Resultado(anexo, limites)
    try:
        if anexo.formato not in {FormatoEntrada.TEXTO, FormatoEntrada.JSON, FormatoEntrada.CSV, FormatoEntrada.XLSX}:
            raise EntradaInvalida("formato_nao_suportado", "DAT01 aceita texto, JSON, CSV e XLSX.")
        with Path(caminho).open("rb") as arquivo:
            conteudo = arquivo.read(limites.max_bytes + 1)
        _conferir_bytes(conteudo, anexo, limites)
        if anexo.formato == FormatoEntrada.XLSX:
            _xlsx(conteudo, resultado)
        else:
            leitores = {FormatoEntrada.TEXTO: _texto, FormatoEntrada.JSON: _json, FormatoEntrada.CSV: _csv}
            leitores[anexo.formato](_decodificar(conteudo), resultado)
    except EntradaInvalida as exc:
        resultado.problema(exc.tipo, exc.mensagem, exc.local)
    except OSError:
        resultado.problema("arquivo_indisponivel", "Não foi possível ler o arquivo autorizado.")
    return resultado.finalizar()


def extrair_texto_digitado(texto: str, anexo: AnexoV1, *, limites: LimitesLeitura | None = None) -> ExtracaoV1:
    """Mesmo contrato; metadados devem corresponder exatamente ao texto em UTF-8."""
    limites = limites or LimitesLeitura()
    resultado = _Resultado(anexo, limites)
    try:
        if anexo.formato != FormatoEntrada.TEXTO:
            raise EntradaInvalida("formato_divergente", "Texto digitado exige anexo de formato texto.")
        conteudo = texto.encode("utf-8")
        _conferir_bytes(conteudo, anexo, limites)
        _texto(_decodificar(conteudo), resultado)
    except EntradaInvalida as exc:
        resultado.problema(exc.tipo, exc.mensagem, exc.local)
    except UnicodeError:
        resultado.problema("codificacao_invalida", "Texto digitado não pode ser codificado em UTF-8.")
    return resultado.finalizar()


def extrair_lote(entradas: Iterable[tuple[Path, AnexoV1]], *, limites: LimitesLeitura | None = None) -> list[ExtracaoV1]:
    """Uma falha de leitura não interrompe os próximos anexos autorizados."""
    return [extrair_entrada(caminho, anexo, limites=limites) for caminho, anexo in entradas]
