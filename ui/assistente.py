"""UI04 (#21): regras do Assistente virtual, sem dependencia do Streamlit.

Finalidades da conversa:
- orientacao geral: resposta do RAG (#16, via workflow n8n #18) no contrato RespostaRAGV1,
  sem nenhum dado pessoal;
- editais: consulta pública ao portal oficial da SEDUC-MT, com origem própria;
- consulta de protocolo: dados da conta, que no fluxo real so a API devolve depois de
  autorizar o titular no servidor (#8), limitados ao que ja foi liberado.

A consulta de protocolo usa o acompanhamento da UI03 na sessão autenticada. A orientação
geral consulta o acervo pelo n8n. O modo local usa os casos fictícios da QA01 (QA-C12 a QA-C15).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Literal, MutableMapping, Protocol
import unicodedata

from app.contracts.v1 import FonteV1, RespostaRAGV1
from app.contracts.v1.enums import ANO_LETIVO_ATIVO, Categoria, Situacao
from app.contracts.v1.portal_seduc import RespostaPortalSeducV1
from app.contracts.v1.rag_publico import validar_rag
from ui import acompanhamento as acp
from ui.conexao import ClienteAPI
from ui.referencias_seduc import ReferenciaSeduc
from ui.solicitacao import ROTULO_CATEGORIA

FICTICIO = "DADO FICTÍCIO — SEM VALIDADE."

Tipo = Literal["orientacao", "editais", "protocolo", "esclarecimento", "fora_do_escopo", "falha"]

ROTULO_TIPO = {
    "orientacao": "Orientação geral",
    "editais": "Editais da SEDUC-MT",
    "protocolo": "Consulta de protocolo · dados da sua conta",
    "esclarecimento": "Pedido de esclarecimento",
    "fora_do_escopo": "Fora do escopo",
    "falha": "Sem resposta",
}
ROTULO_RESULTADO = {
    "fundamentada": "com fonte",
    "sem_evidencia": "sem fonte autorizada",
    "conflito": "fontes em conflito",
}
# Mesmos rotulos da UI03, para que chat e Minhas solicitacoes digam a mesma coisa.
ROTULO_SITUACAO = acp.ROTULO_SITUACAO
ROTULO_PENDENCIA = acp.ROTULO_PENDENCIA
ORIENTACAO_PENDENCIA = acp.ORIENTACAO_PENDENCIA


def texto_seguro(valor: str) -> str:
    """Evita que o texto digitado altere a formatacao Markdown."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>~])", r"\\\1", valor)


@dataclass(frozen=True)
class ProtocoloResumo:
    """O que o cidadao pode ver de um protocolo pelo assistente."""

    protocolo: str
    referencia_qa: str | None
    servico: str
    situacao: Situacao
    pendencias: tuple[acp.PendenciaCidadao, ...]
    resposta_liberada: str | None


def resumir_protocolo(item: acp.ProtocoloCidadao, *, ficticio: bool = True) -> ProtocoloResumo:
    """Recorte do protocolo da UI03 para o chat: sem titular, anexos nem historico."""
    liberada = item.resposta_liberada
    return ProtocoloResumo(
        protocolo=item.protocolo, referencia_qa=acp.REFERENCIA_QA.get(item.protocolo) if ficticio else None,
        servico=ROTULO_CATEGORIA.get(item.solicitacao.categoria, str(item.solicitacao.categoria)),
        situacao=item.solicitacao.situacao, pendencias=tuple(item.pendencias),
        resposta_liberada=liberada.texto if liberada else None,
    )


@dataclass(frozen=True)
class Resposta:
    tipo: Tipo
    texto: str
    rag: RespostaRAGV1 | None = None
    protocolos: tuple[ProtocoloResumo, ...] = ()
    portal: RespostaPortalSeducV1 | None = None
    referencia: ReferenciaSeduc | None = None

    @property
    def fontes(self) -> list[FonteV1]:
        return list(self.rag.fontes) if self.rag else []

    @property
    def requer_revisao(self) -> bool:
        return bool(self.rag and self.rag.requer_revisao)

    @property
    def rotulo(self) -> str:
        if self.rag is not None:
            return f"{ROTULO_TIPO['orientacao']} · {ROTULO_RESULTADO[self.rag.resultado]}"
        return ROTULO_TIPO[self.tipo]


