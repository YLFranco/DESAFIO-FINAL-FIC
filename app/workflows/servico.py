"""Consome eventos da API com checkpoints e efeitos transacionais."""

from hashlib import sha256
from time import monotonic

from sqlalchemy import select
from sqlalchemy.orm import aliased

from app.contracts.v1.enums import Categoria, FormatoEntrada, Situacao
from app.contracts.v1.models import AnexoV1, ExtracaoV1, MinutaIndividualV1, VerificacaoDocumentoV1
from app.operational.audit import EtapaEntrada, FalhaEtapa, MedicaoFerramenta, ServicoAuditoria
from app.operational.review import ServicoProcessamento, fingerprint
from app.persistence.models import (
    Anexo, Evento, Extracao, RevisaoGerencial, RevisaoIndividual,
    Solicitacao, VersaoGerencial, VersaoIndividual,
)
from app.persistence.repository import (
    ConflitoPersistencia, RegistroNaoEncontrado, RepositorioOperacional, agora, canonico,
)
from .contratos import ResultadoWorkflow
from .extracao import extrair_com_timeout
from .gerencial import SOLICITADO, montar_relatorio, relatorio_id
from .limites import IntegracaoPendente, LimiteWorkflow, Orcamento
from .orientacoes import Orientacoes

TIPOS_POR_FLUXO = {
    "atendimento": ("solicitacao_criada", "anexo_registrado"),
    "retomada": ("decisao_humana_individual", "decisao_humana_gerencial"),
    "gerencial": (SOLICITADO,),
}
FLUXO_POR_TIPO = {tipo: fluxo for fluxo, tipos in TIPOS_POR_FLUXO.items() for tipo in tipos}
TIPO_RESULTADO = "workflow_concluido"
TIPO_INTERROMPIDO = "workflow_interrompido"


def _digest(conteudo):
    return sha256(canonico(conteudo).encode("utf-8")).hexdigest()


def _entrada(evento, etapa, ferramenta, entrada, *, versao_gerencial=1, artefato_id=None):
    return EtapaEntrada(
        execucao_id=f"WF-{evento.id}", etapa=etapa, ferramenta=ferramenta,
        entrada_sha256=_digest(entrada),
        protocolo=evento.protocolo, relatorio_id=artefato_id if evento.protocolo is None else None,
        relatorio_versao=versao_gerencial if evento.protocolo is None else None,
    )


def _par_atual(session, evento):
    gerencial = evento.tipo == "decisao_humana_gerencial"
    versao_classe, revisao_classe = (
        (VersaoGerencial, RevisaoGerencial) if gerencial else (VersaoIndividual, RevisaoIndividual)
    )
    chave = (evento.detalhes["artefato_id"], evento.detalhes["versao"])
    snapshot = session.get(versao_classe, chave)
    revisao = session.get(revisao_classe, chave)
    if (snapshot is None or revisao is None
            or (not gerencial and snapshot.protocolo != evento.protocolo)
            or snapshot.payload["revisao"] != revisao.payload
            or revisao.decisao != evento.detalhes["decisao"]
            or fingerprint(snapshot.payload) != evento.detalhes["sha256"]):
        raise ConflitoPersistencia("A decisão e a versão persistidas divergem do evento.")
    return chave


