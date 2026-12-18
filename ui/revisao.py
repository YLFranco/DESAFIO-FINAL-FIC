"""UI05 (#22): fila de revisao individual, sem dependencia do Streamlit.

Mesmo padrao do app_revisor.py da Aula 06 de Agentes: este modulo nao sabe que
existe uma tela. Ele guarda as versoes da minuta, aplica a edicao e as decisoes
e devolve objetos validados pelos contratos da #2 (MinutaIndividualV1,
RevisaoIndividualV1, RespostaPublicaV1). A tela apenas desenha o resultado.

A sessão autenticada consulta e registra as versões pela API07. O modo
local usa o caso fictício QA-C17 em memória da sessão.
"""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
from typing import MutableMapping, Protocol, Self
from urllib.parse import quote

from pydantic import model_validator

from app.contracts.v1 import (
    AnexoV1, ExtracaoV1, MinutaIndividualV1, RespostaPublicaV1, RevisaoIndividualV1, SolicitacaoV1,
)
from app.contracts.v1.base import ModeloEstrito
from app.contracts.v1.consulta_individual import (
    ConsultaRevisaoIndividual, EventoRevisao, LeituraVersaoIndividual, ListaRevisaoIndividual, ResumoRevisaoIndividual,
)
from app.contracts.v1.enums import DecisaoRevisao, EstadoFonte, Perfil, Situacao
from ui.acompanhamento import FUSO_CUIABA, REFERENCIA_QA, PendenciaCidadao, casos_qa01
from ui.conexao import ClienteAPI, FalhaConexao
from ui.sessao import CHAVE_SESSAO_API, SessaoAPI

RAIZ = Path(__file__).resolve().parents[1]
ORIGINAIS_QA01 = RAIZ / "tests" / "qa01" / "originais"

# Decisões e situações da fila simulada. Na API, o pedido de complemento também abre uma pendência no protocolo.
SITUACAO_POR_DECISAO = {
    DecisaoRevisao.APROVADA: "aprovada",
    DecisaoRevisao.REPROVADA: "reprovada",
    DecisaoRevisao.SOLICITAR_CORRECAO: "em_correcao",
}
DECISOES_API = (*SITUACAO_POR_DECISAO, DecisaoRevisao.SOLICITAR_COMPLEMENTACAO)
ROTULO_ACAO = {
    DecisaoRevisao.APROVADA: "Aprovar",
    DecisaoRevisao.REPROVADA: "Reprovar",
    DecisaoRevisao.SOLICITAR_CORRECAO: "Pedir correção",
    DecisaoRevisao.SOLICITAR_COMPLEMENTACAO: "Solicitar complemento",
}
ROTULO_DECISAO = {
    DecisaoRevisao.APROVADA: "Aprovada",
    DecisaoRevisao.REPROVADA: "Reprovada",
    DecisaoRevisao.SOLICITAR_CORRECAO: "Correção solicitada",
    DecisaoRevisao.SOLICITAR_COMPLEMENTACAO: "Complementação solicitada",
}
ROTULO_SITUACAO_VERSAO = {
    "aguardando_revisao": "Aguardando revisão",
    "aprovada": "Aprovada",
    "reprovada": "Reprovada",
    "em_correcao": "Em correção",
}
SUBSTITUIDA = "Substituída sem decisão"
ROTA_INDIVIDUAL = "/api/v1/revisoes/individual"


def _exemplo(nome: str) -> dict:
    return json.loads(files("app.examples").joinpath("v1", nome + ".json").read_text(encoding="utf-8"))


