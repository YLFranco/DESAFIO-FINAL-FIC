"""Gabarito independente QA01, reconstrução temporal e SQLite real."""

from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from threading import Event
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from sqlalchemy import event, select

from app.contracts.v1.enums import Categoria, Perfil, Situacao
from app.contracts.v1.models import RecorteV1, SolicitacaoCriarV1
from app.indicators.engine import BaseIndicadores, EventoMetrico, HistoricoInsuficiente, PedidoBase, calcular_painel
from app.indicators.events import base_de_registros, normalizar_evento
from app.indicators.sqlite import ler_painel
from app.indicators.views import montar_visoes
from app.persistence.database import Database
from app.persistence.models import Evento, PapelUsuario, Solicitacao
from app.persistence.repository import PermissaoPersistencia, RepositorioOperacional

QA = Path(__file__).parent / "qa01"
AGORA = datetime.fromisoformat("2026-12-13T00:01:00-04:00")


def recorte(**mudancas):
    dados = dict(inicio="2026-12-11T00:00:00-04:00", fim="2026-12-13T00:00:00-04:00",
                 corte="2026-12-13T00:00:00-04:00", categoria=None, situacao=None)
    dados.update(mudancas)
    return RecorteV1.model_validate(dados)


def ler_csv(nome):
    with (QA / "dados" / nome).open(encoding="utf-8-sig", newline="") as arquivo:
        return list(csv.DictReader(arquivo, delimiter=";"))


def base_qa():
    return base_de_registros(ler_csv("envios_gabarito.csv"), ler_csv("eventos_gabarito.csv"))


