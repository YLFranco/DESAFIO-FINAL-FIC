"""Contratos das consultas da fila gerencial na API07."""

from app.contracts.v1.base import DataHora, HashSHA256, Identificador, ModeloEstrito, Texto, Versao
from app.contracts.v1.models import RecorteV1, RelatorioGerencialV1


class ResumoRelatorioGerencial(ModeloEstrito):
    id: Identificador
    versao: Versao
    recorte: RecorteV1


class ListaRelatoriosGerenciais(ModeloEstrito):
    relatorios: list[ResumoRelatorioGerencial]


class LeituraVersaoGerencial(ModeloEstrito):
    artefato: RelatorioGerencialV1
    sha256: HashSHA256
    editor_id: Identificador | None = None
    justificativa_edicao: Texto | None = None
    publicada_em: DataHora | None = None
    publicada_por: Identificador | None = None


class HistoricoRelatorioGerencial(ModeloEstrito):
    versoes: list[LeituraVersaoGerencial]