class ItemRevisao(ModeloEstrito):
    """Protocolo e versões disponíveis para conferência."""

    solicitacao: SolicitacaoV1
    anexos: list[AnexoV1]
    extracoes: list[ExtracaoV1]
    pendencias: list[PendenciaCidadao]
    versoes: list[MinutaIndividualV1]
    trilha: list[EventoRevisao]

    @model_validator(mode="after")
    def conferir_vinculos(self) -> Self:
        protocolo = self.solicitacao.protocolo
        if any(anexo.protocolo != protocolo for anexo in self.anexos):
            raise ValueError("anexo de outro protocolo")
        ids = {anexo.id for anexo in self.anexos}
        if any(extracao.anexo_id not in ids for extracao in self.extracoes):
            raise ValueError("extração de anexo que não pertence ao protocolo")
        if not self.versoes:
            raise ValueError("item da fila exige ao menos uma versão da minuta")
        primeira = self.versoes[0]
        for numero, minuta in enumerate(self.versoes, start=1):
            if (minuta.id, minuta.protocolo, minuta.versao) != (primeira.id, protocolo, numero):
                raise ValueError("versões devem ser da mesma minuta e protocolo, em sequência a partir de 1")
            if (minuta.categoria, minuta.ano_letivo) != (self.solicitacao.categoria, self.solicitacao.ano_letivo):
                raise ValueError("minuta com serviço ou ciclo diferente do protocolo")
        instantes = [evento.instante for evento in self.trilha]
        if instantes != sorted(instantes):
            raise ValueError("trilha fora de ordem")
        return self

    @property
    def protocolo(self) -> str:
        return self.solicitacao.protocolo

    @property
    def atual(self) -> MinutaIndividualV1:
        return self.versoes[-1]

    def versao(self, numero: int) -> MinutaIndividualV1:
        if not 1 <= numero <= len(self.versoes):
            raise ValueError(f"A minuta não tem a versão {numero}.")
        return self.versoes[numero - 1]

    def rotulo_versao(self, minuta: MinutaIndividualV1) -> str:
        if minuta.revisao is None and minuta.versao < self.atual.versao:
            return SUBSTITUIDA
        return ROTULO_SITUACAO_VERSAO[minuta.situacao]

    @property
    def aprovada_vigente(self) -> MinutaIndividualV1 | None:
        """Versao mais recente aprovada: a unica cujo conteudo pode chegar ao titular."""
        return next((item for item in reversed(self.versoes) if item.situacao == "aprovada"), None)


class ProjecaoPublicaImpedida(ValueError):
    """A minuta não atende aos requisitos da resposta pública."""


def _projetar_minuta(minuta: MinutaIndividualV1) -> RespostaPublicaV1:
    try:
        return RespostaPublicaV1.de_minuta(minuta)
    except ValueError as erro:
        # O contrato decide a validade. A fila explica o impedimento ao revisor.
        _conferir_fontes(minuta)
        raise ProjecaoPublicaImpedida("O conteúdo da minuta não atende ao contrato da resposta pública.") from erro


def _conferir_fontes(minuta: MinutaIndividualV1) -> None:
    for fonte in minuta.fontes:
        if fonte.estado != EstadoFonte.APROVADO:
            raise ProjecaoPublicaImpedida(
                f"A fonte {fonte.id} está com estado {fonte.estado}. A resposta pública exige fontes aprovadas."
            )
        if fonte.ano_letivo is not None and fonte.ano_letivo != minuta.ano_letivo:
            ciclo = minuta.ano_letivo if minuta.ano_letivo is not None else "não informado"
            raise ProjecaoPublicaImpedida(
                f"A fonte {fonte.id} tem ciclo {fonte.ano_letivo}, incompatível com o ciclo da minuta ({ciclo})."
            )


def projecao_publica(item: ItemRevisao) -> RespostaPublicaV1:
    """O que o titular poderia receber: so a versao aprovada; sem aprovacao, so o andamento.

    Usa a projecao do contrato (RespostaPublicaV1.de_minuta), que revalida a minuta e
    a revisao da mesma versao. A entrega e a transacao pertencem a #13.
    """
    aprovada = item.aprovada_vigente
    if aprovada is not None:
        return _projetar_minuta(aprovada)
    return RespostaPublicaV1(protocolo=item.protocolo, situacao=item.solicitacao.situacao, texto=None, fontes=[])


class FilaIndisponivel(Exception):
    """Não há contexto autenticado para consultar a fila."""


