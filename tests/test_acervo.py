"""Aprovações exclusivamente sintéticas, sem documentos reais."""
import csv
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

RAIZ = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(RAIZ))

from scripts.validar_acervo import (
    CAMPOS, CAMPOS_CONFLITOS, CAMPOS_MANIFESTO, CAMPOS_REFERENCIAS, validar,
)

ACERVO = RAIZ / 'acervo'
SCRIPT = RAIZ / 'scripts' / 'validar_acervo.py'
DATA_EXECUCAO = date(2026, 12, 12)
SEM_APROVACAO = dict(responsavel_autorizacao='', data_autorizacao='', justificativa_autorizacao='')

class TestAcervo(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.dados = {'teste.pdf': b'exemplo'}
        self.f = dict.fromkeys(CAMPOS.split(), 'exemplo')
        self.f.update(id_fonte='F99', classificacao='NORMA', situacao_coleta='LOCAL',
                      formato='PDF', tipo_copia='PDF_ORIGINAL', data_coleta='01/12/2026',
                      arquivo_local='teste.pdf', ano_letivo='2027', versao='v1',
                      sha256=hashlib.sha256(b'exemplo').hexdigest(), servicos='SED10',
                      url_origem='https://example.org', status_autorizacao='APROVADO',
                      responsavel_autorizacao='Curador sintético', data_autorizacao='2026-12-01',
                      justificativa_autorizacao='Somente teste', fontes_relacionadas='')
        self.fontes = [self.f]
        self.manifesto = [dict(id_fonte='F99', caminho_zip='teste.pdf', nome_original='teste.pdf',
                               formato='PDF', bytes='7', sha256=self.f['sha256'], classificacao='NORMA')]
        self.conflitos = []
        self.referencias = []

    def gravar_csvs(self):
        tabelas = [
            ('inventario_fontes', CAMPOS, self.fontes),
            ('manifesto_arquivos', CAMPOS_MANIFESTO, self.manifesto),
            ('conflitos_fontes', CAMPOS_CONFLITOS, self.conflitos),
            ('referencias', CAMPOS_REFERENCIAS, self.referencias),
        ]
        for nome, campos, linhas in tabelas:
            with (self.raiz / (nome + '.csv')).open('w', encoding='utf-8', newline='') as f:
                w = csv.DictWriter(f, campos.split())
                w.writeheader()
                w.writerows(linhas)

    def executar(self, *, estrutural=False, **mudancas):
        self.f.update(mudancas)
        self.gravar_csvs()
        if estrutural:
            return validar(self.raiz, data_execucao=DATA_EXECUCAO)
        with ZipFile(BytesIO(), 'w') as z:
            for p, b in self.dados.items():
                z.writestr(p, b)
            return validar(self.raiz, z, data_execucao=DATA_EXECUCAO)

    def adicionar_referencia(self, dados=b'Pesquisa: `https://example.org/ato`\nOutra linha\n'):
        self.dados['pesquisa.md'] = dados
        self.manifesto.append(dict(id_fonte='P08', caminho_zip='pesquisa.md',
                                   nome_original='pesquisa.md', formato='MD', bytes=str(len(dados)),
                                   sha256=hashlib.sha256(dados).hexdigest(), classificacao='PESQUISA_EQUIPE'))
        referencia = dict(id_fonte='R105', url_origem='https://example.org/ato',
                          ocorrencias='P08@1', situacao_coleta='LINK', status_autorizacao='PENDENTE_VALIDACAO',
                          tipo='NORMA', orgao='Instituição sintética', fonte_relacionada='F99')
        self.referencias.append(referencia)
        return referencia

    def bloqueado(self, erro=True, **mudancas):
        r = self.executar(**mudancas)
        self.assertEqual([], r['elegiveis'])
        self.assertEqual(erro, bool(r['erros']), r)

    def test_aprovada(self):
        self.assertEqual(['F99'], self.executar()['elegiveis'])

    def test_pendente_valida(self):
        self.bloqueado(False, status_autorizacao='PENDENTE_VALIDACAO', **SEM_APROVACAO)

    def test_duplicada(self):
        self.fontes.append(self.f.copy())
        self.bloqueado()

    def test_ausente(self):
        self.dados.clear()
        self.bloqueado()

    def test_integridade(self):
        self.dados['teste.pdf'] = b'abcdefg'
        self.bloqueado()

    def test_copias(self):
        self.dados['b.pdf'] = b'exemplo'
        self.manifesto.append(dict(self.manifesto[0], id_fonte='F98', nome_original='b.pdf', caminho_zip='b.pdf'))
        self.fontes.append(dict(self.f, id_fonte='F98', arquivo_local='b.pdf', status_autorizacao='RESTRITO',
                                **SEM_APROVACAO))
        r = self.executar()
        self.assertEqual([], r['erros'])
        self.assertEqual(1, r['duplicatas'])

    def test_link(self):
        self.manifesto.clear()
        self.dados.clear()
        self.bloqueado(situacao_coleta='LINK', tipo_copia='SOMENTE_LINK', arquivo_local='', sha256='')
        self.bloqueado(False, status_autorizacao='PENDENTE_VALIDACAO', **SEM_APROVACAO)
        self.bloqueado(sha256='inventado')

    def test_responsavel(self):
        self.bloqueado(responsavel_autorizacao=' ')

    def test_justificativa(self):
        self.bloqueado(justificativa_autorizacao='')

    def test_data(self):
        self.verificar_erro_decisao('data de autorização inválida', data_autorizacao='2026-02-30')

    def test_historico(self):
        self.manifesto[0]['classificacao'] = 'HISTORICO'
        self.bloqueado(classificacao='HISTORICO')
        self.bloqueado(False, status_autorizacao='HISTORICO', **SEM_APROVACAO)

    def test_ciclo(self):
        self.bloqueado(False, ano_letivo='2026')

    def test_servico(self):
        self.bloqueado(False, servicos='SED01')

    def test_particular(self):
        self.manifesto[0]['classificacao'] = 'ANEXO_PARTICULAR'
        self.bloqueado(classificacao='ANEXO_PARTICULAR')

    def test_excluida(self):
        self.bloqueado(False, status_autorizacao='EXCLUIDO', **SEM_APROVACAO)

    def test_conflito(self):
        campos = CAMPOS_CONFLITOS.split()
        self.conflitos.append(dict(dict.fromkeys(campos, 'teste'), id='C91', fontes='F99',
                                   impeditivo='SIM', situacao='ABERTO'))
        self.bloqueado()
        self.conflitos[0]['situacao'] = 'RESOLVIDO'
        self.assertEqual(['F99'], self.executar()['elegiveis'])

    def test_extra(self):
        self.dados['extra.pdf'] = b'extra'
        self.bloqueado()

    def test_manifesto(self):
        self.manifesto[0]['bytes'] = '8'
        self.bloqueado()

    def test_metadado(self):
        self.bloqueado(titulo='')

    def test_estado(self):
        self.bloqueado(status_autorizacao='LIBERADO')

    def test_classe(self):
        self.bloqueado(classificacao='DESCONHECIDA')

    def test_anexo_solto(self):
        (self.raiz / 'particular.pdf').touch()
        self.bloqueado()

    def test_ciclo_desconhecido(self):
        self.bloqueado(ano_letivo='20XX')

    def test_perda_de_fonte(self):
        self.adicionar_referencia()
        self.fontes.clear()
        resultado = self.executar()
        self.assertIn('Originais sem fonte F99', resultado['erros'])
        self.assertIn('R105 fonte relacionada inexistente', resultado['erros'])
        self.assertEqual([], resultado['elegiveis'])

    def test_url_invalida(self):
        referencia = self.adicionar_referencia()
        for url in ('https://example.org/ato`', 'https://.', 'https://example.org/ato%2X'):
            with self.subTest(url=url):
                referencia['url_origem'] = url
                resultado = self.executar(estrutural=True)
                self.assertIn('R105 URL inválida', resultado['erros'])

    def test_url_duplicada_com_ids_distintos(self):
        referencia = self.adicionar_referencia()
        self.referencias.append(dict(referencia, id_fonte='R106'))
        resultado = self.executar(estrutural=True)
        self.assertIn('R106 URL duplicada', resultado['erros'])

    def test_localizador_sem_origem(self):
        referencia = self.adicionar_referencia()
        referencia['ocorrencias'] = 'P99@99999'
        resultado = self.executar(estrutural=True)
        self.assertTrue(any('localizador de referência inválido' in e for e in resultado['erros']))

    def test_localizador_sem_url_na_linha(self):
        referencia = self.adicionar_referencia()
        self.assertEqual([], self.executar()['erros'])
        for local in ('P08@2', 'P08@99'):
            with self.subTest(local=local):
                referencia['ocorrencias'] = local
                self.assertEqual([], self.executar(estrutural=True)['erros'])
                resultado = self.executar()
                self.assertIn(f'R105 referência ausente na linha indicada: {local}', resultado['erros'])

    def test_triagem_obrigatoria(self):
        referencia = self.adicionar_referencia()
        for campo, valor in [('tipo', 'DESCONHECIDO'), ('orgao', '')]:
            with self.subTest(campo=campo):
                original = referencia[campo]
                referencia[campo] = valor
                self.assertIn('R105 metadados de referência inválidos', self.executar()['erros'])
                referencia[campo] = original

    def test_referencia_permanece_pendente(self):
        referencia = self.adicionar_referencia()
        referencia['status_autorizacao'] = 'APROVADO'
        self.bloqueado()

    def test_relacao_inexistente_entre_fontes(self):
        resultado = self.executar(fontes_relacionadas='F777', estrutural=True)
        self.assertIn('F99 fontes relacionadas inválidas', resultado['erros'])

    def test_ids_e_contagens_mudam_com_os_dados(self):
        self.adicionar_referencia()
        self.manifesto[0]['id_fonte'] = self.f['id_fonte'] = 'F02'
        self.referencias[0]['fonte_relacionada'] = 'F02'
        self.manifesto.append(dict(id_fonte='X01', nome_original='x.xlsx', caminho_zip='x.xlsx',
                                   formato='XLSX', bytes='7', sha256=self.f['sha256'],
                                   classificacao='INVENTARIO'))
        self.dados['x.xlsx'] = b'exemplo'
        self.conflitos.append(dict(dict.fromkeys(CAMPOS_CONFLITOS.split(), 'teste'),
                                   id='L85', fontes='F02|R105', situacao='ABERTO', impeditivo='NAO'))
        self.assertEqual([], self.executar()['erros'])
        self.referencias[0]['id_fonte'] = 'R380'
        self.conflitos[0]['fontes'] = 'F02|R380'
        self.assertEqual([], self.executar()['erros'])

    def test_estrutural_nunca_emite_elegiveis(self):
        self.assertEqual(['F99'], self.executar()['elegiveis'])
        resultado = self.executar(estrutural=True)
        self.assertEqual([], resultado['erros'])
        self.assertEqual([], resultado['elegiveis'])
        self.assertIsNone(resultado['arquivos'])
        self.assertIsNone(resultado['duplicatas'])
        self.assertIn('integridade do ZIP não verificada', resultado['nao_elegiveis']['F99'])

    def verificar_erro_decisao(self, erro, **mudancas):
        for estrutural in (False, True):
            with self.subTest(estrutural=estrutural):
                resultado = self.executar(estrutural=estrutural, **mudancas)
                self.assertIn(f'F99 {erro}', resultado['erros'])
                self.assertEqual([], resultado['elegiveis'])

    def test_autorizacao_futura(self):
        self.verificar_erro_decisao('data de autorização futura', data_autorizacao='2026-12-13')

    def test_autorizacao_anterior_a_coleta(self):
        self.verificar_erro_decisao('data de autorização anterior à coleta',
                                    data_autorizacao='2026-11-30')

    def test_coleta_invalida_quando_aprovada(self):
        for coleta in ('30/02/2026', 'PENDENTE', 'em dezembro'):
            with self.subTest(coleta=coleta):
                self.verificar_erro_decisao('data de coleta inválida para aprovação', data_coleta=coleta)

    def test_datas_limite_inclusivas_e_formatos_de_coleta(self):
        for coleta in ('12/12/2026', '2026-12-12'):
            with self.subTest(coleta=coleta):
                resultado = self.executar(data_coleta=coleta, data_autorizacao='2026-12-12')
                self.assertEqual(['F99'], resultado['elegiveis'], resultado['erros'])

    def test_coleta_pendente_sem_autorizacao(self):
        self.bloqueado(False, status_autorizacao='PENDENTE_VALIDACAO', data_coleta='PENDENTE',
                       **SEM_APROVACAO)

    def test_campos_preenchidos_sem_autorizacao_ativa(self):
        for estado in ('PENDENTE_VALIDACAO', 'HISTORICO', 'RESTRITO', 'EXCLUIDO'):
            for campo in SEM_APROVACAO:
                with self.subTest(estado=estado, campo=campo):
                    decisao = dict(SEM_APROVACAO)
                    decisao[campo] = 'preenchido'
                    self.verificar_erro_decisao('campos de aprovação preenchidos sem autorização ativa',
                                                status_autorizacao=estado, **decisao)

    def test_responsavel_script(self):
        for responsavel in ('validar_acervo.py', 'python scripts/validar_acervo.py', 'LLM'):
            with self.subTest(responsavel=responsavel):
                self.verificar_erro_decisao('responsável pela autorização ausente ou incompatível',
                                            responsavel_autorizacao=responsavel)

    def test_identificacao_funcional_aceita(self):
        resultado = self.executar(responsavel_autorizacao='curador.sintetico')
        self.assertEqual(['F99'], resultado['elegiveis'])

    def test_revogacao_propria_ou_ambigua_bloqueia(self):
        for vigencia in ('REVOGÁDA', 'Conferir revogação parcial', 'Vigência 2027; revogada pela Lei X',
                         'Revoga a Portaria 123/2025 e foi revogada posteriormente'):
            with self.subTest(vigencia=vigencia):
                resultado = self.executar(vigencia_informada=vigencia)
                self.assertIn('revogação indicada ou vigência a revisar', resultado['nao_elegiveis']['F99'])
                self.assertTrue(resultado['erros'])
                self.assertEqual([], resultado['elegiveis'])

    def test_norma_que_revoga_outra_continua_elegivel(self):
        for vigencia in ('Revoga a Portaria nº 755/2025.', 'Não revogada'):
            with self.subTest(vigencia=vigencia):
                resultado = self.executar(vigencia_informada=vigencia)
                self.assertEqual(['F99'], resultado['elegiveis'], resultado['erros'])

    def test_tipo_copia_local_incompativel(self):
        for tipo in ('ARBITRARIO', 'SOMENTE_LINK'):
            with self.subTest(tipo=tipo):
                resultado = self.executar(tipo_copia=tipo, estrutural=True)
                self.assertIn('F99 tipo de cópia inválido para arquivo local', resultado['erros'])

    def test_captura_exige_html_de_origem_e_pdf_local(self):
        self.bloqueado(tipo_copia='CAPTURA_HTML_PDF')
        self.assertEqual(['F99'], self.executar(formato='HTML')['elegiveis'])
        self.manifesto[0].update(caminho_zip='teste.txt', nome_original='teste.txt', formato='TXT')
        self.dados['teste.txt'] = self.dados.pop('teste.pdf')
        resultado = self.executar(arquivo_local='teste.txt', estrutural=True)
        self.assertIn('F99 tipo de cópia exige arquivo PDF', resultado['erros'])

    def test_tipo_copia_nao_confirmado_requer_revisao(self):
        self.bloqueado(tipo_copia='NAO_CONFIRMADO')
        self.bloqueado(False, status_autorizacao='PENDENTE_VALIDACAO', **SEM_APROVACAO)

    def test_cobertura_reversa_rejeita_referencia_removida(self):
        self.adicionar_referencia()
        self.referencias.clear()
        resultado = self.executar()
        self.assertIn('P08@1 tem 1 URL(s) sem cobertura no acervo', resultado['erros'])
        self.assertEqual([], resultado['elegiveis'])
        self.assertEqual([], self.executar(estrutural=True)['erros'])

    def test_cobertura_reversa_exige_cada_localizador(self):
        self.adicionar_referencia(b'https://example.org/ato\nhttps://example.org/ato\n')
        resultado = self.executar()
        self.assertIn('P08@2 tem 1 URL(s) sem cobertura no acervo', resultado['erros'])
        self.referencias[0]['ocorrencias'] = 'P08@1|P08@2'
        self.assertEqual([], self.executar()['erros'])

    def test_cobertura_reversa_normaliza_url_da_fonte(self):
        self.adicionar_referencia(b'HTTPS://EXAMPLE.ORG:443/ato?utm_source=pesquisa&pagina=2\n')
        self.referencias.clear()
        resultado = self.executar(url_origem='https://example.org/ato?pagina=2')
        self.assertEqual([], resultado['erros'])


class TestCLI(unittest.TestCase):
    def executar_cli(self, script, *args, cwd=None):
        return subprocess.run([sys.executable, '-B', '-E', '-X', 'utf8', str(script), *map(str, args)],
                              cwd=cwd, capture_output=True, encoding='utf-8', check=False)

    def test_acervo_real_estrutural_de_outro_diretorio(self):
        with tempfile.TemporaryDirectory() as pasta:
            proc = self.executar_cli(SCRIPT, '--estrutural', cwd=pasta)
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        resultado = json.loads(proc.stdout)
        self.assertEqual('estrutural', resultado['modo'])
        self.assertEqual([], resultado['erros'])
        self.assertEqual([], resultado['elegiveis'])
        self.assertGreater(resultado['referencias_relacionadas'], 0)

    def test_cli_estrutural_rejeita_url_malformada(self):
        with tempfile.TemporaryDirectory() as pasta:
            raiz = Path(pasta)
            script = raiz / 'scripts' / SCRIPT.name
            script.parent.mkdir()
            shutil.copyfile(SCRIPT, script)
            shutil.copytree(ACERVO, raiz / 'acervo')
            refs = raiz / 'acervo' / 'referencias.csv'
            linhas = refs.read_text(encoding='utf-8').splitlines()
            linhas[1] = linhas[1].replace('https://', 'https://`', 1)
            refs.write_text('\n'.join(linhas) + '\n', encoding='utf-8')
            proc = self.executar_cli(script, '--estrutural', cwd=pasta)
        self.assertEqual(1, proc.returncode, proc.stderr)
        resultado = json.loads(proc.stdout)
        self.assertTrue(any('URL inválida' in e for e in resultado['erros']))
        self.assertEqual([], resultado['elegiveis'])

    def test_cli_integral_rejeita_pacote_incorreto(self):
        with tempfile.TemporaryDirectory() as pasta:
            zip_path = Path(pasta) / 'incorreto.zip'
            with ZipFile(zip_path, 'w') as z:
                z.writestr('teste.txt', 'sintético')
            proc = self.executar_cli(SCRIPT, zip_path)
        self.assertEqual(1, proc.returncode, proc.stderr)
        self.assertIn('SHA-256 do ZIP divergente', json.loads(proc.stdout)['erros'])

    def test_cli_exige_escolha_do_modo(self):
        for args in [(), ('--estrutural', 'pacote.zip')]:
            with self.subTest(args=args):
                self.assertEqual(2, self.executar_cli(SCRIPT, *args).returncode)
