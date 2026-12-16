"""Orientações estáticas conferidas pelo curador durante a integração da IA05."""

from typing import Annotated

from pydantic import Field, StringConstraints

from app.contracts.v1.base import ModeloEstrito
from app.contracts.v1.enums import Categoria, EstadoFonte
from app.contracts.v1.models import FonteV1, RespostaRAGV1


class Orientacao(ModeloEstrito):
    categoria: Categoria
    fonte: FonteV1
    texto: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=4000)]


class Orientacoes(ModeloEstrito):
    itens: Annotated[list[Orientacao], Field(max_length=100)]

    @classmethod
    def ler(cls, caminho):
        if caminho is None:
            return cls(itens=[])
        with caminho.open("rb") as arquivo:
            dados = arquivo.read(512 * 1024 + 1)
        if len(dados) > 512 * 1024:
            raise ValueError("Catálogo de orientações excede 512 KiB.")
        return cls.model_validate_json(dados)

    def consultar(self, categoria, ano_letivo):
        """Consulta parametrizada só por categoria/ciclo. Nenhum texto de anexo ou pedido."""
        candidatas = [item for item in self.itens if item.categoria == categoria
                      and item.fonte.estado == EstadoFonte.APROVADO
                      and item.fonte.ano_letivo in (None, ano_letivo)]
        fontes = list({item.fonte.id: item.fonte for item in candidatas}.values())
        textos = {item.texto for item in candidatas}
        if len(textos) > 1:
            return RespostaRAGV1(
                resultado="conflito", texto="Há orientações divergentes que exigem conferência.",
                fontes=fontes, ano_letivo=ano_letivo, requer_revisao=True,
            )
        if not textos:
            return RespostaRAGV1(
                resultado="sem_evidencia", texto="A orientação para este serviço e ciclo exige conferência.",
                fontes=[], ano_letivo=ano_letivo, requer_revisao=True,
            )
        return RespostaRAGV1(
            resultado="fundamentada", texto=candidatas[0].texto,
            fontes=fontes, ano_letivo=ano_letivo, requer_revisao=True,
        )