class AcessoNegado(Exception):
    """Perfil sem acesso a fila de revisao individual."""


class ConflitoVersao(Exception):
    """A versao indicada nao e a atual ou ja tem decisao; nada foi alterado."""

    def __init__(self, mensagem: str, examinada: int, atual: MinutaIndividualV1):
        super().__init__(mensagem)
        self.examinada = examinada
        self.atual = atual

    @property
    def decisao_preservada(self) -> RevisaoIndividualV1 | None:
        return self.atual.revisao


class FilaRevisao(Protocol):
    def listar(self, revisor) -> list[ItemRevisao]:
        """Protocolos com minuta individual na fila do revisor."""

    def abrir_anexo(self, protocolo: str, anexo_id: str, revisor) -> bytes:
        """Conteudo do anexo, para conferencia pelo revisor."""

    def editar(self, protocolo: str, versao_base: int, texto: str, revisor) -> ItemRevisao:
        """Grava o texto editado como nova versao, pendente de revisao."""

    def decidir(
        self, protocolo: str, versao_examinada: int, decisao: DecisaoRevisao, justificativa: str, revisor,
    ) -> ItemRevisao:
        """Registra a decisao sobre a versao examinada, se ela ainda for a atual e estiver pendente."""


class FilaPendente:
    """Recusa a fila se a sessão da API06 estiver ausente ou incompatível."""

    MENSAGEM = "Entre com uma sessão válida de revisor individual para acessar a fila."

    def listar(self, revisor) -> list[ItemRevisao]:
        raise FilaIndisponivel(self.MENSAGEM)

    def abrir_anexo(self, protocolo, anexo_id, revisor) -> bytes:
        raise FilaIndisponivel(self.MENSAGEM)

    def editar(self, protocolo, versao_base, texto, revisor) -> ItemRevisao:
        raise FilaIndisponivel(self.MENSAGEM)

    def decidir(self, protocolo, versao_examinada, decisao, justificativa, revisor) -> ItemRevisao:
        raise FilaIndisponivel(self.MENSAGEM)


