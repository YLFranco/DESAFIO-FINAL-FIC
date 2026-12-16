"""UI02: regras da tela Nova solicitacao, sem dependencia do Streamlit.

A conferencia de arquivos aqui e preliminar: evita envios obviamente invalidos e
indica qual arquivo falhou. A validacao definitiva, a persistencia e o protocolo
pertencem a API.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import io
import json
from pathlib import PurePath
import re
from typing import Protocol
from uuid import uuid4
import zipfile

from pydantic import SecretStr, ValidationError

from app.contracts.v1 import AnexoV1, SolicitacaoCriarV1, SolicitacaoV1
from app.contracts.v1.enums import Categoria, FormatoEntrada, Vinculo
from ui.conexao import ClienteAPI, FalhaConexao

# Limite acordado no prototipo (prototipo/app.js, etapa Documentos): 10 MB por arquivo.
LIMITE_MB = 10
LIMITE_BYTES = LIMITE_MB * 1024 * 1024
# D05: 2027 e o unico ciclo ativo no MVP.
ANO_LETIVO_ATIVO = 2027
CATEGORIAS_COM_ANO = {Categoria.SED01, Categoria.SED02, Categoria.SED03, Categoria.SED10}

ROTULO_CATEGORIA = {
    Categoria.SED10: "SED10 · Documentação para matrícula",
    Categoria.SED01: "SED01 · Matrícula escolar",
    Categoria.SED02: "SED02 · Transferência escolar",
    Categoria.SED03: "SED03 · Renovação de matrícula",
    Categoria.SED04: "SED04 · Histórico escolar",
    Categoria.SED05: "SED05 · Certificado de conclusão",
    Categoria.SED06: "SED06 · Declaração escolar",
    Categoria.SED07: "SED07 · Localização de escolas",
    Categoria.SED08: "SED08 · EJA",
    Categoria.SED09: "SED09 · Educação Especial",
    Categoria.NAO_CLASSIFICADA: "Não sei classificar o meu pedido",
}

ROTULO_VINCULO = {
    Vinculo.RESPONSAVEL_LEGAL: "Sou responsável legal pelo estudante",
    Vinculo.ESTUDANTE_MAIOR: "Sou o próprio estudante, maior de idade",
    Vinculo.REPRESENTANTE: "Sou representante autorizado",
}

ROTULO_FORMATO = {
    FormatoEntrada.TEXTO: "Texto digitado",
    FormatoEntrada.AUDIO: "Áudio",
    FormatoEntrada.PDF_TEXTUAL: "PDF textual",
    FormatoEntrada.PDF_DIGITALIZADO: "PDF digitalizado",
    FormatoEntrada.DOCX: "DOCX",
    FormatoEntrada.JSON: "JSON",
    FormatoEntrada.XLSX: "XLSX",
    FormatoEntrada.CSV: "CSV",
}

# Extensao -> (formato, tipo MIME). O PDF tem o formato escolhido pela pessoa.
EXTENSOES = {
    "wav": (FormatoEntrada.AUDIO, "audio/wav"),
    "mp3": (FormatoEntrada.AUDIO, "audio/mpeg"),
    "m4a": (FormatoEntrada.AUDIO, "audio/mp4"),
    "pdf": (None, "application/pdf"),
    "docx": (FormatoEntrada.DOCX, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "json": (FormatoEntrada.JSON, "application/json"),
    "xlsx": (FormatoEntrada.XLSX, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "csv": (FormatoEntrada.CSV, "text/csv"),
}
FORMATOS_PDF = (FormatoEntrada.PDF_TEXTUAL, FormatoEntrada.PDF_DIGITALIZADO)

FORMATOS_ACEITOS = (
    ("Texto digitado", "campo Descreva o seu pedido"),
    ("Áudio", ".wav, .mp3, .m4a"),
    ("PDF textual", ".pdf com texto selecionável"),
    ("PDF digitalizado", ".pdf de imagem ou foto do documento"),
    ("DOCX", ".docx"),
    ("JSON", ".json, em UTF-8"),
    ("XLSX", ".xlsx"),
    ("CSV", ".csv, em UTF-8"),
)


@dataclass(frozen=True)
class AnexoPreparado:
    nome: str
    extensao: str
    tipo_mime: str
    tamanho_bytes: int
    sha256: str
    conteudo: bytes = field(repr=False, compare=False)

    @property
    def exige_tipo_pdf(self) -> bool:
        return self.extensao == "pdf"

    def formato(self, tipo_pdf: FormatoEntrada | None = None) -> FormatoEntrada | None:
        if self.exige_tipo_pdf:
            return tipo_pdf if tipo_pdf in FORMATOS_PDF else None
        return EXTENSOES[self.extensao][0]


@dataclass(frozen=True)
class ArquivoRecusado:
    nome: str
    motivo: str

    def mensagem(self) -> str:
        return f"O arquivo «{texto_seguro(self.nome)}» não foi aceito: {self.motivo}"


@dataclass(frozen=True)
class AnexoEnvio:
    """Anexo pronto para a API: metadados equivalentes ao AnexoV1 e os bytes originais."""

    nome_original: str
    formato: FormatoEntrada
    tipo_mime: str
    tamanho_bytes: int
    sha256: str
    conteudo: bytes = field(repr=False, compare=False)


def texto_seguro(valor: str) -> str:
    """Evita que nomes de arquivo alterem a formatacao Markdown da mensagem."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>~])", r"\\\1", valor)


