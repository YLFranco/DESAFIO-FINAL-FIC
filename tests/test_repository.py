"""Persistencia operacional em arquivo real, concorrencia e rollback de efeitos."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from importlib.resources import files
import json
from pathlib import Path
import tempfile
from threading import Barrier
import unittest

from sqlalchemy import select

from app.contracts.v1 import (
    AnexoV1, ExtracaoV1, MinutaIndividualV1, RelatorioGerencialV1,
    RespostaPublicaV1, RevisaoGerencialV1, RevisaoIndividualV1, SolicitacaoCriarV1,
)
from app.contracts.v1.enums import DecisaoRevisao, Perfil, Vinculo
from app.persistence.database import Database
from app.persistence.models import ContadorProtocolo, Usuario
from app.persistence.repository import (
    ConflitoPersistencia, PermissaoPersistencia, PersistenciaError,
    RegistroNaoEncontrado, RepositorioOperacional, VinculoInvalido,
)


def exemplo(nome):
    return json.loads(files("app.examples").joinpath("v1", nome + ".json").read_text(encoding="utf-8"))


class RepositorioTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "operacional.db"
        self.db = Database(self.path)
        self.db.migrate()
        self.repo = RepositorioOperacional(self.db)
        for identifier, profiles in (
            ("A", [Perfil.CIDADAO]), ("B", [Perfil.CIDADAO]),
            ("REP", [Perfil.CIDADAO]), ("R", [Perfil.REVISOR_INDIVIDUAL]),
            ("G", [Perfil.GESTOR]),
        ):
            self.repo.registrar_usuario(identifier, "Pessoa ficticia " + identifier, profiles)
        self.repo.registrar_vinculo("A", "A", Vinculo.ESTUDANTE_MAIOR, verificado=True)
        self.repo.registrar_vinculo("B", "B", Vinculo.ESTUDANTE_MAIOR, verificado=True)
        self.repo.registrar_vinculo("A", "REP", Vinculo.RESPONSAVEL_LEGAL, verificado=True)
        self.repo.registrar_vinculo("A", "B", Vinculo.REPRESENTANTE, verificado=False)

    def tearDown(self):
        self.db.close()
        self.directory.cleanup()

    def entrada(self, chave="pedido-1", titular="A", solicitante=None, **changes):
        data = dict(
            titular_id=titular, solicitante_id=solicitante or titular,
            vinculo=Vinculo.ESTUDANTE_MAIOR,
            mensagem="DADO FICTICIO. Conferir documentos sem confirmar matricula.",
            categoria="SED10", ano_letivo=2027, chave_idempotencia=chave,
        )
        data.update(changes)
        return SolicitacaoCriarV1.model_validate(data)

    def pedido(self, chave="pedido-1", titular="A", **changes):
        return self.repo.criar_solicitacao(self.entrada(chave, titular, **changes)).dados

    def anexo(self, pedido, identifier="ANEXO-1", **changes):
        data = exemplo("anexo")
        data.update(id=identifier, protocolo=pedido.protocolo,
                    recebido_em=pedido.criada_em + timedelta(seconds=1))
        data.update(changes)
        return AnexoV1.model_validate(data)

    def minuta(self, pedido, identifier="MINUTA-1", versao=1, **changes):
        data = exemplo("minuta_individual")
        data.update(id=identifier, protocolo=pedido.protocolo, versao=versao,
                    categoria=pedido.categoria, ano_letivo=pedido.ano_letivo,
                    criada_em=pedido.criada_em + timedelta(seconds=2))
        data.update(changes)
        return MinutaIndividualV1.model_validate(data)

    def revisao(self, minuta, revisor="R", decisao=DecisaoRevisao.APROVADA):
        return RevisaoIndividualV1(
            artefato_id=minuta.id, protocolo=minuta.protocolo, versao=minuta.versao,
            decisao=decisao, revisor_id=revisor,
            instante=minuta.criada_em + timedelta(seconds=1),
            justificativa="Conferencia ficticia da versao exata.",
        )

    def aprovar(self, pedido, identifier="MINUTA-1", versao=1):
        minuta = self.minuta(pedido, identifier, versao)
        self.repo.salvar_minuta(minuta)
        self.repo.salvar_revisao_individual(self.revisao(minuta))
        return self.repo.obter_minuta(identifier, versao)

    def relatorio(self, identifier="RELATORIO-1", versao=1):
        data = exemplo("relatorio_gerencial")
        data.update(id=identifier, versao=versao)
        return RelatorioGerencialV1.model_validate(data)

    def revisao_gerencial(self, relatorio, revisor="G", decisao=DecisaoRevisao.APROVADA):
        return RevisaoGerencialV1(
            artefato_id=relatorio.id, versao=relatorio.versao, decisao=decisao,
            revisor_id=revisor, instante=relatorio.criado_em + timedelta(seconds=1),
            justificativa="Conferencia gerencial ficticia independente.",
        )

    def entregar(self, pedido, minuta, chave="entrega-1", titular=None, repo=None):
        return (repo or self.repo).entregar_individual(
            pedido.protocolo, minuta.id, minuta.versao, chave,
            titular_id=titular or pedido.titular_id,
        )

    def reiniciar(self):
        self.db.close()
        self.db = Database(self.path)
        self.db.migrate()
        self.repo = RepositorioOperacional(self.db)

    def test_criacao_reenvio_e_reinicio_preservam_resultado_e_fuso(self):
        entrada = self.entrada()
        primeira = self.repo.criar_solicitacao(entrada)
        eventos = self.repo.listar_eventos(primeira.dados.protocolo)
        self.assertFalse(primeira.repetida)
        self.assertRegex(primeira.dados.protocolo, r"^LAB-EDU-[0-9]{4,}$")
        self.assertIsNotNone(primeira.dados.criada_em.utcoffset())
        self.reiniciar()
        segunda = self.repo.criar_solicitacao(entrada)
        self.assertTrue(segunda.repetida)
        self.assertEqual(segunda.dados.model_dump(), primeira.dados.model_dump())
        self.assertEqual(self.repo.obter_solicitacao(primeira.dados.protocolo), primeira.dados)
        self.assertEqual(self.repo.listar_eventos(primeira.dados.protocolo), eventos)

    def test_chave_repetida_com_payload_divergente_conflita(self):
        pedido = self.pedido()
        eventos = self.repo.listar_eventos(pedido.protocolo)
        with self.assertRaises(ConflitoPersistencia):
            self.repo.criar_solicitacao(self.entrada(mensagem="Outro conteudo ficticio."))
        self.assertEqual(self.repo.obter_solicitacao(pedido.protocolo), pedido)
        self.assertEqual(self.repo.listar_eventos(pedido.protocolo), eventos)

    def test_chave_e_escopada_por_titular_e_nao_pelo_hash_do_arquivo(self):
        a = self.pedido("mesma-chave", "A")
        b = self.pedido("mesma-chave", "B")
        outro_a = self.pedido("outro-pedido", "A")
        self.assertEqual(len({a.protocolo, b.protocolo, outro_a.protocolo}), 3)
        anexo_a = self.repo.adicionar_anexo(self.anexo(a, "ANEXO-A"))
        anexo_b = self.repo.adicionar_anexo(self.anexo(b, "ANEXO-B"))
        self.assertEqual(anexo_a.sha256, anexo_b.sha256)
        self.assertNotEqual(anexo_a.protocolo, anexo_b.protocolo)
        self.assertEqual(self.repo.obter_anexo("ANEXO-A"), anexo_a)
        self.assertEqual(self.repo.obter_anexo("ANEXO-B"), anexo_b)

    def test_participantes_exigem_cadastro_e_vinculo_confirmado(self):
        with self.assertRaises(PersistenciaError):
            self.repo.criar_solicitacao(self.entrada(titular="DESCONHECIDO"))
        with self.assertRaises(VinculoInvalido):
            self.repo.criar_solicitacao(self.entrada(solicitante="B", vinculo=Vinculo.REPRESENTANTE))
        with self.assertRaises(VinculoInvalido):
            self.repo.criar_solicitacao(self.entrada(solicitante="REP", vinculo=Vinculo.ESTUDANTE_MAIOR))
        representante = self.repo.criar_solicitacao(
            self.entrada(solicitante="REP", vinculo=Vinculo.RESPONSAVEL_LEGAL),
        ).dados
        self.assertEqual(representante.solicitante_id, "REP")
        self.assertEqual(representante.titular_id, "A")

    def test_recursos_ausentes_nao_viram_registros_orfaos(self):
        with self.assertRaises(RegistroNaoEncontrado):
            self.repo.obter_solicitacao("LAB-EDU-9999")
        pedido = self.pedido()
        with self.assertRaises(PersistenciaError):
            self.repo.adicionar_anexo(self.anexo(pedido, protocolo="LAB-EDU-9999"))
        with self.assertRaises(RegistroNaoEncontrado):
            self.repo.obter_anexo("ANEXO-1")
        with self.assertRaises(PersistenciaError):
            self.repo.salvar_extracao(ExtracaoV1.model_validate(exemplo("extracao")))

    def test_anexo_e_extracao_preservam_origem_e_null_apos_reinicio(self):
        pedido = self.pedido()
        anexo = self.repo.adicionar_anexo(self.anexo(pedido, "QA-ENT-09"))
        extracao = ExtracaoV1.model_validate(exemplo("extracao"))
        self.repo.salvar_extracao(extracao)
        self.reiniciar()
        self.assertEqual(self.repo.obter_anexo(anexo.id), anexo)
        recuperada = self.repo.obter_extracao(extracao.id)
        self.assertEqual(recuperada, extracao)
        self.assertIsNone(recuperada.campos[0].valor)
        self.assertEqual(recuperada.campos[0].origem.anexo_id, anexo.id)

    def test_minuta_nao_pode_mudar_o_ciclo_da_solicitacao(self):
        pedido = self.pedido()
        with self.assertRaises(ConflitoPersistencia):
            self.repo.salvar_minuta(self.minuta(pedido, ano_letivo=2026))
        self.assertEqual(self.repo.obter_solicitacao(pedido.protocolo).ano_letivo, 2027)

    def test_decisao_e_imutavel_e_nova_versao_exige_nova_aprovacao(self):
        pedido = self.pedido()
        v1 = self.aprovar(pedido)
        self.assertEqual(v1.situacao, "aprovada")
        with self.assertRaises(ConflitoPersistencia):
            self.repo.salvar_revisao_individual(self.revisao(v1, decisao=DecisaoRevisao.REPROVADA))
        with self.assertRaises(ConflitoPersistencia):
            self.repo.salvar_minuta(self.minuta(pedido, texto="Tentativa de sobrescrever."))
        v2 = self.minuta(pedido, versao=2, texto="Nova versao ficticia, ainda sem revisao.")
        self.repo.salvar_minuta(v2)
        with self.assertRaises(ConflitoPersistencia):
            self.entregar(pedido, v2)
        self.assertEqual(self.repo.obter_minuta(v1.id, 1), v1)
        self.assertIsNone(self.repo.obter_minuta(v2.id, 2).revisao)

    def test_revisao_de_outro_protocolo_ou_perfil_e_rejeitada(self):
        pedido = self.pedido()
        outro = self.pedido("pedido-2")
        minuta = self.minuta(pedido)
        self.repo.salvar_minuta(minuta)
        revisao = self.revisao(minuta)
        divergente = RevisaoIndividualV1.model_validate(dict(revisao.model_dump(), protocolo=outro.protocolo))
        with self.assertRaises(RegistroNaoEncontrado):
            self.repo.salvar_revisao_individual(divergente)
        with self.assertRaises(PermissaoPersistencia):
            self.repo.salvar_revisao_individual(self.revisao(minuta, revisor="G"))
        self.assertIsNone(self.repo.obter_minuta(minuta.id, minuta.versao).revisao)

    def test_entrega_valida_titular_e_versao_aprovada(self):
        pedido = self.pedido()
        minuta = self.minuta(pedido)
        self.repo.salvar_minuta(minuta)
        with self.assertRaises(ConflitoPersistencia):
            self.entregar(pedido, minuta)
        self.repo.salvar_revisao_individual(self.revisao(minuta))
        with self.assertRaises(PermissaoPersistencia):
            self.entregar(pedido, minuta, titular="B")
        resultado = self.entregar(pedido, minuta)
        self.assertFalse(resultado.repetida)
        publica = RespostaPublicaV1.model_validate(resultado.dados["resposta"])
        self.assertEqual(publica.protocolo, pedido.protocolo)
        self.assertEqual(publica.texto, minuta.texto)
        self.assertEqual(self.repo.obter_solicitacao(pedido.protocolo).situacao, "respondida")

    def test_entrega_repetida_com_outra_chave_nao_duplica_efeito(self):
        pedido = self.pedido("mesma-chave")
        minuta = self.aprovar(pedido)
        primeira = self.entregar(pedido, minuta, "mesma-chave")
        eventos = self.repo.listar_eventos(pedido.protocolo)
        self.reiniciar()
        mesma = self.entregar(pedido, minuta, "mesma-chave")
        outra = self.entregar(pedido, minuta, "outra-chave")
        self.assertTrue(mesma.repetida)
        self.assertTrue(outra.repetida)
        self.assertEqual(mesma.dados, primeira.dados)
        self.assertEqual(outra.dados, primeira.dados)
        self.assertEqual(self.repo.listar_eventos(pedido.protocolo), eventos)

    def test_falhas_na_criacao_fazem_rollback_inclusive_da_idempotencia(self):
        for checkpoint in ("apos_solicitacao", "apos_evento", "apos_idempotencia"):
            with self.subTest(checkpoint=checkpoint):
                entrada = self.entrada("falha-" + checkpoint)
                antes = len(self.repo.listar_eventos())

                def falhar(etapa):
                    if etapa == checkpoint:
                        raise RuntimeError("falha sintetica apos flush")

                falho = RepositorioOperacional(self.db, fault_hook=falhar)
                with self.assertRaisesRegex(RuntimeError, "falha sintetica"):
                    falho.criar_solicitacao(entrada)
                self.assertEqual(len(self.repo.listar_eventos()), antes)
                resultado = self.repo.criar_solicitacao(entrada)
                self.assertFalse(resultado.repetida)
                self.assertEqual(len(self.repo.listar_eventos(resultado.dados.protocolo)), 1)
                self.assertTrue(self.repo.criar_solicitacao(entrada).repetida)

    def test_falhas_na_entrega_preservam_estado_e_permitem_retry_unico(self):
        for checkpoint in ("apos_entrega", "apos_evento", "apos_idempotencia"):
            with self.subTest(checkpoint=checkpoint):
                pedido = self.pedido("pedido-" + checkpoint)
                minuta = self.aprovar(pedido, "MINUTA-" + checkpoint)
                antes = self.repo.obter_solicitacao(pedido.protocolo)
                eventos = self.repo.listar_eventos(pedido.protocolo)

                def falhar(etapa):
                    if etapa == checkpoint:
                        raise RuntimeError("falha sintetica de entrega")

                falho = RepositorioOperacional(self.db, fault_hook=falhar)
                with self.assertRaisesRegex(RuntimeError, "falha sintetica"):
                    self.entregar(pedido, minuta, "chave-" + checkpoint, repo=falho)
                self.assertEqual(self.repo.obter_solicitacao(pedido.protocolo), antes)
                self.assertEqual(self.repo.listar_eventos(pedido.protocolo), eventos)
                primeira = self.entregar(pedido, minuta, "chave-" + checkpoint)
                segunda = self.entregar(pedido, minuta, "chave-" + checkpoint)
                self.assertFalse(primeira.repetida)
                self.assertTrue(segunda.repetida)
                self.assertEqual(primeira.dados, segunda.dados)
                self.assertEqual(len(self.repo.listar_eventos(pedido.protocolo)), len(eventos) + 1)

    def test_dois_processadores_com_mesma_chave_obtem_um_pedido(self):
        barreira = Barrier(2)
        entrada = self.entrada("concorrente")

        def criar():
            db = Database(self.path)
            try:
                repo = RepositorioOperacional(db)
                barreira.wait(timeout=10)
                return repo.criar_solicitacao(entrada)
            finally:
                db.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(lambda _: criar(), range(2)))
        self.assertEqual(resultados[0].dados, resultados[1].dados)
        self.assertEqual(sum(not r.repetida for r in resultados), 1)
        self.assertEqual(len(self.repo.listar_eventos(resultados[0].dados.protocolo)), 1)

    def test_criacoes_concorrentes_distintas_nao_colidem_protocolo(self):
        barreira = Barrier(4)

        def criar(number):
            db = Database(self.path)
            try:
                repo = RepositorioOperacional(db)
                barreira.wait(timeout=10)
                return repo.criar_solicitacao(self.entrada(f"concorrente-{number}")).dados
            finally:
                db.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            resultados = list(pool.map(criar, range(4)))
        self.assertEqual(len({r.protocolo for r in resultados}), 4)
        self.assertTrue(all(r.titular_id == "A" for r in resultados))

    def test_contador_nao_trunca_protocolo_apos_quatro_digitos(self):
        self.pedido("inicial")
        with self.db.transaction() as session:
            contador = session.scalar(select(ContadorProtocolo))
            self.assertIsNotNone(contador)
            contador.valor = 9998
        penultimo = self.pedido("penultimo")
        ultimo = self.pedido("ultimo")
        self.assertEqual(penultimo.protocolo, "LAB-EDU-9999")
        self.assertEqual(ultimo.protocolo, "LAB-EDU-10000")
        self.reiniciar()
        self.assertEqual(self.repo.obter_solicitacao(ultimo.protocolo), ultimo)

    def test_usuario_inativo_nao_recebe_resultado_de_reenvio(self):
        entrada = self.entrada()
        self.repo.criar_solicitacao(entrada)
        with self.db.transaction() as session:
            session.get(Usuario, "A").ativo = False
        with self.assertRaises(PermissaoPersistencia):
            self.repo.criar_solicitacao(entrada)

    def test_duas_entregas_concorrentes_tornam_um_unico_efeito(self):
        pedido = self.pedido()
        minuta = self.aprovar(pedido)
        antes = self.repo.listar_eventos(pedido.protocolo)
        barreira = Barrier(2)

        def entregar(number):
            db = Database(self.path)
            try:
                repo = RepositorioOperacional(db)
                barreira.wait(timeout=10)
                return self.entregar(pedido, minuta, f"concorrente-{number}", repo=repo)
            finally:
                db.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(entregar, range(2)))
        self.assertEqual(sum(not r.repetida for r in resultados), 1)
        self.assertEqual(resultados[0].dados, resultados[1].dados)
        self.assertEqual(len(self.repo.listar_eventos(pedido.protocolo)), len(antes) + 1)

    def test_minutas_e_relatorios_tem_revisoes_e_entregas_independentes(self):
        pedido = self.pedido()
        minuta = self.aprovar(pedido, "ARTEFATO-COMPARTILHADO")
        relatorio = self.relatorio("ARTEFATO-COMPARTILHADO")
        self.repo.salvar_relatorio(relatorio)
        with self.assertRaises(PermissaoPersistencia):
            self.repo.salvar_revisao_gerencial(self.revisao_gerencial(relatorio, revisor="R"))
        with self.assertRaises(ConflitoPersistencia):
            self.repo.publicar_gerencial(relatorio.id, 1, "publicar-1", ator_id="G")
        revisao = self.revisao_gerencial(relatorio)
        self.repo.salvar_revisao_gerencial(revisao)
        entregue = self.entregar(pedido, minuta)
        publicado = self.repo.publicar_gerencial(relatorio.id, 1, "publicar-1", ator_id="G")
        repetido = self.repo.publicar_gerencial(relatorio.id, 1, "publicar-2", ator_id="G")
        self.assertFalse(publicado.repetida)
        self.assertTrue(repetido.repetida)
        self.assertEqual(publicado.dados, repetido.dados)
        self.assertEqual(RelatorioGerencialV1.model_validate(publicado.dados["relatorio"]).id, relatorio.id)
        self.assertEqual(entregue.dados["resposta"]["protocolo"], pedido.protocolo)
        self.reiniciar()
        self.assertEqual(self.repo.obter_minuta(minuta.id, 1).revisao.revisor_id, "R")
        self.assertEqual(self.repo.obter_relatorio(relatorio.id, 1).revisao.revisor_id, "G")


if __name__ == "__main__":
    unittest.main()