class FilaRevisaoAPI:
    def __init__(self, cliente: ClienteAPI, sessao: SessaoAPI):
        self._cliente = cliente
        self._sessao = sessao
        self._item: ItemRevisao | None = None
        self._hashes: dict[int, str] = {}

    def _autorizar(self, revisor) -> None:
        _conferir_revisor(revisor)
        if revisor.id != self._sessao.usuario_id or revisor.origem != "api":
            raise AcessoNegado("A sessão da API pertence a outro perfil ou revisor.")

    def listar(self, revisor) -> list[ResumoRevisaoIndividual]:
        self._autorizar(revisor)
        resposta = self._cliente.obter_json(ROTA_INDIVIDUAL, token=self._sessao.token)
        return ListaRevisaoIndividual.model_validate(resposta).itens

    def consultar(self, protocolo: str, revisor) -> ItemRevisao:
        self._autorizar(revisor)
        resposta = self._cliente.obter_json(
            f"{ROTA_INDIVIDUAL}/{quote(protocolo, safe='')}", token=self._sessao.token,
        )
        consulta = ConsultaRevisaoIndividual.model_validate(resposta)
        dados = consulta.model_dump(exclude={"versoes"})
        item = ItemRevisao.model_validate(dict(dados, versoes=[v.artefato for v in consulta.versoes]))
        if item.protocolo != protocolo:
            raise ValueError("A API devolveu outro protocolo. Reabra a fila.")
        self._item = item
        self._hashes = {v.artefato.versao: v.sha256 for v in consulta.versoes}
        return item

    def _contexto(self, protocolo, revisor) -> ItemRevisao:
        self._autorizar(revisor)
        if self._item is None or self._item.protocolo != protocolo:
            raise ValueError("Abra o protocolo antes de realizar esta operação.")
        return self._item

    def abrir_anexo(self, protocolo, anexo_id, revisor) -> bytes:
        item = self._contexto(protocolo, revisor)
        anexo = next((registro for registro in item.anexos if registro.id == anexo_id), None)
        if anexo is None:
            raise ValueError("O anexo não pertence a este protocolo.")
        dados = self._cliente.baixar_anexo(anexo.id, token=self._sessao.token)
        if len(dados) != anexo.tamanho_bytes or sha256(dados).hexdigest() != anexo.sha256:
            raise ValueError("Tamanho ou SHA-256 do anexo diverge do original registrado.")
        return dados

    def _executar(self, acao, protocolo, numero, revisor, **campos) -> dict:
        minuta = self._contexto(protocolo, revisor).versao(numero)
        rota = f"{ROTA_INDIVIDUAL}/{protocolo}/{quote(minuta.id, safe='')}/{numero}/{acao}"
        dados = dict(campos, esperado_sha256=self._hashes[numero])
        chave = sha256(json.dumps([rota, dados], sort_keys=True).encode("utf-8")).hexdigest()
        try:
            resposta = self._cliente.enviar_json(
                rota, dict(dados, chave_idempotencia=chave), token=self._sessao.token, status_esperado=200,
            )
        except FalhaConexao as erro:
            if erro.status_http == 409:
                atual = self.consultar(protocolo, revisor).atual
                raise ConflitoVersao("Confira a versão e o estado atuais da minuta.", numero, atual) from None
            raise
        if not isinstance(resposta.get("dados"), dict):
            raise ValueError("A API não confirmou o comando. Confira o histórico antes de repetir.")
        return resposta["dados"]

    def editar(self, protocolo, versao_base, texto, revisor) -> ItemRevisao:
        base = self._contexto(protocolo, revisor).versao(versao_base)
        if not texto.strip() or texto.strip() == base.texto:
            raise ValueError("Informe um texto diferente para criar a nova versão.")
        confirmacao = self._executar("edicao", protocolo, versao_base, revisor, texto=texto.strip())
        editada = LeituraVersaoIndividual.model_validate(confirmacao).artefato
        if (editada.protocolo, editada.id, editada.versao) != (protocolo, base.id, versao_base + 1):
            raise ValueError("A API confirmou uma versão diferente. Confira o histórico.")
        return self.consultar(protocolo, revisor)

    def decidir(self, protocolo, versao_examinada, decisao, justificativa, revisor) -> ItemRevisao:
        minuta = self._contexto(protocolo, revisor).versao(versao_examinada)
        if decisao not in DECISOES_API or not justificativa.strip():
            raise ValueError("Selecione uma decisão da fila e informe a justificativa.")
        if decisao == DecisaoRevisao.APROVADA:
            if not minuta.fontes:
                raise ProjecaoPublicaImpedida("A aprovação exige ao menos uma fonte aprovada com localizador.")
            _conferir_fontes(minuta)
        confirmacao = self._executar("decisao", protocolo, versao_examinada, revisor,
                                    decisao=decisao, justificativa=justificativa.strip())
        revisao = RevisaoIndividualV1.model_validate(confirmacao)
        if (revisao.protocolo, revisao.artefato_id, revisao.versao, revisao.decisao) != (
            protocolo, minuta.id, versao_examinada, decisao,
        ):
            raise ValueError("A API confirmou outra decisão. Confira o histórico.")
        item = self.consultar(protocolo, revisor)
        if item.versao(versao_examinada).revisao != revisao:
            raise ValueError("A decisão confirmada não aparece no histórico consultado.")
        return item

    def liberar(self, protocolo, numero, revisor) -> RespostaPublicaV1:
        minuta = self._contexto(protocolo, revisor).versao(numero)
        esperada = _projetar_minuta(minuta)
        resultado = self._executar("liberacao", protocolo, numero, revisor)
        publica = RespostaPublicaV1.model_validate(resultado.get("resposta"))
        if resultado.get("versao") != numero or publica != esperada:
            raise ValueError("A confirmação devolvida difere da versão examinada. Confira o histórico.")
        return publica