def _conteudo_valido(extensao: str, conteudo: bytes) -> str | None:
    """Retorna o motivo da recusa ou None. Apenas conferencias estruturais leves."""
    if extensao == "pdf":
        if not conteudo.startswith(b"%PDF-"):
            return "o conteúdo não corresponde a um PDF."
        if b"%%EOF" not in conteudo[-1024:]:
            return "o PDF está incompleto ou corrompido."
    elif extensao == "wav":
        if conteudo[:4] != b"RIFF" or conteudo[8:12] != b"WAVE":
            return "o conteúdo não corresponde a um áudio WAV."
    elif extensao == "mp3":
        if not (conteudo.startswith(b"ID3") or (len(conteudo) > 1 and conteudo[0] == 0xFF and conteudo[1] & 0xE0 == 0xE0)):
            return "o conteúdo não corresponde a um áudio MP3."
    elif extensao == "m4a":
        if conteudo[4:8] != b"ftyp":
            return "o conteúdo não corresponde a um áudio M4A."
    elif extensao in {"docx", "xlsx"}:
        principal = "word/document.xml" if extensao == "docx" else "xl/workbook.xml"
        try:
            with zipfile.ZipFile(io.BytesIO(conteudo)) as pacote:
                nomes = set(pacote.namelist())
        except (zipfile.BadZipFile, ValueError, OSError):
            return f"o arquivo {extensao.upper()} está corrompido ou não pôde ser aberto."
        if "[Content_Types].xml" not in nomes or principal not in nomes:
            return f"o conteúdo não corresponde a um arquivo {extensao.upper()}."
    elif extensao in {"json", "csv"}:
        try:
            texto = conteudo.decode("utf-8-sig")
        except UnicodeDecodeError:
            return "o texto não está codificado em UTF-8."
        if "\x00" in texto:
            return "o conteúdo não corresponde a um arquivo de texto."
        if extensao == "json":
            try:
                json.loads(texto)
            except ValueError:
                return "o JSON está malformado."
        elif not any(linha.strip(" \t,;") for linha in texto.splitlines()):
            return "o CSV não contém registros."
    return None