# --- Classificacao da pergunta ------------------------------------------------------------

PADRAO_PROTOCOLO = re.compile(r"\b(LAB-EDU-\d{4,}|QA-PROT-[A-Z])\b")
PADRAO_MARCADOR = re.compile(r"\bQA-(?!PROT-)[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
PALAVRAS_PROTOCOLO = re.compile(
    r"\b(protocolos?|andamento|minhas? (solicitac|pedid)\w*|meus? pedidos?|situacao do (meu )?pedido)"
)
ULTIMO_PROTOCOLO = re.compile(
    r"\b(?:ultim[oa]|mais recente)\s+(?:protocolo|pedido|solicitacao)\b"
    r"|\b(?:protocolo|pedido|solicitacao)\s+mais recente\b"
)
PALAVRAS_ESCOLARES = re.compile(
    r"\b(matricul|transferenc|rematricul|renovac|historico|certificad|declarac|escola|escolar|eja|"
    r"educacao especial|documento|ano letivo|vaga|estudante|aluno|serie|turma|secretaria)\w*"
)
PALAVRAS_EDITAIS = re.compile(r"\b(?:edital|editais|processos? seletivos?|chamamentos? publicos?)\b")
MENCAO_DE_EDITAL = re.compile(
    r"\b(?:segundo|conforme|de acordo com)\s+(?:(?:o|os|um)\s+)?(?:edital|editais|processos? seletivos?)\b"
)
# Expressoes especificas consomem a mencao a matricula antes da regra geral.
# Mencoes separadas a servicos diferentes pedem esclarecimento.
TERMOS_SERVICO = {
    Categoria.SED10: (
        r"(?:document\w*|papelada|papeis|comprovantes?)"
        r"(?:\s+(?!(?:e|ou|renov\w*|rematricul\w*)\b)\w+){0,7}\s+matricul\w*"
        r"|matricul\w*[,;]?\s+(?:quais?|que)\s+document\w*"
        r"|(?:confirmar|confirmacao)\s+(?:(?:a|da|de|minha|uma)\s+){0,2}(?:matricul\w*|vagas?)"
        r"|(?:prazo|periodo|calendario)\s+(?:de|da|para)\s+(?:fazer\s+a\s+)?matricul\w*"
        r"|(?:(?:prazo|periodo|calendario)\s+(?:de|da|para)|ate quando posso)\s+"
        r"(?:solicitar|pedir|reservar)\s+(?:(?:a|uma)\s+)?vagas?"
    ),
    Categoria.SED03: r"rematricul\w*|renov\w*\s+(?:(?:a|da|de|minha|uma)\s+){0,2}matricul\w*",
    Categoria.SED06: r"declarac\w*\s+(?:escolar|(?:de|da)\s+(?:matricul\w*|frequencia|escolaridade|conclusao))",
    Categoria.SED08: r"(?:matricul\w*\s+(?:na|no|em|para a)\s+)?(?:eja|supletivo|educacao de jovens e adultos)",
    Categoria.SED02: (r"transferenc\w*|(?:mudar|mudo|trocar|troco)\s+(?:(?:meu filho|minha filha)\s+)?de\s+escola"
                      r"|transferir(?:\s+\w+){0,6}\s+escola"),
    Categoria.SED04: (r"historico\s+(?:escolar|de notas|de estudos|da escola)|(?:meu|seu)\s+historico"
                      r"|(?:tirar|pedir|peco|solicitar|pegar)\s+(?:o\s+)?historico"),
    Categoria.SED05: r"certificados?\s+de\s+(?:conclusao|ensino medio|ensino fundamental)|diplomas?",
    Categoria.SED07: (
        r"localizar\s+(?:(?:a|uma|as)\s+)?escolas?|escolas?\s+mais proximas?"
        r"|onde fica\s+(?:a|uma)\s+escola|endereco da escola|escolas?\s+(?:estaduais?\s+)?perto"
    ),
    Categoria.SED09: r"educacao especial|aee|atendimento educacional especializado|paede|(?:aluno|estudante) com deficiencia",
    Categoria.SED01: (
        r"matricul\w*|lista de espera|inscricao escolar|(?:pedir|solicitar|conseguir|quero)\s+(?:uma\s+)?vagas?"
    ),
}
PADRAO_SERVICO = re.compile(
    r"\b(?:" + "|".join(
        rf"(?P<{servico.value}>sed\s*{servico.value[3:]}|{termos})" for servico, termos in TERMOS_SERVICO.items()
    ) + r")\b"
)


def normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sem_acento.lower().split())