# --- Simulacao local com o caso ficticio QA-C17 da QA01 ---------------------------------------
# Recorte de 11/12/2026 as 09h25 (America/Cuiaba): o complemento QA-ENT-04 foi recebido as 09h00
# (QA-EVT-05), o processamento terminou e a pendencia foi resolvida (QA-EVT-07/08) e a minuta
# QA-MIN-A-1 versao 1 foi enviada a revisao (QA-EVT-09). A decisao QA-EVT-15 ainda nao ocorreu.
CORTE_REVISAO = "2026-12-11T09:25:00-04:00"


def _extracao_qa_ent_04() -> dict:
    """Extracao esperada de QA-ENT-04 (gabarito QA-EXP-04), no formato de ExtracaoV1."""
    origem = {
        "anexo_id": "QA-ENT-04", "formato": "pdf_digitalizado", "pagina": 1,
        "localizador": "Página 1, campo ENDERECO e linha seguinte (gabarito QA-EXP-04).",
    }
    return {
        "id": "QA-EXP-04", "anexo_id": "QA-ENT-04", "formato": "pdf_digitalizado", "versao": 1,
        "metodo": "fixture_qa01_sem_extracao_real", "extraida_em": "2026-12-11T09:25:00-04:00",
        "estado": "concluida", "alertas": [], "erro": None,
        "campos": [
            {"nome": "ano_letivo", "valor": 2027, "estado": "apresentado_legivel", "origem": origem},
            {"nome": "estudante", "valor": "EST-TESTE-001", "estado": "apresentado_legivel", "origem": origem},
            {"nome": "endereco_simulado", "valor": "RUA TESTE ALFA, 100", "estado": "apresentado_legivel",
             "origem": origem},
        ],
    }


def casos_revisao() -> list[ItemRevisao]:
    """Cria uma copia nova do caso de A com a minuta pendente (cada sessao tem o seu estado)."""
    caso_a = next(item for item in casos_qa01() if item.protocolo == "LAB-EDU-0001")
    solicitacao = caso_a.solicitacao.model_dump()
    solicitacao.update(situacao=Situacao.AGUARDANDO_REVISAO, atualizada_em=CORTE_REVISAO)
    complemento = {
        "id": "QA-ENT-04", "protocolo": "LAB-EDU-0001", "formato": "pdf_digitalizado",
        "nome_original": "QA-ENT-04_pdf_digitalizado_legivel.pdf", "tipo_mime": "application/pdf",
        "tamanho_bytes": 60773,
        "sha256": "96d55a0bfb46472a0f9e0b5a9f516b931a5733e836122b863577c0190bf2b30e",
        "recebido_em": "2026-12-11T09:00:00-04:00",
    }
    pendencia = caso_a.pendencias[0].model_dump()
    pendencia["situacao"] = "resolvida"
    trilha = [evento.model_dump() for evento in caso_a.historico] + [
        {"instante": "2026-12-11T09:00:00-04:00", "referencia": "QA-EVT-05", "autor_id": "QA-ATOR-A",
         "descricao": "Complemento recebido: QA-ENT-04 (PDF digitalizado legível)."},
        {"instante": "2026-12-11T09:05:00-04:00", "referencia": "QA-EVT-06",
         "descricao": "Processamento do complemento iniciado."},
        {"instante": "2026-12-11T09:25:00-04:00", "referencia": "QA-EVT-07",
         "descricao": "Processamento do complemento encerrado."},
        {"instante": "2026-12-11T09:25:00-04:00", "referencia": "QA-EVT-08",
         "descricao": "Pendência documental QA-PEND-A resolvida com QA-ENT-04."},
        {"instante": "2026-12-11T09:25:00-04:00", "referencia": "QA-EVT-09",
         "descricao": "Minuta QA-MIN-A-1 versão 1 enviada à revisão individual."},
    ]
    item = {
        "solicitacao": solicitacao,
        "anexos": [anexo.model_dump() for anexo in caso_a.anexos] + [complemento],
        "extracoes": [_exemplo("extracao"), _extracao_qa_ent_04()],
        "pendencias": [pendencia],
        "versoes": [_exemplo("minuta_individual")],
        "trilha": trilha,
    }
    return [ItemRevisao.model_validate(item)]


