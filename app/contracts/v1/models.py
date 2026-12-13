"""Contratos de dados da API01; não executam autenticação, extração ou aprovação."""

from __future__ import annotations

from math import isclose, isfinite
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, HttpUrl, JsonValue, StrictBool, model_validator

from .base import (
    AnoLetivo, Contagem, ContratoV1, DataHora, DataISO, HashSHA256, Identificador, ModeloEstrito,
    NumeroNaoNegativo, Positivo, Proporcao, Protocolo, Texto, Versao,
)
from .enums import (
    Categoria, DecisaoRevisao, ErroCodigo, EstadoCampo, EstadoFonte,
    FormatoEntrada, Situacao, Vinculo,
)


def _conferir_ano(categoria: Categoria, ano_letivo: int | None) -> None:
    if categoria in {Categoria.SED01, Categoria.SED02, Categoria.SED03, Categoria.SED10} and ano_letivo is None:
        raise ValueError("ano_letivo é obrigatório para SED01–SED03 e SED10")


def _json_finito(value: JsonValue) -> None:
    if isinstance(value, float) and not isfinite(value):
        raise ValueError("valor extraído não pode conter NaN ou infinito")
    if isinstance(value, list):
        for item in value:
            _json_finito(item)
    if isinstance(value, dict):
        for item in value.values():
            _json_finito(item)


class DetalheErroV1(ModeloEstrito):
    local: list[str | int]
    tipo: Texto
    mensagem: Texto


class ErroV1(ContratoV1):
    codigo: ErroCodigo
    mensagem: Texto
    detalhes: list[DetalheErroV1] = Field(default_factory=list)
    correlacao_id: UUID


class SolicitacaoCriarV1(ContratoV1):
    titular_id: Identificador
    solicitante_id: Identificador
    vinculo: Vinculo
    mensagem: Texto
    categoria: Categoria
    ano_letivo: AnoLetivo | None
    chave_idempotencia: Identificador

    @model_validator(mode="after")
    def conferir_ciclo(self) -> Self:
        _conferir_ano(self.categoria, self.ano_letivo)
        return self


class SolicitacaoV1(SolicitacaoCriarV1):
    protocolo: Protocolo
    situacao: Situacao
    versao: Versao
    criada_em: DataHora
    atualizada_em: DataHora

    @model_validator(mode="after")
    def conferir_datas(self) -> Self:
        if self.atualizada_em < self.criada_em:
            raise ValueError("atualizada_em não pode anteceder criada_em")
        return self


class AnexoV1(ContratoV1):
    id: Identificador
    protocolo: Protocolo
    formato: FormatoEntrada
    nome_original: Texto
    tipo_mime: Texto
    tamanho_bytes: Positivo
    sha256: HashSHA256
    recebido_em: DataHora
    origem: Literal["anexo_particular"] = "anexo_particular"


class OrigemExtracaoV1(ModeloEstrito):
    anexo_id: Identificador
    formato: FormatoEntrada
    localizador: Texto
    pagina: Positivo | None = None
    linha: Positivo | None = None
    planilha: Texto | None = None
    celula: Texto | None = None
    caminho_json: Texto | None = None
    inicio_segundos: NumeroNaoNegativo | None = None
    fim_segundos: NumeroNaoNegativo | None = None

    @model_validator(mode="after")
    def conferir_localizador_do_formato(self) -> Self:
        if self.formato in {FormatoEntrada.PDF_TEXTUAL, FormatoEntrada.PDF_DIGITALIZADO} and self.pagina is None:
            raise ValueError("origem de PDF exige pagina")
        if self.formato in {FormatoEntrada.TEXTO, FormatoEntrada.CSV} and self.linha is None:
            raise ValueError("origem de texto ou CSV exige linha")
        if self.formato == FormatoEntrada.XLSX and (self.planilha is None or self.celula is None):
            raise ValueError("origem XLSX exige planilha e celula")
        if self.formato == FormatoEntrada.JSON and self.caminho_json is None:
            raise ValueError("origem JSON exige caminho_json")
        if self.formato == FormatoEntrada.AUDIO:
            if self.inicio_segundos is None or self.fim_segundos is None or self.fim_segundos <= self.inicio_segundos:
                raise ValueError("origem de áudio exige intervalo crescente em segundos")
        elif self.inicio_segundos is not None or self.fim_segundos is not None:
            raise ValueError("intervalo em segundos é exclusivo do formato audio")
        return self


