"""Validação offline IA01. Nunca modifica decisões."""
import argparse
import csv
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from zipfile import ZipFile, BadZipFile

ZIP_SHA = '3e09ba8fa053834d411c9b5b7e731e5458fe097e3c5c3262a38dc350b803693a'
CLASSES = set('NORMA LEGISLACAO INSTITUCIONAL COMUNICADO PORTAL HISTORICO CARTA APRESENTACAO FORA_ESCOPO BASE'.split())
TIPOS_COPIA_PDF = {'PDF_ORIGINAL', 'CAPTURA_HTML_PDF', 'REIMPRESSAO'}
TIPOS_COPIA_LOCAL = TIPOS_COPIA_PDF | {'COPIA_DERIVADA', 'NAO_CONFIRMADO'}
CAMPOS_DECISAO = ('responsavel_autorizacao', 'data_autorizacao', 'justificativa_autorizacao')
APOIO = {'PESQUISA_EQUIPE', 'APONTAMENTO', 'INVENTARIO'}
ESTADOS = set('PENDENTE_VALIDACAO APROVADO HISTORICO RESTRITO EXCLUIDO'.split())
CAMPOS = 'id_fonte titulo orgao tipo_documento formato tipo_copia servicos url_origem arquivo_local data_publicacao data_assinatura data_coleta ano_letivo versao vigencia_informada sha256 classificacao situacao_coleta status_autorizacao responsavel_autorizacao data_autorizacao justificativa_autorizacao fontes_relacionadas observacoes'
CAMPOS_MANIFESTO = 'id_fonte nome_original caminho_zip formato bytes sha256 classificacao'
CAMPOS_REFERENCIAS = 'id_fonte url_origem ocorrencias situacao_coleta status_autorizacao tipo orgao fonte_relacionada'
CAMPOS_CONFLITOS = 'id fontes descricao evidencia local servico impacto tratamento situacao impeditivo'
TIPOS_REFERENCIA = set('NORMA EDITAL PROCEDIMENTO SERVICO COMUNICADO BASE_REFERENCIADA APRESENTACAO_BASE PORTAL CONTEXTO'.split())
PADRAO_URL_MARKDOWN = re.compile(r"https?://[^\s)<>\]\"'`|]+", re.IGNORECASE)
OBRIGATORIOS = 'id_fonte titulo orgao tipo_documento formato tipo_copia servicos url_origem data_coleta ano_letivo versao vigencia_informada'


def ler(raiz, nome, campos, erros):
    with (raiz / (nome + '.csv')).open(encoding='utf-8-sig', newline='') as f:
        tabela = csv.DictReader(f)
        if tabela.fieldnames != campos.split():
            raise ValueError('Cabeçalho inválido em ' + nome)
        linhas = []
        for r in tabela:
            if None in r or None in r.values():
                erros.append(f'{nome} linha {tabela.line_num} irregular')
                continue
            linhas.append({k: v.strip() for k, v in r.items()})
        return linhas


def validar_manifesto(manifesto, erros):
    originais, pesquisas = {}, {}
    ids, caminhos = set(), set()
    for m in manifesto:
        i, p = m['id_fonte'], m['caminho_zip']
        classe = m['classificacao']
        caminho = PurePosixPath(p)
        if i in ids or p in caminhos or not all(m.values()):
            erros.append(i + ' manifesto incompleto ou ID/caminho repetido')
        ids.add(i)
        caminhos.add(p)
        if classe not in CLASSES | APOIO:
            erros.append(i + ' classe proibida no manifesto')
        if (caminho.name != m['nome_original'] or caminho.suffix.upper() != '.' + m['formato']
                or '..' in caminho.parts or caminho.is_absolute() or caminho.as_posix() != p
                or re.search(r'[:\\]', p) or not re.fullmatch(r'[0-9]+', m['bytes'])
                or not re.fullmatch(r'[0-9a-f]{64}', m['sha256'])):
            erros.append(i + ' metadados do manifesto inválidos')
        if classe in {'PESQUISA_EQUIPE', 'APONTAMENTO'}:
            if m['formato'] != 'MD' or not re.fullmatch(r'[PM][0-9]+', i):
                erros.append(i + ' origem de pesquisa inválida')
            pesquisas[i] = p
        elif classe not in APOIO:
            originais[i] = m
    return originais, pesquisas