def conteudo_original(anexo: AnexoV1) -> bytes | None:
    """Arquivo ficticio da QA01, somente se tamanho e SHA-256 conferem com o anexo registrado."""
    caminho = ORIGINAIS_QA01 / Path(anexo.nome_original).name
    if not caminho.is_file():
        return None
    conteudo = caminho.read_bytes()
    if len(conteudo) != anexo.tamanho_bytes or sha256(conteudo).hexdigest() != anexo.sha256:
        return None
    return conteudo


def _conferir_revisor(revisor) -> None:
    if getattr(revisor, "perfil", None) != Perfil.REVISOR_INDIVIDUAL:
        raise AcessoNegado("A fila de revisão individual é exclusiva do perfil revisor.")


def _texto_decisao(revisao: RevisaoIndividualV1) -> str:
    instante = revisao.instante.astimezone(FUSO_CUIABA).strftime("%d/%m/%Y %H:%M")
    return f"{ROTULO_DECISAO[revisao.decisao].lower()} por {revisao.revisor_id} em {instante}"


class SimulacaoRevisao:
    """Imita a fila e as regras esperadas da API em memoria. Nao persiste nem entrega nada."""

    def __init__(self, agora=lambda: datetime.now(FUSO_CUIABA)):
        self._itens = {item.protocolo: item for item in casos_revisao()}
        self._agora = agora

    def _item(self, protocolo: str, revisor) -> ItemRevisao:
        _conferir_revisor(revisor)
        item = self._itens.get(protocolo)
        if item is None:
            raise ValueError("Protocolo não encontrado na fila de revisão.")
        return item

    def _instante(self, item: ItemRevisao) -> datetime:
        return max(self._agora(), item.trilha[-1].instante, item.atual.criada_em)

    def _gravar(self, item: ItemRevisao, dados: dict) -> ItemRevisao:
        novo = ItemRevisao.model_validate(dados)
        self._itens[item.protocolo] = novo
        return novo.model_copy(deep=True)

    def listar(self, revisor) -> list[ItemRevisao]:
        _conferir_revisor(revisor)
        return [item.model_copy(deep=True) for item in self._itens.values()]

    def abrir_anexo(self, protocolo: str, anexo_id: str, revisor) -> bytes:
        item = self._item(protocolo, revisor)
        anexo = next((anexo for anexo in item.anexos if anexo.id == anexo_id), None)
        if anexo is None:
            raise ValueError("Anexo não encontrado neste protocolo.")
        conteudo = conteudo_original(anexo)
        if conteudo is None:
            raise ValueError("O arquivo fictício não está disponível ou não confere com o anexo registrado.")
        return conteudo

    def editar(self, protocolo: str, versao_base: int, texto: str, revisor) -> ItemRevisao:
        item = self._item(protocolo, revisor)
        base = item.versao(versao_base)
        atual = item.atual
        if versao_base != atual.versao:
            raise ConflitoVersao(
                f"A edição partiu da versão {versao_base}, mas a minuta já está na versão {atual.versao}. "
                f"Nenhuma versão foi criada. Abra a versão {atual.versao} e refaça a edição sobre ela.",
                versao_base, atual,
            )
        texto = (texto or "").strip()
        if not texto:
            raise ValueError("O texto da minuta não pode ficar vazio.")
        if texto == base.texto:
            raise ValueError("O texto não foi alterado; nenhuma versão nova foi criada.")
        instante = self._instante(item)
        nova = base.model_dump()
        nova.update(versao=base.versao + 1, situacao="aguardando_revisao", texto=texto,
                    criada_em=instante, revisao=None)
        dados = item.model_dump()
        dados["versoes"].append(nova)
        dados["solicitacao"].update(situacao=Situacao.AGUARDANDO_REVISAO, atualizada_em=instante)
        dados["trilha"].append({
            "instante": instante, "autor_id": revisor.id, "referencia": base.id,
            "descricao": f"Versão {base.versao + 1} criada por edição da versão {base.versao}; aguarda revisão.",
        })
        return self._gravar(item, dados)

    def decidir(
        self, protocolo: str, versao_examinada: int, decisao: DecisaoRevisao, justificativa: str, revisor,
    ) -> ItemRevisao:
        item = self._item(protocolo, revisor)
        decisao = DecisaoRevisao(decisao)
        if decisao not in SITUACAO_POR_DECISAO:
            raise ValueError("Decisão não disponível nesta fila: use aprovar, reprovar ou pedir correção.")
        justificativa = (justificativa or "").strip()
        if not justificativa:
            raise ValueError("Informe a justificativa da decisão.")
        item.versao(versao_examinada)
        atual = item.atual
        if versao_examinada != atual.versao:
            registrada = f" A versão {atual.versao} já foi {_texto_decisao(atual.revisao)}." if atual.revisao else ""
            raise ConflitoVersao(
                f"A versão examinada ({versao_examinada}) está desatualizada: a minuta já está na versão "
                f"{atual.versao}.{registrada} Nenhuma decisão foi registrada; examine a versão "
                f"{atual.versao} antes de decidir.",
                versao_examinada, atual,
            )
        if atual.revisao is not None:
            raise ConflitoVersao(
                f"A versão {atual.versao} já foi {_texto_decisao(atual.revisao)}. Essa decisão foi preservada "
                "e a nova não foi registrada. Para mudar o conteúdo, edite a minuta: a edição gera uma nova "
                "versão, que precisa de nova revisão.",
                versao_examinada, atual,
            )
        instante = self._instante(item)
        revisao = RevisaoIndividualV1(
            artefato_id=atual.id, protocolo=atual.protocolo, versao=atual.versao, decisao=decisao,
            revisor_id=revisor.id, instante=instante, justificativa=justificativa,
        )
        situacao = SITUACAO_POR_DECISAO[decisao]
        dados = item.model_dump()
        dados["versoes"][-1].update(situacao=situacao, revisao=revisao.model_dump())
        if decisao == DecisaoRevisao.APROVADA:
            candidata = MinutaIndividualV1.model_validate(dados["versoes"][-1])
            _projetar_minuta(candidata)
        dados["solicitacao"].update(situacao=Situacao(situacao), atualizada_em=instante)
        dados["trilha"].append({
            "instante": instante, "autor_id": revisor.id, "referencia": atual.id,
            "descricao": f"Versão {atual.versao}: {ROTULO_DECISAO[decisao].lower()}. Justificativa: {justificativa}",
        })
        return self._gravar(item, dados)


CHAVE_SIMULACAO = "ui05_simulacao"


def criar_fila(config, usuario, estado: MutableMapping) -> FilaRevisao | FilaRevisaoAPI:
    """Usa a API07 com a sessão da API06, ou o caso fictício em ambiente local."""
    _conferir_revisor(usuario)
    if usuario.origem == "demo" and config.perfis_demo and config.app_env == "local":
        simulacao = estado.get(CHAVE_SIMULACAO)
        if not isinstance(simulacao, SimulacaoRevisao):
            simulacao = estado[CHAVE_SIMULACAO] = SimulacaoRevisao()
        return simulacao
    sessao = estado.get(CHAVE_SESSAO_API)
    if (usuario.origem == "api" and isinstance(sessao, SessaoAPI)
            and sessao.usuario_id == usuario.id and sessao.base_url == config.api_url):
        return FilaRevisaoAPI(ClienteAPI(config.api_url, config.api_timeout), sessao)
    return FilaPendente()


def nome_protocolo(protocolo: str) -> str:
    referencia = REFERENCIA_QA.get(protocolo)
    return f"{protocolo} ({referencia})" if referencia else protocolo