class CampoExtraidoV1(ModeloEstrito):
    nome: Identificador
    valor: JsonValue
    estado: EstadoCampo
    origem: OrigemExtracaoV1

    @model_validator(mode="after")
    def preservar_ausencias(self) -> Self:
        _json_finito(self.valor)
        if self.estado in {EstadoCampo.AUSENTE_NO_MATERIAL, EstadoCampo.ILEGIVEL} and self.valor is not None:
            raise ValueError("campo ausente ou ilegível exige valor explicitamente null")
        if self.estado == EstadoCampo.APRESENTADO_LEGIVEL and self.valor is None:
            raise ValueError("campo apresentado e legível exige valor lido")
        return self


class ExtracaoV1(ContratoV1):
    id: Identificador
    anexo_id: Identificador
    formato: FormatoEntrada
    versao: Versao
    metodo: Texto
    extraida_em: DataHora
    estado: Literal["concluida", "parcial", "falha"]
    campos: list[CampoExtraidoV1]
    alertas: list[Texto]
    erro: ErroV1 | None

    @model_validator(mode="after")
    def conferir_origens(self) -> Self:
        nomes = [campo.nome for campo in self.campos]
        if len(nomes) != len(set(nomes)):
            raise ValueError("nomes de campos extraídos devem ser únicos")
        for campo in self.campos:
            if campo.origem.anexo_id != self.anexo_id or campo.origem.formato != self.formato:
                raise ValueError("origem de campo deve corresponder ao anexo e formato da extração")
        if self.estado in {"falha", "parcial"} and self.erro is None:
            raise ValueError("extração parcial ou com falha exige erro estruturado")
        if self.estado == "falha" and self.campos:
            raise ValueError("extração com falha não declara campos extraídos; use parcial quando houver dados")
        if self.estado == "concluida" and self.erro is not None:
            raise ValueError("extração concluída não declara erro de processamento")
        return self


class FonteV1(ContratoV1):
    id: Identificador
    titulo: Texto
    versao: Texto
    localizador: Texto
    url: HttpUrl | None
    data_acesso: DataISO
    ano_letivo: AnoLetivo | None
    estado: EstadoFonte
    origem: Literal["acervo_institucional"] = "acervo_institucional"


class RespostaRAGV1(ContratoV1):
    resultado: Literal["fundamentada", "sem_evidencia", "conflito"]
    texto: Texto
    ano_letivo: AnoLetivo | None
    fontes: list[FonteV1]
    requer_revisao: StrictBool

    @model_validator(mode="after")
    def conferir_fundamentacao(self) -> Self:
        if self.resultado == "fundamentada":
            if not self.fontes:
                raise ValueError("resposta fundamentada exige fonte e localizador")
            for fonte in self.fontes:
                if fonte.estado != EstadoFonte.APROVADO:
                    raise ValueError("resposta fundamentada usa somente fonte APROVADO")
                if fonte.ano_letivo is not None and fonte.ano_letivo != self.ano_letivo:
                    raise ValueError("fonte de ciclo específico exige ano_letivo compatível")
        elif not self.requer_revisao:
            raise ValueError("ausência ou conflito de evidência exige revisão")
        if self.resultado == "sem_evidencia" and self.fontes:
            raise ValueError("resultado sem_evidencia não declara fontes recuperadas")
        return self


class RevisaoIndividualV1(ContratoV1):
    artefato: Literal["minuta_individual"] = "minuta_individual"
    artefato_id: Identificador
    protocolo: Protocolo
    versao: Versao
    decisao: DecisaoRevisao
    revisor_id: Identificador
    perfil: Literal["revisor_individual"] = "revisor_individual"
    instante: DataHora
    justificativa: Texto