class MotorTests(unittest.TestCase):
    def setUp(self):
        self.base = base_qa()
        self.gabarito = json.loads((QA / "gabaritos" / "indicadores.json").read_text(encoding="utf-8"))

    def calcular(self, base=None, **filtros):
        return calcular_painel(base or self.base, recorte(**filtros), gerados_em=AGORA)

    def test_qa01_contagens_taxas_tempos_e_cinco_tabelas(self):
        resultado = self.calcular().indicadores()
        esperado = self.gabarito["esperado"]
        for nome in ("protocolos_distintos", "recebimentos_incluindo_reenvio", "reenvios_idempotentes", "protocolos_entregues"):
            self.assertEqual(getattr(resultado, nome), esperado[nome])
        self.assertEqual(resultado.taxa_pendencia_documental_sed10.model_dump(), esperado["taxa_pendencia_documental_SED10"])
        self.assertEqual(resultado.taxa_aprovacao_individual.model_dump(), esperado["taxa_aprovacao_individual"])
        self.assertEqual(resultado.tempo_total.valor, esperado["tempos_globais"]["entrega_mediana_min"])
        self.assertEqual(resultado.tempo_ativo.valor, esperado["tempos_globais"]["ativo_mediana_min"])
        self.assertEqual(resultado.tempo_ativo.quantidade_excluidos, 2)
        self.assertEqual({str(l.dia): l.quantidade for l in resultado.volume_por_dia}, esperado["volume_por_dia"])
        self.assertEqual({l.motivo: l.quantidade for l in resultado.pendencias_por_motivo}, esperado["pendencias_abertas_por_motivo"])
        situacoes = {"Respondida": "respondida", "Em correção": "em_correcao",
                     "Aguarda complemento documental": "aguardando_complementacao"}
        tabela = {(str(l.categoria), str(l.situacao)): l.quantidade for l in resultado.servico_por_situacao}
        self.assertEqual(tabela, {(c, situacoes[s]): n for c, grupo in esperado["servico_por_situacao"].items() for s, n in grupo.items()})
        for linha in resultado.tempos_por_servico:
            tempo = esperado["tempos_por_servico"][linha.categoria]
            self.assertEqual(linha.total.valor, tempo["entrega_mediana_min"])
            self.assertEqual(linha.ativo.valor, tempo["ativo_mediana_min"])

    def test_filtros_qa01_compartilhados_inclusive_recorte_vazio(self):
        for esperado in self.gabarito["recortes_de_conferencia"]:
            filtros = dict(categoria=esperado["servico"], situacao="respondida" if esperado["situacao"] else None)
            with self.subTest(recorte=esperado["id"]):
                resultado = self.calcular(**filtros).indicadores()
                self.assertEqual(resultado.protocolos_distintos, esperado["protocolos_distintos"])
                self.assertEqual(resultado.taxa_pendencia_documental_sed10.denominador, esperado["denominador_pendencia_sed10"])
                self.assertEqual(resultado.taxa_pendencia_documental_sed10.valor, esperado["taxa_de_pendencia_sed10"])
                self.assertEqual(resultado.taxa_aprovacao_individual.denominador, esperado["denominador_aprovacao"])
                self.assertEqual(resultado.taxa_aprovacao_individual.valor, esperado["taxa_de_aprovacao"])
        vazio = self.calcular(categoria="SED04", situacao="respondida").indicadores()
        self.assertIsNone(vazio.tempo_total.valor)
        self.assertEqual([l.quantidade for l in vazio.volume_por_dia], [0, 0])

    def test_corte_exclusivo_nao_usa_decisao_ou_entrega_futuras(self):
        resultado = self.calcular(corte="2026-12-11T11:50:00-04:00").indicadores()
        decisoes = {d.decisao: d.quantidade for d in resultado.decisoes_individuais}
        self.assertEqual(resultado.protocolos_entregues, 0)
        self.assertEqual(decisoes[None], 3)
        self.assertEqual(decisoes["reprovada"], 1)
        self.assertEqual(resultado.taxa_aprovacao_individual.valor, 0)
        self.assertIsNone(resultado.tempo_ativo.valor)
        # Abertura de período é inclusiva e fim é exclusivo.
        filtro = self.calcular(inicio="2026-12-11T08:30:00-04:00", fim="2026-12-11T09:30:00-04:00").indicadores()
        self.assertEqual(filtro.protocolos_distintos, 1)
        self.assertEqual(filtro.recebimentos_incluindo_reenvio, 1)

    def test_ultima_decisao_conta_uma_vez_e_desempata_por_ordem(self):
        alvo = self.base.pedidos[0].protocolo
        e = EventoMetrico("nova-decisao", alvo, AGORA - timedelta(hours=1), 900, "decisao", decisao="reprovada")
        resultado = self.calcular(BaseIndicadores(self.base.pedidos, self.base.eventos + (e,))).indicadores()
        self.assertEqual(resultado.taxa_aprovacao_individual.numerador, 1)
        self.assertEqual(resultado.taxa_aprovacao_individual.denominador, 3)

    def test_determinismo_duplicatas_identicas_nao_inflam_e_snapshot_e_imutavel(self):
        primeiro = self.calcular()
        reverso = BaseIndicadores(tuple(reversed(self.base.pedidos)), tuple(reversed(self.base.eventos)))
        self.assertEqual(primeiro.snapshot_json, self.calcular(reverso).snapshot_json)
        repetido = BaseIndicadores(self.base.pedidos + self.base.pedidos, self.base.eventos + self.base.eventos)
        self.assertEqual(primeiro.snapshot_json, self.calcular(repetido).snapshot_json)
        copia = primeiro.indicadores()
        copia.protocolos_distintos = 99
        self.assertEqual(primeiro.indicadores().protocolos_distintos, 4)

    def test_conflitos_de_identidade_nao_sao_deduplicados_silenciosamente(self):
        for base in (BaseIndicadores(self.base.pedidos + (replace(self.base.pedidos[0], categoria=Categoria.SED01),), self.base.eventos),
                     BaseIndicadores(self.base.pedidos, self.base.eventos + (replace(self.base.eventos[0], chave="outro"),))):
            with self.assertRaises(HistoricoInsuficiente):
                self.calcular(base)

    def test_tempo_ativo_sem_intervalo_tem_exclusao_justificada(self):
        sem_intervalos = replace(self.base, eventos=tuple(e for e in self.base.eventos if e.tipo not in {"inicio_ativo", "fim_ativo"}))
        painel = self.calcular(sem_intervalos)
        self.assertEqual(painel.indicadores().tempo_total.valor, 180)
        self.assertIsNone(painel.indicadores().tempo_ativo.valor)
        self.assertIn(("SED10", "ativo_intervalos_ausentes_ou_invalidos", 1), painel.exclusoes)
        self.assertIn(("SED07", "ativo_intervalos_ausentes_ou_invalidos", 1), painel.exclusoes)

    def test_intervalos_sobrepostos_nao_viram_tempo_estimado(self):
        inicio = next(e for e in self.base.eventos if e.tipo == "inicio_ativo")
        sobreposto = replace(inicio, id="intervalo-sobreposto", instante=inicio.instante + timedelta(seconds=1))
        painel = self.calcular(replace(self.base, eventos=self.base.eventos + (sobreposto,)))
        self.assertEqual(painel.indicadores().tempo_total.valor, 180)
        self.assertEqual(painel.indicadores().tempo_ativo.valor, 15)
        self.assertEqual(painel.indicadores().tempo_ativo.quantidade_validos, 1)
        self.assertIn(("SED10", "ativo_intervalos_ausentes_ou_invalidos", 1), painel.exclusoes)

    def test_recebimento_duplicado_com_marcador_errado_nao_inflama_metricas(self):
        original = self.base.eventos[0]
        errado = replace(original, id="receipt-incorreto", instante=original.instante + timedelta(seconds=1), reenvio=False)
        with self.assertRaisesRegex(HistoricoInsuficiente, "recebimento_inconsistente"):
            self.calcular(replace(self.base, eventos=self.base.eventos + (errado,)))

    def test_historico_incompleto_receipt_transicao_e_resolucao_diagnosticados(self):
        sem_receipt = replace(self.base, eventos=tuple(e for e in self.base.eventos if e.tipo != "recebimento"))
        with self.assertRaisesRegex(HistoricoInsuficiente, "recebimentos_nao_instrumentados"):
            self.calcular(sem_receipt)
        for tipo, detalhes in (("processamento_alterado", {}), ("decisao_humana_individual", {})):
            with self.assertRaises(HistoricoInsuficiente):
                normalizar_evento("1", "p", AGORA, tipo, detalhes)
        with self.assertRaisesRegex(HistoricoInsuficiente, "pendencia_nao_instrumentada"):
            normalizar_evento("1", "p", AGORA, "processamento_alterado", {
                "situacao_anterior": "em_processamento", "situacao_nova": "aguardando_complementacao"})

    def test_fuso_cuiaba_e_duracao_real_durante_horario_de_verao(self):
        # Em 2018 Cuiabá usava UTC-03; não é correto fixar UTC-04 para sempre.
        abertura = datetime.fromisoformat("2018-12-11T03:30:00+00:00")
        base = BaseIndicadores((PedidoBase("P", Categoria.SED04, abertura),), (
            EventoMetrico("R", "P", abertura, 1, "recebimento", chave="K", reenvio=False),))
        resultado = self.calcular(base, inicio="2018-12-11T00:00:00-03:00", fim="2018-12-12T00:00:00-03:00",
                                  corte="2018-12-12T00:00:00-03:00").indicadores()
        self.assertEqual(str(resultado.volume_por_dia[0].dia), "2018-12-11")
        self.assertEqual(resultado.volume_por_dia[0].quantidade, 1)

    def test_cinco_graficos_reutilizam_exatamente_as_tabelas_e_filtros(self):
        painel = self.calcular(categoria="SED10")
        saida = montar_visoes(painel)
        self.assertEqual(len(saida["visoes"]), 5)
        for visao in saida["visoes"]:
            self.assertEqual(visao["tabela"], visao["grafico"]["data"]["values"])
            self.assertEqual(visao["grafico"]["usermeta"]["versao_dados"], saida["indicadores"]["versao_dados"])
            self.assertEqual(visao["grafico"]["usermeta"]["recorte"]["categoria"], "SED10")
            self.assertNotIn("url", visao["grafico"]["data"])