def avaliar_arquivo(nome: str, conteudo: bytes) -> AnexoPreparado | ArquivoRecusado:
    nome = PurePath(nome.replace("\\", "/")).name or "arquivo sem nome"
    extensao = nome.rsplit(".", 1)[-1].lower() if "." in nome else ""
    if extensao not in EXTENSOES:
        return ArquivoRecusado(nome, "o formato não é aceito. Confira a lista de formatos aceitos.")
    if not conteudo:
        return ArquivoRecusado(nome, "o arquivo está vazio.")
    if len(conteudo) > LIMITE_BYTES:
        return ArquivoRecusado(nome, f"o arquivo ultrapassa o limite de {LIMITE_MB} MB.")
    try:
        motivo = _conteudo_valido(extensao, conteudo)
    except Exception:  # noqa: BLE001 - qualquer falha de leitura vira recusa compreensivel
        motivo = "o arquivo não pôde ser lido."
    if motivo:
        return ArquivoRecusado(nome, motivo)
    return AnexoPreparado(nome, extensao, EXTENSOES[extensao][1], len(conteudo), sha256(conteudo).hexdigest(), conteudo)


def nova_chave_idempotencia() -> str:
    # D12: a mesma chave e reenviada em repeticoes do mesmo pedido.
    return "UI-" + uuid4().hex


def montar_solicitacao(
    *, titular_id: str, solicitante_id: str, vinculo: Vinculo | None, mensagem: str,
    categoria: Categoria | None, ano_letivo: int | None, chave_idempotencia: str,
) -> tuple[SolicitacaoCriarV1 | None, list[str]]:
    """Valida os campos com o contrato da #2 e devolve mensagens por campo."""
    erros = []
    if categoria is None:
        erros.append("Escolha o serviço.")
    if categoria in CATEGORIAS_COM_ANO and ano_letivo is None:
        erros.append("Informe o ano letivo; ele é obrigatório para este serviço.")
    if vinculo is None:
        erros.append("Informe o seu vínculo com o estudante.")
    if not titular_id.strip():
        erros.append("Informe o código do estudante.")
    elif len(titular_id.strip()) > 128:
        erros.append("O código do estudante pode ter no máximo 128 caracteres.")
    if not mensagem.strip():
        erros.append("Descreva o seu pedido.")
    if erros:
        return None, erros
    try:
        return SolicitacaoCriarV1(
            titular_id=titular_id, solicitante_id=solicitante_id, vinculo=vinculo, mensagem=mensagem,
            categoria=categoria, ano_letivo=ano_letivo, chave_idempotencia=chave_idempotencia,
        ), []
    except ValidationError:
        return None, ["Os dados não atendem ao contrato da solicitação. Revise os campos e tente novamente."]


def preparar_anexos(
    itens: list[tuple[AnexoPreparado, FormatoEntrada | None]],
) -> tuple[list[AnexoEnvio], list[str]]:
    """Recebe cada anexo aceito com o tipo de PDF escolhido (None quando nao se aplica)."""
    anexos, erros = [], []
    for item, tipo_pdf in itens:
        formato = item.formato(tipo_pdf)
        if formato is None:
            erros.append(f"Indique se o PDF «{texto_seguro(item.nome)}» é textual ou digitalizado.")
            continue
        anexos.append(AnexoEnvio(item.nome, formato, item.tipo_mime, item.tamanho_bytes, item.sha256, item.conteudo))
    return anexos, erros


class RegistroIndisponivel(Exception):
    """A sessao de demonstracao pode somente preparar a previa."""


IdentidadeAnexo = tuple[str, FormatoEntrada, str]


def identidade_anexo(item: AnexoEnvio | AnexoV1) -> IdentidadeAnexo:
    return item.nome_original, item.formato, item.sha256


@dataclass(frozen=True)
class ProgressoRegistro:
    solicitacao: SolicitacaoV1
    recebidos: tuple[AnexoV1, ...] = ()
    pendentes: tuple[IdentidadeAnexo, ...] = ()
    dispensados: tuple[IdentidadeAnexo, ...] = ()

    def removidos(self, anexos: list[AnexoEnvio]) -> tuple[IdentidadeAnexo, ...]:
        selecionados = {identidade_anexo(anexo) for anexo in anexos}
        return tuple(chave for chave in self.pendentes if chave not in selecionados)