class ServicoWorkflows:
    def __init__(self, database, arquivos, settings, *, extrair=extrair_com_timeout):
        self._db = database
        self._arquivos = arquivos
        self._settings = settings
        self._repositorio = RepositorioOperacional(database)
        self._worker = ServicoProcessamento(database)
        self._auditoria = ServicoAuditoria(database)
        self._extrair = extrair

    def pendentes(self, limite):
        """Somente referências de eventos confirmados, sem copiar payload privado."""
        estado = aliased(Evento)
        concluido_ou_interrompido = (
            select(estado.id).where(
                estado.tipo.in_((TIPO_RESULTADO, TIPO_INTERROMPIDO)),
                estado.detalhes["origem_id"].as_integer() == Evento.id,
            ).exists()
        )
        with self._db.session() as session:
            rows = session.execute(
                select(Evento.id, Evento.tipo)
                .where(Evento.tipo.in_(FLUXO_POR_TIPO), ~concluido_ou_interrompido)
                .order_by(Evento.id).limit(limite)
            )
            return [{"evento_id": identificador, "fluxo": FLUXO_POR_TIPO[tipo]} for identificador, tipo in rows]

    def executar(self, fluxo, evento_id):
        with self._db.session() as session:
            evento = session.get(Evento, evento_id)
            if evento is None or evento.tipo not in TIPOS_POR_FLUXO[fluxo]:
                raise RegistroNaoEncontrado("Evento confirmado não encontrado neste fluxo.")
            session.expunge(evento)
        orcamento = Orcamento(self._settings)
        handlers = {"atendimento": self._atender, "retomada": self._retomar, "gerencial": self._gerar}
        try:
            return handlers[fluxo](evento, orcamento)
        except (FalhaEtapa, IntegracaoPendente, LimiteWorkflow, ValueError) as erro:
            self._sinalizar_interrupcao(evento, self._codigo_falha(erro))
            raise

    @staticmethod
    def _codigo_falha(erro):
        return {
            IntegracaoPendente: "INTEGRACAO_PENDENTE",
            LimiteWorkflow: "LIMITE_EXECUCAO",
            FalhaEtapa: "FALHA_ETAPA",
        }.get(type(erro), "FALHA_FERRAMENTA")

    def _sinalizar_interrupcao(self, evento, codigo):
        with self._db.transaction() as session:
            session.add(Evento(tipo=TIPO_INTERROMPIDO, protocolo=evento.protocolo, instante=agora(),
                               detalhes={"origem_id": evento.id, "execucao_id": f"WF-{evento.id}",
                                         "erro_codigo": codigo}))

    def _resultado(self, entrada, evento, orcamento, efeito):
        def aplicar(session):
            orcamento.restante()
            resultado = ResultadoWorkflow(execucao_id=entrada.execucao_id, **efeito(session))
            session.add(Evento(
                tipo=TIPO_RESULTADO, protocolo=evento.protocolo, instante=agora(),
                detalhes={"origem_id": evento.id, "resultado": resultado.model_dump(mode="json")},
            ))
            orcamento.restante()

        checkpoint = self._auditoria.executar_etapa(entrada, aplicar)
        with self._db.session() as session:
            row = session.scalar(select(Evento).where(
                Evento.tipo == TIPO_RESULTADO,
                Evento.detalhes["origem_id"].as_integer() == evento.id,
            ))
            return ResultadoWorkflow.model_validate(dict(row.detalhes["resultado"], repetida=checkpoint.repetida))

    def _processar_anexo(self, evento, anexo, orcamento):
        ferramenta = "ocr" if anexo.formato == FormatoEntrada.PDF_DIGITALIZADO else "extracao"
        entrada = _entrada(evento, f"extrair-{anexo.id}", ferramenta, anexo.model_dump(mode="json"))
        if self._auditoria.concluida(entrada):
            return
        inicio, chamadas = monotonic(), orcamento.chamadas
        try:
            resultado, tentativas = orcamento.chamar(lambda tempo: self._extrair(self._arquivos, anexo, tempo))
            dados = ExtracaoV1.model_validate(resultado.model_dump())
            if (dados.anexo_id, dados.formato) != (anexo.id, anexo.formato):
                raise ValueError("A extração não corresponde ao anexo.")
        except (IntegracaoPendente, LimiteWorkflow, ValueError) as erro:
            medicao = MedicaoFerramenta(
                duracao_ms=int((monotonic() - inicio) * 1000), tentativas=orcamento.chamadas - chamadas,
            )
            if self._auditoria.falha_ferramenta(entrada, medicao, self._codigo_falha(erro)) is None:
                raise
            return
        medicao = MedicaoFerramenta(duracao_ms=int((monotonic() - inicio) * 1000), tentativas=tentativas)

        def gravar(session):
            orcamento.restante()
            # A mesma entrada pode ser vista por eventos vizinhos ou por dois workers.
            existente = session.scalar(select(Extracao.id).where(Extracao.anexo_id == anexo.id).limit(1))
            if existente is None:
                self._repositorio.salvar_extracao_em_sessao(session, dados)

        self._auditoria.executar_etapa(entrada, gravar, medicao=medicao)

    @staticmethod
    def _pode_processar(session, evento, pedido):
        atual = session.scalar(select(Evento.id).where(
            Evento.protocolo == evento.protocolo, Evento.tipo.in_(TIPOS_POR_FLUXO["atendimento"]),
        ).order_by(Evento.id.desc()).limit(1))
        return atual == evento.id and pedido.situacao not in (Situacao.APROVADA, Situacao.RESPONDIDA)

    def _atender(self, evento, orcamento):
        entrada = _entrada(evento, "encaminhar", "geracao_minuta", {"evento_id": evento.id, "tipo": evento.tipo})
        catalogo = Orientacoes(itens=[])
        if not self._auditoria.concluida(entrada):
            with self._db.session() as session:
                pedido = session.get(Solicitacao, evento.protocolo)
                if pedido is None:
                    raise RegistroNaoEncontrado("Solicitação do evento não encontrada.")
                ativos = self._pode_processar(session, evento, pedido)
                ja_lidos = select(Extracao.anexo_id).where(Extracao.anexo_id == Anexo.id).exists()
                anexos = [
                    AnexoV1.model_validate(payload)
                    for payload in session.scalars(
                        select(Anexo.payload).where(Anexo.protocolo == pedido.protocolo, ~ja_lidos)
                        .order_by(Anexo.recebido_em, Anexo.id)
                    )
                ] if ativos else []
            for anexo in anexos:
                self._processar_anexo(evento, anexo, orcamento)
            if ativos:
                catalogo = Orientacoes.ler(self._settings.workflow_orientacoes)
        return self._resultado(entrada, evento, orcamento, lambda s: self._encaminhar(s, evento, catalogo))

    def _encaminhar(self, session, evento, catalogo):
        pedido = self._repositorio._solicitacao(session, evento.protocolo)
        if not self._pode_processar(session, evento, pedido):
            return {"etapa": "superado"}
        if pedido.situacao != Situacao.EM_PROCESSAMENTO:
            self._worker.transicionar_em_sessao(
                session, pedido.protocolo, pedido.versao, Situacao.EM_PROCESSAMENTO,
                complemento=evento.tipo == "anexo_registrado",
            )
        extracoes = self._extracoes_vigentes(session, pedido.protocolo)
        if pedido.categoria == Categoria.SED10 and not extracoes:
            self._worker.transicionar_em_sessao(
                session, pedido.protocolo, pedido.versao, Situacao.AGUARDANDO_COMPLEMENTACAO,
            )
            return {"etapa": "aguardando_complementacao"}
        anterior = session.scalar(select(VersaoIndividual).where(
            VersaoIndividual.protocolo == pedido.protocolo,
        ).order_by(VersaoIndividual.versao.desc()).limit(1))
        verificacoes = []
        # Só lê o catálogo local fornecido pela curadoria. Nenhum campo privado
        # participa da consulta, e o conteúdo não escolhe ferramentas.
        orientacao = catalogo.consultar(pedido.categoria, pedido.ano_letivo)
        pendencias = [] if orientacao.resultado == "fundamentada" else [orientacao.texto]
        for extracao in extracoes:
            if extracao.estado != "concluida":
                pendencias.append(f"Conferir a leitura do anexo {extracao.anexo_id}.")
            for campo in extracao.campos:
                verificacoes.append(VerificacaoDocumentoV1(
                    codigo=f"campo-{len(verificacoes) + 1}", estado=campo.estado,
                    justificativa="Campo extraído para conferência humana.", origens=[campo.origem],
                ))
        minuta = MinutaIndividualV1(
            id=anterior.id if anterior else f"MIN-{pedido.protocolo}",
            protocolo=pedido.protocolo, versao=anterior.versao + 1 if anterior else 1,
            situacao="aguardando_revisao", categoria=pedido.categoria, ano_letivo=pedido.ano_letivo,
            texto=(orientacao.texto if orientacao.resultado == "fundamentada"
                   else "Os dados do pedido foram encaminhados para conferência. Acompanhe pelo protocolo."),
            fontes=orientacao.fontes if orientacao.resultado == "fundamentada" else [],
            verificacoes=verificacoes, pendencias=pendencias, criada_em=agora(), revisao=None,
        )
        self._worker.salvar_minuta_em_sessao(session, minuta)
        self._repositorio._evento(session, "fontes_da_minuta", protocolo=pedido.protocolo, detalhes={
            "execucao_id": f"WF-{evento.id}", "artefato_id": minuta.id, "versao": minuta.versao,
            "fontes_ids": sorted({fonte.id for fonte in orientacao.fontes}),
            "ferramenta": "orientacoes", "resultado": orientacao.resultado,
            "modelo": None, "versao_prompt": None, "consumo_tokens": None,
        })
        return {"etapa": "aguardando_revisao", "artefato_id": minuta.id, "versao": minuta.versao}

    @staticmethod
    def _extracoes_vigentes(session, protocolo):
        ultimas = {}
        for linha in session.scalars(select(Extracao).join(Anexo, Anexo.id == Extracao.anexo_id)
                                     .where(Anexo.protocolo == protocolo).order_by(Extracao.versao)):
            ultimas[linha.anexo_id] = linha.payload
        return [ExtracaoV1.model_validate(payload) for payload in ultimas.values()]

    def _retomar(self, evento, orcamento):
        detalhe = evento.detalhes
        entrada = _entrada(evento, "conferir-decisao", "validacao", detalhe,
                           versao_gerencial=detalhe["versao"], artefato_id=detalhe["artefato_id"])

        def conferir(session):
            id_artefato, versao = _par_atual(session, evento)
            return {"etapa": "decisao_conferida", "artefato_id": id_artefato, "versao": versao}

        return self._resultado(entrada, evento, orcamento, conferir)

    def _gerar(self, evento, orcamento):
        entrada = _entrada(evento, "gerar-relatorio", "relatorio", evento.detalhes, artefato_id=relatorio_id(evento.id))

        def gravar(session):
            relatorio = montar_relatorio(evento)
            self._worker.salvar_relatorio_em_sessao(session, relatorio)
            return {"etapa": "aguardando_revisao", "artefato_id": relatorio.id, "versao": relatorio.versao}

        return self._resultado(entrada, evento, orcamento, gravar)