def reconciliar(z, manifesto, erros, alertas):
    hashes = {}
    duplicatas = 0
    nomes = Counter(i.filename for i in z.infolist() if not i.is_dir())
    if nomes != Counter(m['caminho_zip'] for m in manifesto):
        erros.append('Manifesto diverge dos membros do ZIP')
    if any(n > 1 for n in nomes.values()):
        erros.append('Caminho repetido no ZIP')
    for m in manifesto:
        i, p = m['id_fonte'], m['caminho_zip']
        if not nomes[p]:
            erros.append(i + ' arquivo ausente')
            continue
        info = z.getinfo(p)
        if str(info.file_size) != m['bytes']:
            erros.append(i + ' tamanho do arquivo divergente')
        h = hashlib.sha256(z.read(info)).hexdigest()
        if h != m['sha256']:
            erros.append(i + ' hash divergente')
        if h in hashes:
            duplicatas += 1
            alertas.append(f'Duplicata exata {i} e {hashes[h]}')
        hashes[h] = i
    return nomes.total(), duplicatas


def chave_url(url):
    if (not re.fullmatch(r"[A-Za-z0-9:/?#\[\]@!$&'()*+,;=._~%+-]+", url)
            or re.search(r'%(?![0-9a-fA-F]{2})', url)):
        return None
    try:
        partes = urlsplit(url)
        host, porta = partes.hostname, partes.port
    except ValueError:
        return None
    if (partes.scheme not in {'http', 'https'} or not host
            or partes.username is not None or '%' in host):
        return None
    if partes.netloc.startswith('['):
        if not re.fullmatch(r'\[[^\]]+\](?::[0-9]+)?', partes.netloc):
            return None
    elif not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', rotulo)
                 for rotulo in host.removesuffix('.').split('.')):
        return None
    if (partes.scheme, porta) in {('http', 80), ('https', 443)}:
        porta = None
    query = '&'.join(param for param in partes.query.split('&')
                     if param.partition('=')[0] != 'utm_source')
    return partes.scheme, host, porta, partes.path or '/', query, partes.fragment


def urls_na_linha(linha):
    for url in PADRAO_URL_MARKDOWN.findall(linha):
        chave = chave_url(url.rstrip('.,;:'))
        if chave is not None:
            yield chave


def validar_referencias(refs, fontes, pesquisas, z, erros):
    ids_fontes = {r['id_fonte'] for r in fontes}
    ids = set(ids_fontes)
    urls_fontes = {chave_url(r['url_origem']) for r in fontes}
    urls = set(urls_fontes)
    citacoes = set()
    pesquisas_lidas = set()
    if z is not None:
        for i, p in pesquisas.items():
            try:
                linhas = z.read(p).decode('utf-8-sig').splitlines()
                pesquisas_lidas.add(i)
                for numero, linha in enumerate(linhas, 1):
                    citacoes.update((url, f'{i}@{numero}') for url in urls_na_linha(linha))
            except (KeyError, UnicodeError):
                erros.append(i + ' pesquisa ausente ou ilegível no ZIP')
    faltantes = {(url, lugar) for url, lugar in citacoes if url not in urls_fontes}
    for r in refs:
        i, chave = r['id_fonte'], chave_url(r['url_origem'])
        relacionado = r['fonte_relacionada']
        if (not re.fullmatch(r'R[0-9]+', i) or i in ids
                or r['situacao_coleta'] != 'LINK' or r['status_autorizacao'] != 'PENDENTE_VALIDACAO'
                or r['tipo'] not in TIPOS_REFERENCIA or not r['orgao']):
            erros.append(i + ' metadados de referência inválidos')
        if chave is None:
            erros.append(i + ' URL inválida')
        elif chave in urls:
            erros.append(i + ' URL duplicada')
        if relacionado and relacionado not in ids_fontes:
            erros.append(i + ' fonte relacionada inexistente')
        ids.add(i)
        urls.add(chave)
        lugares = r['ocorrencias'].split('|')
        if len(lugares) != len(set(lugares)):
            erros.append(i + ' localizador de referência repetido')
        for lugar in lugares:
            match = re.fullmatch(r'([PM][0-9]+)@([1-9][0-9]*)', lugar)
            if not match or match[1] not in pesquisas:
                erros.append(i + ' localizador de referência inválido: ' + lugar)
                continue
            citacao = (chave, lugar)
            if match[1] in pesquisas_lidas and citacao not in citacoes:
                erros.append(i + ' referência ausente na linha indicada: ' + lugar)
            faltantes.discard(citacao)
    for lugar, total in sorted(Counter(lugar for _, lugar in faltantes).items()):
        erros.append(f'{lugar} tem {total} URL(s) sem cobertura no acervo')
    return ids


