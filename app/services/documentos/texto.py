"""Leitura posicional e tratamentos rastreáveis do texto nativo."""

import hashlib
import re
import unicodedata
from collections import Counter
from statistics import median

from .modelos import Bloco, Palavra, Tabela

PERFIL_IOMAT = "a59f5bb57aba4f97f590cb4e2558eb846b1dcdaa0b10feb28237a0291e41dcf1"
PERFIL_REIMPRESSAO = "31a43d78bce4a50bd1958c4f844f608eab997dde36a89897f82e650022d38b63"
PERFIL_COOKIES = "659c3fb4a33343d74ceaad8d1b737eb20d47f80a8a1c0545d32ee8218fea0724"
IOMAT = ("d.o. nº29294 de 13/08/2026", "port 663-26 matrícula e re", "port 662-26 programa",
         "escola que protege", "extr port 657-26 sind", "24.176802 usc", "diário oficial")


def bbox(obj):
    return tuple(float(obj[k]) for k in ("x0", "top", "x1", "bottom"))


def envolver(caixas):
    caixas = list(caixas)
    return min(b[0] for b in caixas), min(b[1] for b in caixas), max(b[2] for b in caixas), max(b[3] for b in caixas)


def area(b):
    return max(0, b[2] - b[0]) * max(0, b[3] - b[1])


def intersecao(a, b):
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def contem_centro(a, b):
    return a[0] <= (b[0] + b[2]) / 2 < a[2] and a[1] <= (b[1] + b[3]) / 2 < a[3]


def normalizar(bruto, sha=""):
    alertas = []
    texto = unicodedata.normalize("NFC", bruto)
    if texto != bruto:
        alertas.append("unicode_nfc")
    if sha == PERFIL_REIMPRESSAO and any(c in texto for c in "\ue001\ue002"):
        texto = texto.translate({0xE001: "fi", 0xE002: "fl"})
        alertas.append("ligadura_perfil_f06")
    if any(unicodedata.category(c) == "Co" for c in texto):
        alertas.append("caractere_privado_sem_mapeamento")
    # Hífens visíveis podem ser lexicais. Só o hífen discricionário permite junção.
    unido = re.sub(r"(?<=\w)\u00ad[ \t]*\n[ \t]*(?=\w)", "", texto)
    if unido != texto:
        alertas.append("hifen_discricionario")
    limpo = "".join(c for c in unido if c in "\n\t" or unicodedata.category(c) not in {"Cc", "Cf"})
    if limpo != unido:
        alertas.append("controles_removidos")
    tratado = "\n".join(" ".join(linha.split()) for linha in limpo.splitlines()).strip()
    if tratado != limpo:
        alertas.append("espacos_normalizados")
    return tratado, alertas


def palavras(ws):
    return [Palavra(texto=w["text"], bbox=bbox(w)) for w in ws]


def agrupar_linhas(ws):
    linhas, topo = [], None
    for w in sorted(ws, key=lambda w: (w["top"], w["x0"])):
        if topo is None or abs(w["top"] - topo) > 3:
            linhas.append([])
            topo = w["top"]
        linhas[-1].append(w)
    return [sorted(linha, key=lambda w: w["x0"]) for linha in linhas]


def detectar_colunas(linhas, pagina, tabelas):
    esquerda, topo, direita, fundo = pagina
    largura = direita - esquerda
    votos = Counter()
    caixas = [[bbox(w) for w in linha] for linha in linhas if len(linha) >= 3]
    for linha in caixas:
        for a, b in zip(linha, linha[1:]):
            if b[0] - a[2] >= largura * 0.026:
                ini = max(a[2] + 3, esquerda + largura * 0.28)
                fim = min(b[0] - 3, esquerda + largura * 0.72)
                votos.update(range(round(ini), round(fim)))
    for t in tabelas:
        if t.bbox[2] - t.bbox[0] < largura * 0.49:
            borda = t.bbox[0] if t.bbox[0] > esquerda + largura * 0.45 else t.bbox[2]
            votos.update(range(round(borda - 13), round(borda + 12)))
    candidatos = []
    for x in range(round(esquerda + largura * 0.28), round(direita - largura * 0.28), 2):
        votos_x = votos[x]
        ambos = cruzam = 0
        esq, dire = [], []
        for linha in caixas:
            a = sum(b[2] <= x - 3 for b in linha)
            b = sum(b[0] >= x + 3 for b in linha)
            ambos += a >= 2 and b >= 2
            cruzam += a + b < len(linha)
            if a >= 3:
                esq.append(linha[0][1])
            if b >= 3:
                dire.append(linha[0][1])
        if cruzam > max(4, len(caixas) * 0.15):
            continue
        for t in tabelas:
            if t.bbox[0] >= x + 2:
                dire.extend([t.bbox[1], t.bbox[3]] * 4)
            elif t.bbox[2] <= x - 2:
                esq.extend([t.bbox[1], t.bbox[3]] * 4)
        if min(len(esq), len(dire)) < 6 or min(max(esq), max(dire)) - max(min(esq), min(dire)) < 75:
            continue
        # Baselines defasadas entre colunas não precisam coincidir linha a linha.
        esq_proxima = sum(any(abs(y-z) <= 18 for z in dire) for y in esq)
        dir_proxima = sum(any(abs(y-z) <= 18 for z in esq) for y in dire)
        if ambos >= 4 or min(esq_proxima, dir_proxima) >= 8 or (tabelas and votos_x >= 5):
            candidatos.append((votos_x + ambos + min(esq_proxima, dir_proxima) - cruzam * 6, x))
    if not candidatos:
        return []
    melhor = max(p for p, _ in candidatos)
    corte = float(median(x for p, x in candidatos if p == melhor))
    return [(esquerda, topo, corte, fundo), (corte, topo, direita, fundo)]