class FalhaEnvioAnexo(Exception):
    """O pedido foi registrado, mas a API ainda nao confirmou um arquivo."""

    def __init__(self, progresso: ProgressoRegistro, anexo: AnexoEnvio, erro: FalhaConexao):
        super().__init__(f"Envio de «{texto_seguro(anexo.nome_original)}» sem confirmação. {erro.texto()}")
        self.progresso = progresso


class RegistroSolicitacoes(Protocol):
    def registrar(
        self, solicitacao: SolicitacaoCriarV1, anexos: list[AnexoEnvio], *,
        anterior: ProgressoRegistro | None = None, confirmar_remocao: bool = False,
    ) -> ProgressoRegistro:
        """Persiste o pedido e os arquivos e devolve as confirmações da API."""


class RegistroDemo:
    """A previa local nao grava solicitacao nem originais."""

    def registrar(
        self, solicitacao: SolicitacaoCriarV1, anexos: list[AnexoEnvio], *,
        anterior: ProgressoRegistro | None = None, confirmar_remocao: bool = False,
    ) -> ProgressoRegistro:
        raise RegistroIndisponivel("Perfil fictício de demonstração. Nenhum dado foi enviado à API.")


class RegistroAPI:
    def __init__(self, cliente: ClienteAPI, token: SecretStr):
        self.cliente = cliente
        self.token = token

    def registrar(
        self, solicitacao: SolicitacaoCriarV1, anexos: list[AnexoEnvio], *,
        anterior: ProgressoRegistro | None = None, confirmar_remocao: bool = False,
    ) -> ProgressoRegistro:
        if anterior is None:
            resposta = self.cliente.enviar_json(
                "/api/v1/solicitacoes", solicitacao.model_dump(mode="json"), token=self.token, status_esperado=200,
            )
            anterior = ProgressoRegistro(confirmar_registro(solicitacao, resposta))
        confirmada = confirmar_registro(solicitacao, anterior.solicitacao)
        removidos = anterior.removidos(anexos)
        if removidos and not confirmar_remocao:
            raise ValueError("Confirme a nova seleção para finalizar sem reenviar os arquivos removidos.")
        recebidos = {identidade_anexo(item): item for item in anterior.recebidos}
        selecionados = {identidade_anexo(anexo): anexo for anexo in anexos}
        pendentes = {chave: anexo for chave, anexo in selecionados.items() if chave not in recebidos}
        dispensados = tuple(dict.fromkeys(
            chave for chave in (*anterior.dispensados, *removidos) if chave not in selecionados
        ))
        for chave, anexo in list(pendentes.items()):
            try:
                recebidos[chave] = self.cliente.enviar_anexo(confirmada.protocolo, anexo, token=self.token)
            except FalhaConexao as erro:
                progresso = ProgressoRegistro(confirmada, tuple(recebidos.values()), tuple(pendentes), dispensados)
                raise FalhaEnvioAnexo(progresso, anexo, erro) from None
            del pendentes[chave]
        return ProgressoRegistro(confirmada, tuple(recebidos.values()), dispensados=dispensados)


def criar_registro(config, cliente: ClienteAPI, *, token: SecretStr | None = None) -> RegistroSolicitacoes:
    return RegistroDemo() if token is None else RegistroAPI(cliente, token)


def confirmar_registro(enviada: SolicitacaoCriarV1, resposta: object) -> SolicitacaoV1:
    """Aceita somente a resposta da API que corresponde ao pedido enviado."""
    confirmada = resposta if isinstance(resposta, SolicitacaoV1) else SolicitacaoV1.model_validate(resposta)
    dados_enviados = enviada.model_dump()
    dados_confirmados = confirmada.model_dump(include=set(dados_enviados))
    if dados_confirmados != dados_enviados:
        raise ValueError("A resposta da API não corresponde à solicitação enviada.")
    return confirmada