@dataclass(frozen=True)
class Classificacao:
    tipo: Literal["orientacao", "editais", "protocolo", "ambigua", "fora_do_escopo"]
    protocolos: tuple[str, ...] = ()
    marcadores: tuple[str, ...] = ()
    anos: tuple[int, ...] = ()
    motivo: str = ""
    categoria: Categoria | None = None
    ultimo_protocolo: bool = False


def classificar(pergunta: str) -> Classificacao:
    maiusculas = pergunta.upper()
    normal = normalizar(pergunta)
    protocolos = tuple(dict.fromkeys(PADRAO_PROTOCOLO.findall(maiusculas)))
    marcadores = tuple(dict.fromkeys(PADRAO_MARCADOR.findall(maiusculas)))
    anos = tuple(sorted({int(ano) for ano in re.findall(r"\b(20\d\d)\b", pergunta)}))
    ultimo_protocolo = not protocolos and bool(ULTIMO_PROTOCOLO.search(normal))
    pede_protocolo = bool(protocolos or ultimo_protocolo or PALAVRAS_PROTOCOLO.search(normal))
    pede_editais = bool(PALAVRAS_EDITAIS.search(MENCAO_DE_EDITAL.sub(" ", normal)))
    escolar = bool(PALAVRAS_ESCOLARES.search(normal))

    if pede_protocolo and (marcadores or pede_editais):
        return Classificacao("ambigua", protocolos, marcadores, anos, "mistura")
    if pede_protocolo:
        return Classificacao("protocolo", protocolos, anos=anos, ultimo_protocolo=ultimo_protocolo)
    if pede_editais and not marcadores:
        return Classificacao("editais", anos=anos)
    if len(marcadores) > 1 or len(anos) > 1:
        return Classificacao("ambigua", marcadores=marcadores, anos=anos, motivo="varios")
    servicos = {Categoria(termo.lastgroup) for termo in PADRAO_SERVICO.finditer(normal)}
    if len(servicos) > 1:
        return Classificacao("ambigua", marcadores=marcadores, anos=anos, motivo="servicos")
    categoria = next(iter(servicos), None)
    if marcadores:
        return Classificacao("orientacao", marcadores=marcadores, anos=anos, categoria=categoria)
    if len(re.findall(r"\w+", normal)) < 3:
        return Classificacao("ambigua", anos=anos, motivo="curta")
    if categoria is not None:
        return Classificacao("orientacao", anos=anos, categoria=categoria)
    if escolar:
        return Classificacao("ambigua", anos=anos, motivo="servico")
    return Classificacao("fora_do_escopo")


TEXTO_ESCLARECIMENTO = {
    "mistura": "Sua mensagem mistura uma orientação geral com a consulta de um protocolo. "
               "Envie uma pergunta de cada vez: a orientação geral não usa dados da sua conta.",
    "varios": "Sua pergunta cita mais de um assunto ou mais de um ano letivo. "
              "Pergunte sobre um assunto e um ano de cada vez.",
    "curta": "Não entendi o que você precisa. Descreva a dúvida com mais detalhes, "
             "por exemplo: o serviço, o documento e o ano letivo.",
    "servico": "Conte o que você precisa fazer. Por exemplo, pergunte quais documentos levar para a matrícula "
               "ou como pedir seu histórico escolar.",
    "servicos": "Sua pergunta traz mais de um assunto. Pergunte sobre um de cada vez.",
}
TEXTO_FORA_DO_ESCOPO = (
    "Sou um assistente virtual sobre serviços escolares da rede estadual, como matrícula, "
    "transferência, documentos e declarações. Não consigo ajudar com esse assunto."
)