class RevisaoGerencialV1(ContratoV1):
    artefato: Literal["relatorio_gerencial"] = "relatorio_gerencial"
    artefato_id: Identificador
    versao: Versao
    decisao: DecisaoRevisao
    revisor_id: Identificador
    perfil: Literal["gestor"] = "gestor"
    instante: DataHora
    justificativa: Texto

    @model_validator(mode="after")
    def conferir_decisao(self) -> Self:
        if self.decisao == DecisaoRevisao.SOLICITAR_COMPLEMENTACAO:
            raise ValueError("revisão gerencial pede correção do relatório, não complemento de cidadão")
        return self


class VerificacaoDocumentoV1(ModeloEstrito):
    codigo: Identificador
    estado: EstadoCampo
    justificativa: Texto
    origens: list[OrigemExtracaoV1]


def _conferir_decisao_da_situacao(situacao: str, revisao: RevisaoIndividualV1 | RevisaoGerencialV1 | None) -> None:
    if situacao == "aguardando_revisao":
        if revisao is not None:
            raise ValueError("versão aguardando revisão mantém revisao null")
        return
    if revisao is None:
        raise ValueError("situação decidida exige revisão da mesma versão")
    if situacao in {"aprovada", "publicada"} and revisao.decisao != DecisaoRevisao.APROVADA:
        raise ValueError("artefato aprovado ou publicado exige decisão aprovada")
    if situacao == "reprovada" and revisao.decisao != DecisaoRevisao.REPROVADA:
        raise ValueError("artefato reprovado exige decisão reprovada")
    if situacao == "em_correcao" and revisao.decisao not in {DecisaoRevisao.REPROVADA, DecisaoRevisao.SOLICITAR_CORRECAO, DecisaoRevisao.SOLICITAR_COMPLEMENTACAO}:
        raise ValueError("artefato em correção não pode manter aprovação")


class MinutaIndividualV1(ContratoV1):
    id: Identificador
    protocolo: Protocolo
    versao: Versao
    situacao: Literal["aguardando_revisao", "aprovada", "reprovada", "em_correcao"]
    categoria: Categoria
    ano_letivo: AnoLetivo | None
    texto: Texto
    fontes: list[FonteV1]
    verificacoes: list[VerificacaoDocumentoV1]
    pendencias: list[Texto]
    criada_em: DataHora
    revisao: RevisaoIndividualV1 | None

    @model_validator(mode="after")
    def conferir_revisao(self) -> Self:
        _conferir_ano(self.categoria, self.ano_letivo)
        _conferir_decisao_da_situacao(self.situacao, self.revisao)
        if self.revisao is not None:
            if (self.revisao.artefato_id, self.revisao.protocolo, self.revisao.versao) != (self.id, self.protocolo, self.versao):
                raise ValueError("revisão deve identificar a mesma minuta, protocolo e versão")
            if self.revisao.instante < self.criada_em:
                raise ValueError("revisão não pode anteceder a criação da minuta")
        return self


class RespostaPublicaV1(ContratoV1):
    protocolo: Protocolo
    situacao: Situacao
    texto: Texto | None
    fontes: list[FonteV1]

    @model_validator(mode="after")
    def conferir_projecao(self) -> Self:
        if self.situacao == Situacao.RESPONDIDA and self.texto is None:
            raise ValueError("resposta disponibilizada exige texto")
        if self.situacao != Situacao.RESPONDIDA and (self.texto is not None or self.fontes):
            raise ValueError("texto e fontes individuais só aparecem na situação respondida")
        if any(fonte.estado != EstadoFonte.APROVADO for fonte in self.fontes):
            raise ValueError("resposta pública usa somente fontes públicas APROVADO")
        return self

    @classmethod
    def de_minuta(cls, minuta: MinutaIndividualV1) -> Self:
        """Projeção após conferir o vínculo; autorização/transação são da API07."""
        minuta = MinutaIndividualV1.model_validate(minuta.model_dump())
        if minuta.situacao != "aprovada":
            raise ValueError("projeção pública exige minuta aprovada na mesma versão")
        if any(fonte.ano_letivo is not None and fonte.ano_letivo != minuta.ano_letivo for fonte in minuta.fontes):
            raise ValueError("fonte de ciclo específico exige ano_letivo compatível com a minuta")
        return cls(protocolo=minuta.protocolo, situacao=Situacao.RESPONDIDA, texto=minuta.texto, fontes=minuta.fontes)