def interpretar_data(valor, *, aceita_br=False):
    try:
        if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', valor):
            return date.fromisoformat(valor)
        if aceita_br and re.fullmatch(r'[0-9]{2}/[0-9]{2}/[0-9]{4}', valor):
            dia, mes, ano = map(int, valor.split('/'))
            return date(ano, mes, dia)
    except ValueError:
        pass
    return None


def sem_acentos(texto):
    return ''.join(c for c in unicodedata.normalize('NFKD', texto.casefold())
                   if not unicodedata.combining(c))


def responsavel_plausivel(valor):
    identificador = sem_acentos(valor)
    return (any(c.isalpha() for c in identificador)
            and identificador not in {'na', 'n/a', 'pendente', 'bot', 'llm', 'ia', 'sistema', 'automatico'}
            and not re.search(r'(?:^|[\s/\\])[^\s/\\]+\.(?:py|ps1|sh|bat|cmd|exe|mjs|js)(?:\s|$)',
                              identificador)
            and not identificador.startswith(('http://', 'https://')))


def problemas_decisao(r, data_execucao):
    if r['status_autorizacao'] != 'APROVADO':
        return ['campos de aprovação preenchidos sem autorização ativa'] if any(
            r[campo] for campo in CAMPOS_DECISAO) else []

    problemas = []
    if not responsavel_plausivel(r['responsavel_autorizacao']):
        problemas.append('responsável pela autorização ausente ou incompatível')
    if r['justificativa_autorizacao'].casefold() in {'', 'na', 'n/a', 'pendente'}:
        problemas.append('justificativa de autorização ausente')

    autorizacao = interpretar_data(r['data_autorizacao'])
    coleta = interpretar_data(r['data_coleta'], aceita_br=True)
    if autorizacao is None:
        problemas.append('data de autorização inválida')
    elif autorizacao > data_execucao:
        problemas.append('data de autorização futura')
    if coleta is None:
        problemas.append('data de coleta inválida para aprovação')
    elif autorizacao is not None and autorizacao < coleta:
        problemas.append('data de autorização anterior à coleta')
    return problemas


def vigencia_exige_revisao(valor):
    for trecho in re.split(r'[.;](?=\s|$)|\n', sem_acentos(valor)):
        trecho = trecho.strip()
        mencoes = re.findall(r'\brevog\w*', trecho)
        if not mencoes or re.fullmatch(r'(?:nao (?:foi )?revogad[oa]|sem revogacao)', trecho):
            continue
        # Uma menção isolada no verbo ativo pode descrever o alcance sobre outro ato.
        if mencoes == ['revoga'] and re.match(
                r'^(?:esta (?:norma|portaria|lei|resolucao) )?revoga (?:a |o |as |os )?'
                r'(?:portaria|lei|resolucao|decreto|ato|disposicoes em contrario)\b', trecho):
            continue
        return True
    return False


