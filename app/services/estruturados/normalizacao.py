"""Regras técnicas explícitas; não classificam pedidos nem decidem direitos."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
import math
import re
import unicodedata


def chave(texto: str) -> str:
    normal = unicodedata.normalize("NFKD", texto.strip().casefold())
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in normal if not unicodedata.combining(c)))


ALIASES = {
    "referencia": {"referencia"},
    "categoria": {"categoria", "servico", "servicosolicitado", "servicodeteste", "categoriadeteste"},
    "ano_letivo": {"anoletivo", "ciclo", "cicloletivo"},
    "estudante_id": {"estudanteid", "estudante", "estudantedeteste", "identificadordeteste"},
    "endereco": {"endereco", "enderecosimulado"},
}
DESTINOS = {alias: nome for nome, aliases in ALIASES.items() for alias in aliases}


def valor_json(valor):
    """Datas e durações nativas de Excel são ISO; preservar sua precisão disponível."""
    if isinstance(valor, (datetime, date, time)):
        return valor.isoformat()
    if isinstance(valor, timedelta):
        # Segundos de duração, sem inferir uma data ou perder dias/sinal por wrap de horário.
        micros = (valor.days * 86_400 + valor.seconds) * 1_000_000 + valor.microseconds
        segundos, fracao = divmod(abs(micros), 1_000_000)
        texto = f"{segundos}.{fracao:06d}".rstrip("0") if fracao else str(segundos)
        return f"{'-' if micros < 0 else ''}PT{texto}S"
    if isinstance(valor, float) and not math.isfinite(valor):
        raise ValueError("Número não finito não é um valor JSON válido.")
    return valor


def normalizar(nome: str, bruto):
    """Retorna (valor, problema); valor inválido é preservado para conferência."""
    # Excel pode converter um literal como 1e309 em infinito. Nao e possivel
    # representa-lo em JSON nem recuperar daqui o literal original; a origem
    # permite conferir os bytes preservados sem perder as demais celulas.
    if isinstance(bruto, float) and not math.isfinite(bruto):
        return None, "numero_nao_finito"
    valor = bruto.strip() if isinstance(bruto, str) else valor_json(bruto)
    if valor is None or valor == "":
        return None, None
    if nome == "ano_letivo":
        if isinstance(valor, str) and re.fullmatch(r"[0-9]{1,4}", valor):
            valor = int(valor)
        if type(valor) is not int or not 1 <= valor <= 9999:
            return valor, "tipo_invalido"
    elif nome == "categoria":
        if not isinstance(valor, str) or not re.fullmatch(r"SED(?:0[1-9]|10)|NAO_CLASSIFICADA", valor.upper()):
            return valor, "categoria_invalida"
        valor = valor.upper()
    elif nome in {"referencia", "estudante_id", "endereco"}:
        if not isinstance(valor, str) or isinstance(bruto, timedelta):
            return valor, "tipo_invalido"
    return valor, None