def responder_classificacao(classificacao: Classificacao, *, simulacao: bool = False) -> Resposta | None:
    """Respostas que nao dependem do RAG nem da conta."""
    if classificacao.tipo == "ambigua":
        return Resposta("esclarecimento", TEXTO_ESCLARECIMENTO[classificacao.motivo])
    if classificacao.tipo == "fora_do_escopo":
        return Resposta("fora_do_escopo", TEXTO_FORA_DO_ESCOPO)
    if classificacao.tipo == "editais" and simulacao:
        return Resposta("esclarecimento", "Entre com uma conta de cidadão para consultar o portal da SEDUC-MT.")
    if classificacao.tipo == "orientacao" and classificacao.categoria is None and not simulacao:
        return Resposta("esclarecimento", TEXTO_ESCLARECIMENTO["servico"])
    return None


# --- Integracao ---------------------------------------------------------------------------

class AssistenteIndisponivel(Exception):
    """A operação precisa de uma sessão ou do recorte da orientação."""


class Assistente(Protocol):
    def orientar(self, pergunta: str, classificacao: Classificacao) -> RespostaRAGV1:
        """Consulta geral com o serviço da pergunta e sem dados de protocolo."""

    def consultar_editais(self, pergunta: str) -> RespostaPortalSeducV1:
        """Consulta publicações externas ao acervo cadastrado."""

    def consultar_protocolos(
        self, usuario_id: str, protocolos: tuple[str, ...], *, ultimo: bool = False,
    ) -> list[ProtocoloResumo]:
        """Somente protocolos que o servidor autorizar para o usuario, com dados liberados."""


class AssistentePendente:
    """Informa que o cidadão precisa de uma sessão autenticada."""

    def __init__(self, cliente: ClienteAPI):
        self.cliente = cliente

    def orientar(self, pergunta: str, classificacao: Classificacao) -> RespostaRAGV1:
        self.cliente.estado()
        raise AssistenteIndisponivel("Entre com uma sessão válida de cidadão para pedir orientação geral.")

    def consultar_editais(self, pergunta: str) -> RespostaPortalSeducV1:
        raise AssistenteIndisponivel("Entre com uma sessão válida de cidadão para consultar os editais.")

    def consultar_protocolos(
        self, usuario_id: str, protocolos: tuple[str, ...], *, ultimo: bool = False,
    ) -> list[ProtocoloResumo]:
        self.cliente.estado()
        raise AssistenteIndisponivel("Entre com uma sessão válida de cidadão para consultar seus protocolos.")


class AssistenteAPI(AssistentePendente):
    def __init__(self, cliente: ClienteAPI, consulta: acp.ConsultaAPI):
        super().__init__(cliente)
        self._consulta = consulta

    def orientar(self, pergunta: str, classificacao: Classificacao) -> RespostaRAGV1:
        categoria = classificacao.categoria
        if categoria is None:
            raise AssistenteIndisponivel(TEXTO_ESCLARECIMENTO["servico"])
        ano = classificacao.anos[0] if classificacao.anos else ANO_LETIVO_ATIVO
        dados = self.cliente.enviar_json(
            "/api/v1/assistente/orientacoes",
            {"pergunta": pergunta, "categoria": categoria, "ano_letivo": ano},
            token=self._consulta.sessao.token, status_esperado=200,
        )
        return validar_rag(dados)

    def consultar_editais(self, pergunta: str) -> RespostaPortalSeducV1:
        dados = self.cliente.enviar_json(
            "/api/v1/assistente/editais", {"pergunta": pergunta},
            token=self._consulta.sessao.token, status_esperado=200,
        )
        return RespostaPortalSeducV1.model_validate(dados)

    def consultar_protocolos(
        self, usuario_id: str, protocolos: tuple[str, ...], *, ultimo: bool = False,
    ) -> list[ProtocoloResumo]:
        pedidos = acp.do_cidadao(self._consulta.listar(usuario_id), usuario_id)
        if ultimo and pedidos and not protocolos:
            protocolos = (mais_recente(pedidos).protocolo,)
        if not protocolos:
            return [resumir_protocolo(item, ficticio=False) for item in pedidos]
        detalhes = []
        for item in pedidos:
            if item.protocolo in protocolos:
                try:
                    confirmado = self._consulta.detalhar(item.protocolo, usuario_id)
                except acp.AcessoNegado:
                    # A permissão pode mudar entre a listagem e a consulta.
                    continue
                detalhes.append(resumir_protocolo(confirmado, ficticio=False))
        return detalhes