def validar(raiz, z=None, servico='SED10', ciclo='2027', *, data_execucao=None, incluir_inventario=False):
    """Valida o acervo e pode devolver a mesma leitura do inventário para uso interno."""
    data_execucao = date.today() if data_execucao is None else data_execucao
    erros, alertas, pendentes, candidatos = [], [], [], []
    fontes = ler(raiz, 'inventario_fontes', CAMPOS, erros)
    manifesto = ler(raiz, 'manifesto_arquivos', CAMPOS_MANIFESTO, erros)
    refs = ler(raiz, 'referencias', CAMPOS_REFERENCIAS, erros)
    conflitos = ler(raiz, 'conflitos_fontes', CAMPOS_CONFLITOS, erros)
    arquivos, pesquisas = validar_manifesto(manifesto, erros)
    total, dup = reconciliar(z, manifesto, erros, alertas) if z is not None else (None, None)
    ids_fontes = {r['id_fonte'] for r in fontes}
    ids = validar_referencias(refs, fontes, pesquisas, z, erros)
    permitidos = {'inventario_fontes.csv', 'manifesto_arquivos.csv', 'referencias.csv',
                  'conflitos_fontes.csv', 'CURADORIA.md'}
    if any(p.name not in permitidos or p.is_symlink() for p in raiz.iterdir()):
        erros.append('Arquivo ou anexo fora do acervo permitido')
    if not fontes or len(ids_fontes) != len(fontes):
        erros.append('Inventário vazio ou ID repetido (uma versão ativa por ID)')
    bloqueios = set()
    ocorrencias = set()
    for c in conflitos:
        envolvidos = set(c['fontes'].split('|'))
        if (not all(c.values()) or not re.fullmatch(r'[CL][0-9]+', c['id']) or c['id'] in ocorrencias or not envolvidos <= ids
                or c['situacao'] not in {'ABERTO', 'RESOLVIDO'} or c['impeditivo'] not in {'SIM', 'NAO'}):
            erros.append('Ocorrência inválida ' + c['id'])
        ocorrencias.add(c['id'])
        if c['situacao'] == 'ABERTO':
            alertas.append(c['id'] + ' ' + c['descricao'])
            if c['impeditivo'] == 'SIM':
                bloqueios.update(envolvidos)
    motivos = {}
    for r in fontes:
        i, classe, estado = r['id_fonte'], r['classificacao'], r['status_autorizacao']
        motivo = motivos[i] = []
        if (not re.fullmatch(r'F\d{2,}', i) or any(not r[k] for k in OBRIGATORIOS.split())
                or chave_url(r['url_origem']) is None):
            erros.append(i + ' metadados inválidos')
        if r['fontes_relacionadas'] and not set(r['fontes_relacionadas'].split('|')) <= ids_fontes - {i}:
            erros.append(i + ' fontes relacionadas inválidas')
        if r['ano_letivo'] not in {'2026', '2027', 'NA', 'PENDENTE'}:
            erros.append(i + ' ciclo desconhecido')
        if r['servicos'] not in {'Todos', 'Fora de escopo'} and not all(
                re.fullmatch(r'SED(0[1-9]|10)', v) for v in r['servicos'].split('|')):
            erros.append(i + ' serviços inválidos')
        if classe not in CLASSES or estado not in ESTADOS:
            erros.append(i + ' classe ou estado inválido')
        if classe in {'HISTORICO', 'FORA_ESCOPO', 'APRESENTACAO'}:
            motivo.append('classe excluída do recorte')
        tipo_copia = r['tipo_copia']
        if r['situacao_coleta'] == 'LOCAL':
            if tipo_copia not in TIPOS_COPIA_LOCAL:
                erros.append(i + ' tipo de cópia inválido para arquivo local')
            if tipo_copia == 'NAO_CONFIRMADO':
                motivo.append('tipo de cópia a confirmar')
            m = arquivos.pop(i, None)
            if not m or (m['caminho_zip'], m['sha256'], m['classificacao']) != (
                    r['arquivo_local'], r['sha256'], classe):
                erros.append(i + ' cópia sem correspondência')
            elif tipo_copia in TIPOS_COPIA_PDF and m['formato'] != 'PDF':
                erros.append(i + ' tipo de cópia exige arquivo PDF')
            if tipo_copia == 'CAPTURA_HTML_PDF' and r['formato'] != 'HTML':
                erros.append(i + ' captura HTML exige formato de origem HTML')
        elif r['situacao_coleta'] == 'LINK':
            motivo.append('sem original')
            if tipo_copia != 'SOMENTE_LINK':
                erros.append(i + ' tipo de cópia inválido para referência por link')
            if r['arquivo_local'] or r['sha256']:
                erros.append(i + ' link com arquivo ou hash')
        else:
            erros.append(i + ' coleta inválida')
        if i in bloqueios:
            motivo.append('conflito impeditivo')
        if r['ano_letivo'] == 'PENDENTE' or r['versao'].upper() in {'PENDENTE', 'NA'}:
            motivo.append('identificação pendente')
        if vigencia_exige_revisao(r['vigencia_informada']):
            motivo.append('revogação indicada ou vigência a revisar')
        problemas = problemas_decisao(r, data_execucao)
        erros.extend(f'{i} {problema}' for problema in problemas)
        if estado == 'APROVADO':
            if motivo:
                erros.append(i + ' aprovação incompleta ou impedida')
        else:
            motivo.append(estado)
            if estado == 'PENDENTE_VALIDACAO':
                pendentes.append(i)
        if r['ano_letivo'] not in {ciclo, 'NA'}:
            motivo.append('ciclo incompatível')
        if servico not in r['servicos'].split('|') and r['servicos'] != 'Todos':
            motivo.append('serviço incompatível')
        if z is None and r['situacao_coleta'] == 'LOCAL':
            motivo.append('integridade do ZIP não verificada')
        if not motivo:
            candidatos.append(i)
    if arquivos:
        erros.append('Originais sem fonte ' + ', '.join(sorted(arquivos)))
    if erros:
        for i in candidatos:
            motivos[i].append('lote inválido')
        candidatos.clear()
    resultado = dict(modo='integral' if z is not None else 'estrutural', servico=servico, ciclo=ciclo, arquivos=total, fontes=len(fontes),
                     arquivos_manifestados=len(manifesto),
                     tipos_copia=Counter(r['tipo_copia'] for r in fontes),
                     originais=sum(r['situacao_coleta'] == 'LOCAL' for r in fontes),
                     links=sum(r['situacao_coleta'] == 'LINK' for r in fontes),
                     referencias_adicionais_pendentes=len(refs), duplicatas=dup,
                     referencias_relacionadas=sum(bool(r['fonte_relacionada']) for r in refs),
                     tipos_referencia=Counter(r['tipo'] for r in refs),
                     classificacoes=Counter(r['classificacao'] for r in fontes),
                     ocorrencias=len(conflitos),
                     ocorrencias_abertas=sum(c['situacao'] == 'ABERTO' for c in conflitos),
                     erros=erros, alertas=alertas,
                     pendentes=pendentes, autorizadas=sum(r['status_autorizacao'] == 'APROVADO' for r in fontes),
                     elegiveis=candidatos, nao_elegiveis={k:v for k,v in motivos.items() if v})
    if incluir_inventario:
        resultado['inventario'] = fontes
    return resultado


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('zip', nargs='?', type=Path)
    parser.add_argument('--estrutural', action='store_true', help='Valida os CSVs sem abrir o ZIP')

    parser.add_argument('--servico', choices=[f'SED{i:02}' for i in range(1, 11)], default='SED10')
    parser.add_argument('--ciclo', choices=['2026', '2027'], default='2027')
    args = parser.parse_args()
    if args.estrutural == (args.zip is not None):
        parser.error('informe o ZIP ou use --estrutural')
    raiz = Path(__file__).resolve().parents[1] / 'acervo'
    try:
        if args.estrutural:
            resultado = validar(raiz, servico=args.servico, ciclo=args.ciclo)
        else:
            with args.zip.open('rb') as f:
                h = hashlib.sha256(f.read()).hexdigest()
                if h != ZIP_SHA:
                    raise ValueError('SHA-256 do ZIP divergente')
                with ZipFile(f) as z:
                    resultado = validar(raiz, z, args.servico, args.ciclo)
                    resultado['sha256_zip'] = h
    except (OSError, BadZipFile, ValueError, csv.Error) as exc:
        resultado = dict(erros=[str(exc) if isinstance(exc, ValueError) else type(exc).__name__],
                         elegiveis=[])
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    return int(bool(resultado['erros']))


if __name__ == '__main__':
    sys.exit(main())
