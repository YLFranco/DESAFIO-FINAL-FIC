"""Autorizacao por identidade e vinculo verificado, em cada leitura/escrita."""

from sqlalchemy import select

from app.contracts.v1.enums import Perfil
from app.persistence.models import Solicitacao, VinculoUsuario
from .auth import AcessoRecusado, _actor


def autorizar_solicitacao(session, pessoa, protocolo, *, escrita=False, permitir_revisor=True):
    pessoa = _actor(session, pessoa.id)
    pedido = session.get(Solicitacao, protocolo)
    if pedido is not None:
        if not escrita and permitir_revisor and Perfil.REVISOR_INDIVIDUAL in pessoa.perfis:
            return pedido
        if Perfil.CIDADAO in pessoa.perfis and pessoa.id in {pedido.titular_id, pedido.solicitante_id}:
            vinculo = session.get(VinculoUsuario, (pedido.titular_id, pedido.solicitante_id, pedido.vinculo))
            if vinculo is not None and vinculo.ativo and vinculo.verificado:
                return pedido
    # Mesmo resultado para recurso inexistente e recurso de outra pessoa.
    raise AcessoRecusado("Recurso nao encontrado para este usuario.", 404)


def listar_solicitacoes(database, pessoa, *, permitir_revisor=True):
    with database.session() as session:
        pessoa = _actor(session, pessoa.id)
        query = select(Solicitacao).order_by(Solicitacao.criada_em, Solicitacao.protocolo)
        if not permitir_revisor or Perfil.REVISOR_INDIVIDUAL not in pessoa.perfis:
            if Perfil.CIDADAO not in pessoa.perfis:
                raise AcessoRecusado("Perfil sem acesso a solicitacoes individuais.", 403)
            query = query.where((Solicitacao.titular_id == pessoa.id) | (Solicitacao.solicitante_id == pessoa.id))
        resultados = []
        for row in session.scalars(query):
            try:
                autorizar_solicitacao(session, pessoa, row.protocolo, permitir_revisor=permitir_revisor)
            except AcessoRecusado:
                continue
            resultados.append(row.protocolo)
        return resultados