def coluna_de(caixa, colunas):
    if colunas:
        corte = colunas[0][2]
        if caixa[2] <= corte + 1 and caixa[0] < corte:
            return 1
        if caixa[0] >= corte - 1:
            return 2
    return None


def bloco_nativo(n, i, bruto, caixa, palavras_linha, sha, descarte=None):
    tratado, alteracoes = normalizar(bruto, sha)
    return Bloco(id=f"p{n}-n{i}", pagina=n, metodo="pdfplumber", bbox=caixa,
                 texto_bruto=bruto, texto_tratado="" if descarte else tratado,
                 palavras=palavras_linha, confirmacao="observado", descarte=descarte, transformacoes=alteracoes)


def assinatura_glifo(g):
    return g["text"], g["fontname"], bbox(g)


# Sequências exatas de linhas do painel nas duas páginas conferidas da F10.
PAINEIS_COOKIES = (
    (86, "af66e942b119bf3ec953721146dd368dc29deaccc80dda843187185e4dad0b30"),
    (12, "367b9b67aa7c231e636ce9a59376181be705a4dd5765a470f9d2364db2dbda5f"),
)


def indices_painel(linhas, perfis=PAINEIS_COOKIES):
    indices = set()
    for total, digest in perfis:
        for inicio in range(len(linhas) - total + 1):
            faixa = linhas[inicio:inicio+total]
            bruto = "\n".join(l["text"] for l in faixa).encode("utf-8")
            if hashlib.sha256(bruto).hexdigest() == digest:
                indices.update(range(inicio, inicio+total))
    return indices


def perfis_sobreposicao(pagina, sha):
    if sha not in {PERFIL_IOMAT, PERFIL_COOKIES}:
        return [], set()
    descartados, glifos = [], set()
    linhas = pagina.extract_text_lines(use_text_flow=True, x_tolerance=1.5, return_chars=True)
    painel = indices_painel(linhas) if sha == PERFIL_COOKIES else set()
    for indice, linha in enumerate(linhas):
        texto = "".join(c for c in linha["text"] if unicodedata.category(c) != "Co").strip().casefold()
        caixa = bbox(linha)
        sobreposto = sha == PERFIL_IOMAT and caixa[1] < 155 and (
            any(texto.startswith(t) for t in IOMAT) or not texto)
        if sobreposto or indice in painel:
            motivo = "barra_iomat_sobreposta" if sobreposto else "aviso_cookies_sobreposto"
            descartados.append(bloco_nativo(pagina.page_number, f"d{len(descartados)+1}",
                                           linha["text"], caixa, [], sha, motivo))
            glifos.update(assinatura_glifo(c) for c in linha["chars"])
    return descartados, glifos


def _texto_posicional(ws):
    return "\n".join(" ".join(w["text"] for w in l) for l in agrupar_linhas(ws))