class RecorteV1(ModeloEstrito):
    inicio: DataHora
    fim: DataHora
    corte: DataHora
    categoria: Categoria | None
    situacao: Situacao | None
    fuso: Literal["America/Cuiaba"] = "America/Cuiaba"

    @model_validator(mode="after")
    def conferir_intervalo(self) -> Self:
        if self.fim <= self.inicio:
            raise ValueError("recorte exige inicio anterior a fim; fim é exclusivo")
        return self


class TaxaV1(ModeloEstrito):
    numerador: Contagem
    denominador: Contagem
    valor: Proporcao | None

    @model_validator(mode="after")
    def conferir_denominador(self) -> Self:
        if self.numerador > self.denominador:
            raise ValueError("numerador não pode superar denominador")
        if self.denominador == 0:
            if self.valor is not None:
                raise ValueError("taxa com denominador zero exige valor null")
        elif self.valor is None or not isclose(self.valor, self.numerador / self.denominador, rel_tol=1e-9, abs_tol=1e-12):
            raise ValueError("valor da taxa deve corresponder ao numerador/denominador")
        return self


class MedianaV1(ModeloEstrito):
    valor: NumeroNaoNegativo | None
    quantidade_validos: Contagem
    quantidade_excluidos: Contagem
    unidade: Literal["minutos"] = "minutos"

    @model_validator(mode="after")
    def conferir_amostra(self) -> Self:
        if (self.quantidade_validos == 0) != (self.valor is None):
            raise ValueError("mediana sem amostra válida exige null; amostra válida exige valor")
        return self


class VolumeDiaV1(ModeloEstrito):
    dia: DataISO
    quantidade: Contagem


class ServicoSituacaoV1(ModeloEstrito):
    categoria: Categoria
    situacao: Situacao
    quantidade: Contagem


class PendenciaMotivoV1(ModeloEstrito):
    motivo: Texto
    quantidade: Contagem


class DecisaoContagemV1(ModeloEstrito):
    decisao: DecisaoRevisao | None
    quantidade: Contagem


class TempoServicoV1(ModeloEstrito):
    categoria: Categoria
    total: MedianaV1
    ativo: MedianaV1