def preparar_banco(caminho):
    db = Database(caminho)
    db.migrate()
    repo = RepositorioOperacional(db)
    repo.registrar_usuario("A", "Cidadão fictício", [Perfil.CIDADAO])
    repo.registrar_usuario("G", "Gestor fictício", [Perfil.GESTOR])
    repo.registrar_usuario("R", "Revisor fictício", [Perfil.REVISOR_INDIVIDUAL])
    repo.registrar_vinculo("A", "A", "estudante_maior", verificado=True)
    abertura = datetime.fromisoformat("2026-12-11T08:00:00-04:00")
    with patch("app.persistence.repository.agora", return_value=abertura):
        pedido = repo.criar_solicitacao(SolicitacaoCriarV1(titular_id="A", solicitante_id="A", vinculo="estudante_maior",
                                                        mensagem="MENSAGEM PRIVADA FICTÍCIA", categoria="SED10", ano_letivo=2027,
                                                        chave_idempotencia="K")).dados
    with db.transaction() as session:
        session.add(Evento(protocolo=pedido.protocolo, tipo="solicitacao_recebida", instante=abertura,
                           detalhes={"chave_idempotencia": "K", "reenvio": False}))
    return db, pedido


class SqliteTests(unittest.TestCase):
    def setUp(self):
        self.temporario = tempfile.TemporaryDirectory()
        self.db, self.pedido = preparar_banco(Path(self.temporario.name) / "teste.sqlite3")
        self.ator = SimpleNamespace(id="G", perfis=frozenset({Perfil.GESTOR}))

    def tearDown(self):
        self.db.close()
        self.temporario.cleanup()

    def test_sql_role_revalidado_e_leitura_sem_payload_particular(self):
        resultado = ler_painel(self.db, self.ator, recorte(), gerados_em=AGORA)
        self.assertEqual(resultado.indicadores().protocolos_distintos, 1)
        self.assertNotIn("MENSAGEM PRIVADA", resultado.snapshot_json)
        falso = SimpleNamespace(id="A", perfis=frozenset({Perfil.GESTOR}))
        with self.assertRaises(PermissaoPersistencia):
            ler_painel(self.db, falso, recorte(), gerados_em=AGORA)
        with self.db.transaction() as session:
            session.delete(session.get(PapelUsuario, ("G", Perfil.GESTOR)))
        with self.assertRaises(PermissaoPersistencia):
            ler_painel(self.db, self.ator, recorte(), gerados_em=AGORA)

    def test_sql_historico_ignora_snapshot_atual_e_eventos_no_corte(self):
        corte = datetime.fromisoformat("2026-12-11T09:00:00-04:00")
        with self.db.transaction() as session:
            pedido = session.get(Solicitacao, self.pedido.protocolo)
            pedido.situacao, pedido.atualizada_em = Situacao.EM_PROCESSAMENTO, corte
            session.add(Evento(protocolo=pedido.protocolo, tipo="processamento_alterado", instante=corte,
                               detalhes={"situacao_anterior": "recebida", "situacao_nova": "em_processamento"}))
        antes = ler_painel(self.db, self.ator, recorte(corte=corte), gerados_em=AGORA).indicadores()
        self.assertEqual(antes.servico_por_situacao[0].situacao, "recebida")
        depois = ler_painel(self.db, self.ator, recorte(corte=corte + timedelta(seconds=1)), gerados_em=AGORA).indicadores()
        self.assertEqual(depois.servico_por_situacao[0].situacao, "em_processamento")
        self.assertNotEqual(antes.versao_dados, depois.versao_dados)

    def test_sql_eventos_api07_calculam_entrega_ativo_e_resolucao_documental(self):
        def instante(hora):
            return datetime.fromisoformat("2026-12-11T" + hora + "-04:00")

        with self.db.transaction() as session:
            def adicionar(tipo, hora, detalhes):
                session.add(Evento(protocolo=self.pedido.protocolo, tipo=tipo, instante=instante(hora), detalhes=detalhes))
                session.flush()

            adicionar("processamento_alterado", "08:05:00", {"situacao_anterior": "recebida", "situacao_nova": "em_processamento"})
            adicionar("processamento_alterado", "08:15:00", {
                "situacao_anterior": "em_processamento", "situacao_nova": "aguardando_complementacao",
                "pendencia_id": "P-1", "motivo": "complementacao_documental", "pendencia_acao": "abertura"})
            adicionar("processamento_alterado", "09:05:00", {
                "situacao_anterior": "aguardando_complementacao", "situacao_nova": "em_processamento",
                "pendencia_id": "P-1", "motivo": "complementacao_documental", "pendencia_acao": "resolucao"})
            adicionar("minuta_registrada", "09:25:00", {"situacao_anterior": "em_processamento", "situacao_nova": "aguardando_revisao"})
            adicionar("decisao_humana_individual", "11:50:00", {"decisao": "aprovada"})
            adicionar("situacao_alterada", "11:50:00", {"situacao_anterior": "aguardando_revisao", "situacao_nova": "aprovada"})
            adicionar("situacao_alterada", "12:00:00", {"situacao_anterior": "aprovada", "situacao_nova": "respondida"})
            adicionar("resposta_entregue", "12:00:00", {"artefato_id": "MINUTA-FICTICIA", "versao": 1})
            pedido = session.get(Solicitacao, self.pedido.protocolo)
            pedido.situacao, pedido.atualizada_em = Situacao.RESPONDIDA, instante("12:00:00")
        resultado = ler_painel(self.db, self.ator, recorte(), gerados_em=AGORA).indicadores()
        self.assertEqual(resultado.protocolos_entregues, 1)
        self.assertEqual(resultado.tempo_total.valor, 240)
        self.assertEqual(resultado.tempo_ativo.valor, 30)
        self.assertEqual(resultado.pendencias_por_motivo, [])
        self.assertEqual(resultado.taxa_pendencia_documental_sed10.valor, 0)

    def test_sql_sem_historico_suficiente_falha_explicitamente(self):
        with self.db.transaction() as session:
            pedido = session.get(Solicitacao, self.pedido.protocolo)
            pedido.situacao = Situacao.RESPONDIDA
        with self.assertRaisesRegex(HistoricoInsuficiente, "estado_sem_evento_historico"):
            ler_painel(self.db, self.ator, recorte(), gerados_em=AGORA)

    def test_sql_receipt_concorrente_nao_mistura_snapshots(self):
        leu_pedidos, gravou_receipt = Event(), Event()

        def concorrente():
            self.assertTrue(leu_pedidos.wait(5))
            with self.db.transaction() as session:
                session.add(Evento(protocolo=self.pedido.protocolo, tipo="solicitacao_recebida",
                                   instante=self.pedido.criada_em + timedelta(minutes=1),
                                   detalhes={"chave_idempotencia": "K", "reenvio": True}))
                session.flush()
                gravou_receipt.set()

        def apos_query(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().startswith("SELECT solicitacoes.") and not leu_pedidos.is_set():
                leu_pedidos.set()
                self.assertTrue(gravou_receipt.wait(5))

        event.listen(self.db.engine, "after_cursor_execute", apos_query)
        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                futuro = executor.submit(concorrente)
                primeiro = ler_painel(self.db, self.ator, recorte(), gerados_em=AGORA).indicadores()
                futuro.result(timeout=10)
            segundo = ler_painel(self.db, self.ator, recorte(), gerados_em=AGORA).indicadores()
        finally:
            event.remove(self.db.engine, "after_cursor_execute", apos_query)
        self.assertEqual(primeiro.recebimentos_incluindo_reenvio, 1)
        self.assertEqual(segundo.recebimentos_incluindo_reenvio, 2)
        self.assertNotEqual(primeiro.versao_dados, segundo.versao_dados)


if __name__ == "__main__":
    unittest.main()