def _continuacao_cronograma(pagina):
    """Contorno físico largo na abertura da página e separadores de linha."""
    faixas = [e for e in pagina.horizontal_edges if e["top"] < pagina.height * .09
              and pagina.width * .76 < e["width"] < pagina.width * .88]
    if len(faixas) < 2:
        return []
    x0, x1 = float(median(e["x0"] for e in faixas)), float(median(e["x1"] for e in faixas))
    laterais = [e for e in pagina.vertical_edges if abs(e["x0"] - x0) < 2
                and e["top"] < pagina.height * .055 and e["height"] > 35]
    bordas_direitas = [e for e in pagina.vertical_edges if abs(e["x0"] - x1) < 2
                       and e["top"] < pagina.height * .055 and e["height"] > 35]
    if not laterais or not bordas_direitas:
        return []
    base = min(max(e["bottom"] for e in laterais), max(e["bottom"] for e in bordas_direitas))
    alturas = []
    for y in sorted(e["top"] for e in faixas if e["top"] < base):
        if not alturas or y - alturas[-1] > 2:
            alturas.append(float(y))
    if len(alturas) < 2:
        return []
    return pagina.crop((x0, alturas[0], x1, base)).find_tables({
        "vertical_strategy": "explicit", "horizontal_strategy": "explicit",
        "explicit_vertical_lines": [x0, x1], "explicit_horizontal_lines": [*alturas, float(base)],
    })


def extrair_tabelas(pagina, ws, sha):
    resultado = []
    encontradas = pagina.find_tables()
    if sha == PERFIL_IOMAT:
        encontradas += _continuacao_cronograma(pagina)
    for t in encontradas:
        if t.bbox[2] - t.bbox[0] < 55 or t.bbox[3] - t.bbox[1] < 25:
            continue
        brutas = t.extract(x_tolerance=1.5)
        if sha == PERFIL_IOMAT and sum(bool(c) for linha in brutas for c in linha) <= 1:
            continue
        coordenadas = [[tuple(map(float, c)) if c else None for c in linha.cells] for linha in t.rows]
        internas = [w for w in ws if contem_centro(t.bbox, bbox(w))]
        tratadas, alertas = [], []
        celulas = [c for linha in coordenadas for c in linha if c]
        if area(t.bbox) > area(pagina.bbox) * 0.82:
            alertas.append("grade_abrange_quase_toda_a_pagina")
        for k, linha in enumerate(coordenadas):
            valores = []
            for j, celula in enumerate(linha):
                if celula is None:
                    valores.append(None)
                    continue
                por_centro = [w for w in internas if contem_centro(celula, bbox(w))]
                valor = normalizar(brutas[k][j] or "", sha)[0]
                posicional = normalizar(_texto_posicional(por_centro), sha)[0]
                if re.sub(r"\s+", "", posicional) != re.sub(r"\s+", "", valor):
                    alertas.append(f"linha_{k+1}_celula_{j+1}_diverge_da_leitura_posicional")
                if any(area(intersecao(celula, bbox(w))) < area(bbox(w)) * 0.85 for w in por_centro):
                    alertas.append(f"linha_{k+1}_celula_{j+1}_palavra_cruza_limite")
                # Na captura conferida, os glifos da barra do portal ficam no bruto.
                # O tratado usa apenas as palavras restantes dentro da mesma célula.
                valores.append(posicional if sha == PERFIL_IOMAT else valor)
            tratadas.append(valores)
        if any(not any(contem_centro(c, bbox(w)) for c in celulas) for w in internas):
            alertas.append("palavras_da_regiao_fora_das_celulas")
        if len(t.columns) >= 4 and any(all(not linha[j] for linha in tratadas) for j in range(len(t.columns))):
            alertas.append("grade_com_coluna_vazia_revisar_celulas_mescladas")
        n = pagina.page_number
        resultado.append(Tabela(id=f"p{n}-t{len(resultado)+1}", pagina=n, bbox=t.bbox,
                                linhas_brutas=brutas, linhas_tratadas=tratadas, celulas=coordenadas,
                                conferencia="revisao_necessaria" if alertas else "coerente_espacialmente",
                                alertas=list(dict.fromkeys(alertas))))
    return resultado


def tabelas_no_fluxo(tabelas):
    return [t for t in tabelas if "grade_abrange_quase_toda_a_pagina" not in t.alertas]


def fora_da_grade(ws, tabelas, sha):
    """Agrupa palavras visíveis cuja associação a uma célula não foi estabelecida."""
    ativas = sorted(tabelas_no_fluxo(tabelas), key=lambda t: area(t.bbox))
    celulas = [c for t in ativas for linha in t.celulas for c in linha if c]
    residuos = {t.id: [] for t in ativas}
    for w in ws:
        caixa = bbox(w)
        tabela = next((t for t in ativas if contem_centro(t.bbox, caixa)), None)
        if tabela and not any(contem_centro(c, caixa) for c in celulas):
            residuos[tabela.id].append(w)
    blocos = []
    for t in ativas:
        for i, linha in enumerate(agrupar_linhas(residuos[t.id]), 1):
            bruto = " ".join(w["text"] for w in linha)
            tratado, alteracoes = normalizar(bruto, sha)
            blocos.append(Bloco(id=f"{t.id}-fora{i}", pagina=t.pagina, metodo=t.metodo,
                                bbox=envolver(bbox(w) for w in linha), palavras=palavras(linha),
                                tabela_id=t.id, confirmacao="a_confirmar", texto_bruto=bruto,
                                texto_tratado=f"[Fora da grade {t.id}, a confirmar] {tratado}",
                                transformacoes=alteracoes))
    return blocos


