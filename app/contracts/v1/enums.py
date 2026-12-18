"""Vocabulário do contrato v1, derivado das decisões D01–D15 da CTX01."""

from enum import StrEnum

ANO_LETIVO_ATIVO = 2027  # CTX01, D05


class Categoria(StrEnum):
    SED01 = "SED01"
    SED02 = "SED02"
    SED03 = "SED03"
    SED04 = "SED04"
    SED05 = "SED05"
    SED06 = "SED06"
    SED07 = "SED07"
    SED08 = "SED08"
    SED09 = "SED09"
    SED10 = "SED10"
    NAO_CLASSIFICADA = "NAO_CLASSIFICADA"


class Situacao(StrEnum):
    RECEBIDA = "recebida"
    EM_PROCESSAMENTO = "em_processamento"
    AGUARDANDO_COMPLEMENTACAO = "aguardando_complementacao"
    AGUARDANDO_REVISAO = "aguardando_revisao"
    APROVADA = "aprovada"
    REPROVADA = "reprovada"
    EM_CORRECAO = "em_correcao"
    RESPONDIDA = "respondida"
    ERRO_PROCESSAMENTO = "erro_processamento"


class Perfil(StrEnum):
    CIDADAO = "cidadao"
    REVISOR_INDIVIDUAL = "revisor_individual"
    GESTOR = "gestor"
    CURADOR = "curador"


class EstadoFonte(StrEnum):
    PENDENTE_VALIDACAO = "PENDENTE_VALIDACAO"
    APROVADO = "APROVADO"
    HISTORICO = "HISTORICO"
    RESTRITO = "RESTRITO"
    EXCLUIDO = "EXCLUIDO"


class Vinculo(StrEnum):
    ESTUDANTE_MAIOR = "estudante_maior"
    RESPONSAVEL_LEGAL = "responsavel_legal"
    REPRESENTANTE = "representante"


class FormatoEntrada(StrEnum):
    TEXTO = "texto"
    AUDIO = "audio"
    PDF_TEXTUAL = "pdf_textual"
    PDF_DIGITALIZADO = "pdf_digitalizado"
    DOCX = "docx"
    JSON = "json"
    XLSX = "xlsx"
    CSV = "csv"


class EstadoCampo(StrEnum):
    APRESENTADO_LEGIVEL = "apresentado_legivel"
    AUSENTE_NO_MATERIAL = "ausente_no_material"
    ILEGIVEL = "ilegivel"
    NAO_APLICAVEL = "nao_aplicavel"
    A_CONFIRMAR = "a_confirmar"


class DecisaoRevisao(StrEnum):
    APROVADA = "aprovada"
    REPROVADA = "reprovada"
    SOLICITAR_CORRECAO = "solicitar_correcao"
    SOLICITAR_COMPLEMENTACAO = "solicitar_complementacao"


class ErroCodigo(StrEnum):
    VALIDACAO_CONTRATO = "VALIDACAO_CONTRATO"
    JSON_INVALIDO = "JSON_INVALIDO"
    CONTRATO_NAO_ENCONTRADO = "CONTRATO_NAO_ENCONTRADO"
    ROTA_NAO_ENCONTRADA = "ROTA_NAO_ENCONTRADA"
    METODO_NAO_PERMITIDO = "METODO_NAO_PERMITIDO"
    ERRO_INTERNO = "ERRO_INTERNO"
    ARQUIVO_INVALIDO = "ARQUIVO_INVALIDO"
    EXTRACAO_INCOMPLETA = "EXTRACAO_INCOMPLETA"
    FONTE_INDISPONIVEL = "FONTE_INDISPONIVEL"
    VERSAO_DIVERGENTE = "VERSAO_DIVERGENTE"