def montar_resposta_rag(rag: RespostaRAGV1, referencia: ReferenciaSeduc | None = None) -> Resposta:
    return Resposta("orientacao", rag.texto, rag=rag, referencia=referencia)


def montar_resposta_editais(portal: RespostaPortalSeducV1) -> Resposta:
    if portal.consultado_em is None:
        texto = "O portal de editais da SEDUC-MT está indisponível neste momento."
    elif not portal.publicacoes:
        texto = "Nenhuma publicação correspondente à pergunta na listagem consultada."
    else:
        texto = "Confira as publicações encontradas. Prazos e requisitos constam nos documentos oficiais."
    return Resposta("editais", texto, portal=portal)


def mais_recente(itens: list[acp.ProtocoloCidadao]) -> acp.ProtocoloCidadao:
    return max(itens, key=lambda item: (item.solicitacao.criada_em, int(item.protocolo.rsplit("-", 1)[-1])))


def montar_resposta_protocolos(
    itens: list[ProtocoloResumo], pedidos: tuple[str, ...], *, ultimo: bool = False,
) -> Resposta:
    encontrados = {item.protocolo for item in itens} | {item.referencia_qa for item in itens}
    faltantes = [pedido for pedido in pedidos if pedido not in encontrados]
    if pedidos:
        itens = [item for item in itens if item.protocolo in pedidos or item.referencia_qa in pedidos]
    partes = []
    if faltantes:
        # A negativa nao revela se o protocolo existe para outra pessoa.
        partes.append("Não encontrei entre as suas solicitações: " + ", ".join(faltantes) + ".")
    if itens and ultimo:
        partes.append("Situação da sua solicitação mais recente:")
    elif itens:
        partes.append("Situação das suas solicitações:" if len(itens) > 1 or not pedidos else "Situação da solicitação:")
    elif not faltantes:
        partes.append("Você ainda não tem solicitações registradas. Para abrir uma, use Nova solicitação.")
    return Resposta("protocolo", " ".join(partes), protocolos=tuple(itens))


# --- Simulacao local com a QA01 -----------------------------------------------------------

def fonte_qa(numero: str, ano: int, estado: str = "APROVADO") -> FonteV1:
    return FonteV1(
        id=f"QA-FONTE-{numero}", titulo=f"Fonte sintética QA01 {numero} — {FICTICIO}", versao="qa01-0.1",
        localizador="trecho 1", url=None, data_acesso="2026-12-11", ano_letivo=ano, estado=estado,
    )


# Acervo isolado de cada caso (tests/qa01/dados/fontes_simuladas.json). QA-FONTE-04 esta
# excluida e QA-FONTE-03 e historica: nenhuma das duas fundamenta respostas.
CENARIOS = {
    "QA-C13": "QA-C13 · QA-FONTE-01 autorizada (QA-FONTE-04 excluída)",
    "QA-C14": "QA-C14 · QA-FONTE-01 e QA-FONTE-02 autorizadas, mesma precedência",
}

