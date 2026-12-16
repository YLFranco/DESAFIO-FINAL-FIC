"""Uma única transação de leitura para identidade, coorte e histórico."""

from sqlalchemy import select

from app.contracts.v1.enums import Perfil, Situacao
from app.persistence.models import Evento, PapelUsuario, Solicitacao, Usuario
from app.persistence.repository import PermissaoPersistencia
from .engine import BaseIndicadores, HistoricoInsuficiente, PedidoBase, calcular_painel
from .events import normalizar_evento

MAX_PEDIDOS = 100_000
MAX_EVENTOS = 1_000_000


def ler_painel(database, ator, recorte, *, gerados_em):
    """Usar apenas com Actor derivado de sessão autenticada pela API06.

    A pertença ao papel é reconferida no banco; nenhuma string do cliente concede
    perfil. Um gestor recebe agregados, sem mensagens, titulares ou anexos.
    """
    with database.session() as session:
        return ler_painel_em_sessao(session, ator, recorte, gerados_em=gerados_em)


def ler_painel_em_sessao(session, ator, recorte, *, gerados_em):
    usuario = session.get(Usuario, ator.id)
    papel = session.get(PapelUsuario, (ator.id, Perfil.GESTOR))
    if usuario is None or not usuario.ativo or papel is None or Perfil.GESTOR not in ator.perfis:
        raise PermissaoPersistencia("Perfil gestor necessário para indicadores")
    where = [Solicitacao.criada_em >= recorte.inicio, Solicitacao.criada_em < recorte.fim,
             Solicitacao.criada_em < recorte.corte]
    if recorte.categoria is not None:
        where.append(Solicitacao.categoria == recorte.categoria)
    rows = list(session.scalars(select(Solicitacao).where(*where).order_by(Solicitacao.protocolo).limit(MAX_PEDIDOS + 1)))
    if len(rows) > MAX_PEDIDOS:
        raise HistoricoInsuficiente("limite_pedidos_excedido")
    brutos = list(session.scalars(select(Evento).join(Solicitacao, Evento.protocolo == Solicitacao.protocolo)
                                 .where(*where, Evento.instante < recorte.corte)
                                 .order_by(Evento.instante, Evento.id).limit(MAX_EVENTOS + 1)))
    if len(brutos) > MAX_EVENTOS:
        raise HistoricoInsuficiente("limite_eventos_excedido")
    eventos = tuple(e for row in brutos for e in normalizar_evento(str(row.id), row.protocolo, row.instante,
                                                                  row.tipo, row.detalhes, ordem=row.id))
    ultimos = {e.protocolo: e.nova for e in eventos if e.tipo == "estado"}
    for row in rows:
        # O snapshot nunca fornece situação ao cálculo. Quando ele próprio
        # já era vigente antes do corte, divergência comprova lacuna no log.
        if row.atualizada_em < recorte.corte and row.situacao != ultimos.get(row.protocolo, Situacao.RECEBIDA):
            raise HistoricoInsuficiente("estado_sem_evento_historico")
    base = BaseIndicadores(tuple(PedidoBase(r.protocolo, r.categoria, r.criada_em) for r in rows), eventos)
    # Calcular dentro da sessão garante que os fatos e o papel pertencem ao
    # mesmo snapshot. Não se consulta situacao/atualizada_em para datas passadas.
    return calcular_painel(base, recorte, gerados_em=gerados_em)