def corpo_nativo(pagina, ws, tabelas, sha, pagina_sem_sobreposicao):
    internas = tabelas_no_fluxo(tabelas)
    if sha == PERFIL_IOMAT:
        # A sequência de desenho conserva os trechos da portaria que ocupam
        # a mesma altura da barra. A geometria delimita só as áreas de tabela.
        blocos = []
        for linha in pagina_sem_sobreposicao.extract_text_lines(use_text_flow=True, expand_ligatures=False):
            caixa = bbox(linha)
            if not any(contem_centro(t.bbox, caixa) for t in internas):
                na_linha = [w for w in ws if contem_centro(caixa, bbox(w))]
                externas = [w for w in na_linha if not any(contem_centro(t.bbox, bbox(w)) for t in internas)]
                if na_linha and not externas:
                    continue
                bruto = linha["text"] if len(externas) == len(na_linha) else _texto_posicional(externas)
                blocos.append(bloco_nativo(pagina.page_number, len(blocos)+1, bruto, caixa,
                                           palavras(externas), sha))
        return blocos, []
    linhas = agrupar_linhas([w for w in ws if not any(contem_centro(t.bbox, bbox(w)) for t in internas)])
    colunas = detectar_colunas(linhas, pagina.bbox, internas)
    blocos = []
    for linha in linhas:
        grupos = [linha]
        if colunas:
            corte = colunas[0][2]
            a = [w for w in linha if w["x1"] <= corte - 3]
            b = [w for w in linha if w["x0"] >= corte + 3]
            largura_linha = linha[-1]["x1"] - linha[0]["x0"]
            if (len(a) + len(b) == len(linha) and a and b
                    and largura_linha > pagina.width * .22 and b[0]["x0"] - a[-1]["x1"] >= 11):
                grupos = [a, b]
        for grupo in grupos:
            bloco = bloco_nativo(pagina.page_number, len(blocos) + 1, " ".join(w["text"] for w in grupo),
                                 envolver(bbox(w) for w in grupo), palavras(grupo), sha)
            bloco.coluna = coluna_de(bloco.bbox, colunas)
            blocos.append(bloco)
    for t in tabelas:
        t.coluna = coluna_de(t.bbox, colunas)
    return blocos, colunas


def _linha_tabela(tabela):
    prefixo = f"[{tabela.id}: tabela a revisar]\n" if tabela.alertas else ""
    return prefixo + "\n".join(" | ".join(" ".join(c.split()) if c else "" for c in linha)
                               for linha in tabela.linhas_tratadas)


def ordenar_elementos(blocos, tabelas, colunas, regioes=()):
    """Ordena unidades documentais. Dentro de uma região OCR vale a ordem do motor."""
    grupos = {}
    unidades = []
    for b in blocos:
        b.ordem = 0
        if b.descarte or not b.texto_tratado:
            continue
        chave = b.regiao_id or b.tabela_id
        if chave:
            grupos.setdefault(chave, []).append(b)
        else:
            unidades.append((b.bbox, b.coluna, [b]))
    for r in regioes:
        if grupo := grupos.pop(r.id, []):
            unidades.append((r.bbox, coluna_de(r.bbox, colunas), grupo))
    for t in tabelas_no_fluxo(tabelas):
        unidades.append((t.bbox, t.coluna, [t, *grupos.pop(t.id, [])]))
    for grupo in grupos.values():
        unidades.append((envolver(b.bbox for b in grupo), grupo[0].coluna, grupo))

    unidades.sort(key=lambda u: (u[0][1], u[0][0]))
    if colunas:
        ordenadas, faixa = [], []
        chave_coluna = lambda u: (u[1], u[0][1], u[0][0])
        for unidade in unidades:
            if unidade[1] is None:
                ordenadas.extend(sorted(faixa, key=chave_coluna))
                ordenadas.append(unidade)
                faixa.clear()
            else:
                faixa.append(unidade)
        unidades = ordenadas + sorted(faixa, key=chave_coluna)

    partes = []
    for ordem, e in enumerate((e for _, _, grupo in unidades for e in grupo), 1):
        e.ordem = ordem
        partes.append(e.texto_tratado if isinstance(e, Bloco) else _linha_tabela(e))
    return "\n".join(partes)