class SimulacaoAssistente:
    """Imita o RAG e a consulta autorizada com os dados ficticios da QA01. Nada e enviado.

    A orientacao usa apenas o acervo simulado; a consulta de protocolo le a simulacao da UI03
    recebida em `consulta` (a da sessao, na tela), sem copiar os casos.
    """

    def __init__(self, cenario: str = "QA-C13", consulta: acp.ConsultaProtocolos | None = None):
        self.cenario = cenario
        self._consulta = consulta if consulta is not None else acp.SimulacaoLocal()

    def consultar_editais(self, pergunta: str) -> RespostaPortalSeducV1:
        raise AssistenteIndisponivel("A consulta ao portal está disponível com uma conta de cidadão.")

    def orientar(self, pergunta: str, classificacao: Classificacao) -> RespostaRAGV1:
        marcadores = set(classificacao.marcadores)
        anos = set(classificacao.anos)
        if marcadores == {"QA-COR"} and anos <= {ANO_LETIVO_ATIVO}:
            if self.cenario == "QA-C14":
                return RespostaRAGV1(
                    resultado="conflito", ano_letivo=ANO_LETIVO_ATIVO, requer_revisao=True,
                    fontes=[fonte_qa("01", 2027), fonte_qa("02", 2027)],
                    texto=f"{FICTICIO} Duas fontes autorizadas do ciclo 2027 indicam valores diferentes para "
                          "QA-COR (ALFA e BETA). Não há conclusão automática: a dúvida precisa de análise humana, "
                          "com as duas referências.",
                )
            return RespostaRAGV1(
                resultado="fundamentada", ano_letivo=ANO_LETIVO_ATIVO, requer_revisao=False,
                fontes=[fonte_qa("01", 2027)],
                texto=f"{FICTICIO} No cenário QA01, o marcador QA-COR é ALFA no ciclo 2027.",
            )
        if anos and anos != {ANO_LETIVO_ATIVO}:
            return RespostaRAGV1(
                resultado="sem_evidencia", ano_letivo=None, fontes=[], requer_revisao=True,
                texto="Este assistente orienta somente sobre o ano letivo de 2027, o único ciclo ativo. "
                      "Fontes de outros anos são históricas e não fundamentam respostas. "
                      "A dúvida precisa de análise humana.",
            )
        # QA-SEM-FONTE, QA-EXCLUIDO (fonte excluida fica fora da recuperacao) e demais perguntas.
        return RespostaRAGV1(
            resultado="sem_evidencia", ano_letivo=ANO_LETIVO_ATIVO if anos else None, fontes=[],
            requer_revisao=True,
            texto="Não encontrei fonte autorizada para responder com segurança. "
                  "A dúvida precisa de análise humana, sem resposta automática.",
        )

    def consultar_protocolos(
        self, usuario_id: str, protocolos: tuple[str, ...], *, ultimo: bool = False,
    ) -> list[ProtocoloResumo]:
        # do_cidadao e defesa adicional: descarta o que nao for do usuario, mesmo que chegue.
        pedidos = acp.do_cidadao(self._consulta.listar(usuario_id), usuario_id)
        if ultimo and pedidos and not protocolos:
            pedidos = [mais_recente(pedidos)]
        return [resumir_protocolo(item) for item in pedidos]


def criar_assistente(
    config, usuario, cliente: ClienteAPI, cenario: str = "QA-C13", estado: MutableMapping | None = None,
) -> Assistente:
    """Seleciona o cenário local ou a consulta dos protocolos da conta autenticada."""
    consulta = acp.criar_consulta(config, usuario, estado) if estado is not None else None
    if usuario.origem == "demo" and config.perfis_demo and config.app_env == "local":
        return SimulacaoAssistente(cenario, consulta)
    if isinstance(consulta, acp.ConsultaAPI):
        return AssistenteAPI(cliente, consulta)
    return AssistentePendente(cliente)


# --- Historico por cidadao ----------------------------------------------------------------

CHAVE_HISTORICO = "chat_historico"


@dataclass(frozen=True)
class Mensagem:
    papel: Literal["user", "assistant"]
    texto: str
    resposta: Resposta | None = None
    simulacao: bool = False


@dataclass
class Historicos:
    por_usuario: dict[str, list[Mensagem]] = field(default_factory=dict)


def historico(estado: MutableMapping, usuario_id: str) -> list[Mensagem]:
    """Historico da conversa do usuario da sessao; nunca o de outra pessoa."""
    historicos = estado.get(CHAVE_HISTORICO)
    if not isinstance(historicos, Historicos):
        historicos = estado[CHAVE_HISTORICO] = Historicos()
    return historicos.por_usuario.setdefault(usuario_id, [])
