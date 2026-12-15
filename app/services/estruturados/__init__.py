"""DAT01: leitura local de dados particulares, sem publicação ou indexação."""

from .leitura import LimitesLeitura, extrair_entrada, extrair_lote, extrair_texto_digitado

__all__ = ["LimitesLeitura", "extrair_entrada", "extrair_lote", "extrair_texto_digitado"]