class IndicadoresV1(ContratoV1):
    versao_dados: Texto
    gerados_em: DataHora
    recorte: RecorteV1
    protocolos_distintos: Contagem
    recebimentos_incluindo_reenvio: Contagem
    reenvios_idempotentes: Contagem
    protocolos_entregues: Contagem
    taxa_pendencia_documental_sed10: TaxaV1
    taxa_aprovacao_individual: TaxaV1
    tempo_total: MedianaV1
    tempo_ativo: MedianaV1
    volume_por_dia: list[VolumeDiaV1]
    servico_por_situacao: list[ServicoSituacaoV1]
    pendencias_por_motivo: list[PendenciaMotivoV1]
    decisoes_individuais: list[DecisaoContagemV1]
    tempos_por_servico: list[TempoServicoV1]

    @model_validator(mode="after")
    def conferir_contagens(self) -> Self:
        if self.protocolos_entregues > self.protocolos_distintos:
            raise ValueError("entregues não pode superar protocolos distintos")
        if self.recebimentos_incluindo_reenvio != self.protocolos_distintos + self.reenvios_idempotentes:
            raise ValueError("recebimentos devem distinguir protocolos e reenvios idempotentes")
        if sum(v.quantidade for v in self.volume_por_dia) != self.protocolos_distintos:
            raise ValueError("volume por dia deve totalizar protocolos distintos no recorte")
        if sum(v.quantidade for v in self.servico_por_situacao) != self.protocolos_distintos:
            raise ValueError("serviço por situação deve totalizar protocolos distintos")
        grupos = {
            "volume_por_dia": [v.dia for v in self.volume_por_dia],
            "servico_por_situacao": [(v.categoria, v.situacao) for v in self.servico_por_situacao],
            "decisoes_individuais": [v.decisao for v in self.decisoes_individuais],
            "tempos_por_servico": [v.categoria for v in self.tempos_por_servico],
        }
        for nome, chaves in grupos.items():
            if len(chaves) != len(set(chaves)):
                raise ValueError(f"{nome} não pode repetir a mesma chave de agrupamento")

        decisoes = {v.decisao: v.quantidade for v in self.decisoes_individuais}
        if sum(decisoes.values()) != self.protocolos_distintos:
            raise ValueError("última decisão e ausência de decisão devem cobrir os protocolos do recorte")
        aprovadas = decisoes.get(DecisaoRevisao.APROVADA, 0)
        reprovadas = decisoes.get(DecisaoRevisao.REPROVADA, 0)
        taxa = self.taxa_aprovacao_individual
        if (taxa.numerador, taxa.denominador) != (aprovadas, aprovadas + reprovadas):
            raise ValueError("taxa de aprovação deve corresponder às decisões individuais declaradas")

        por_categoria: dict[Categoria, int] = {}
        entregues_por_categoria: dict[Categoria, int] = {}
        pendentes_sed10 = 0
        for linha in self.servico_por_situacao:
            por_categoria[linha.categoria] = por_categoria.get(linha.categoria, 0) + linha.quantidade
            if linha.situacao == Situacao.RESPONDIDA:
                entregues_por_categoria[linha.categoria] = linha.quantidade
            if linha.categoria == Categoria.SED10 and linha.situacao == Situacao.AGUARDANDO_COMPLEMENTACAO:
                pendentes_sed10 = linha.quantidade
        if sum(entregues_por_categoria.values()) != self.protocolos_entregues:
            raise ValueError("protocolos entregues devem corresponder à situação respondida")
        taxa_sed10 = self.taxa_pendencia_documental_sed10
        if taxa_sed10.denominador != por_categoria.get(Categoria.SED10, 0) or taxa_sed10.numerador > pendentes_sed10:
            raise ValueError("taxa documental SED10 deve usar os protocolos e pendências SED10 do recorte")

        def conferir_amostra(mediana: MedianaV1, total: int, entregues: int) -> None:
            if mediana.quantidade_validos + mediana.quantidade_excluidos != total:
                raise ValueError("amostra de mediana deve distinguir válidos e exclusões de todos os protocolos")
            if mediana.quantidade_validos > entregues:
                raise ValueError("amostra de mediana não pode superar os protocolos entregues")

        conferir_amostra(self.tempo_total, self.protocolos_distintos, self.protocolos_entregues)
        conferir_amostra(self.tempo_ativo, self.protocolos_distintos, self.protocolos_entregues)
        categorias_com_protocolos = {categoria for categoria, total in por_categoria.items() if total}
        if not categorias_com_protocolos.issubset({v.categoria for v in self.tempos_por_servico}):
            raise ValueError("tempos por serviço devem representar as categorias presentes no recorte")
        for linha in self.tempos_por_servico:
            total = por_categoria.get(linha.categoria, 0)
            entregues = entregues_por_categoria.get(linha.categoria, 0)
            conferir_amostra(linha.total, total, entregues)
            conferir_amostra(linha.ativo, total, entregues)
        if sum(v.total.quantidade_validos for v in self.tempos_por_servico) != self.tempo_total.quantidade_validos:
            raise ValueError("amostra total deve corresponder às amostras por serviço")
        if sum(v.ativo.quantidade_validos for v in self.tempos_por_servico) != self.tempo_ativo.quantidade_validos:
            raise ValueError("amostra ativa deve corresponder às amostras por serviço")
        return self


class RelatorioGerencialV1(ContratoV1):
    id: Identificador
    versao: Versao
    situacao: Literal["aguardando_revisao", "aprovada", "reprovada", "em_correcao", "publicada"]
    criado_em: DataHora
    indicadores: IndicadoresV1
    texto: Texto
    revisao: RevisaoGerencialV1 | None

    @model_validator(mode="after")
    def conferir_revisao(self) -> Self:
        _conferir_decisao_da_situacao(self.situacao, self.revisao)
        if self.revisao is not None:
            if (self.revisao.artefato_id, self.revisao.versao) != (self.id, self.versao):
                raise ValueError("revisão deve identificar o mesmo relatório e versão")
            if self.revisao.instante < self.criado_em:
                raise ValueError("revisão não pode anteceder a criação do relatório")
        return self
