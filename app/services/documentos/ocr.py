"""OCR local de regiões com seleção, orçamento e alternativas explícitas."""

import hashlib
import math
import re
import subprocess
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic

import pytesseract
from PIL import Image, ImageOps, ImageStat

from app.contracts.v1.enums import ErroCodigo

from .modelos import Bloco, ComparacaoOCR, Diagnostico, Palavra, Regiao, TentativaOCR
from .texto import area, bbox, contem_centro, envolver, intersecao, normalizar

PDFIUM_LOCK = Lock()


def problema(tipo, mensagem, pagina=None, codigo=ErroCodigo.EXTRACAO_INCOMPLETA, *, elemento_id=None, caixa=None):
    return Diagnostico(codigo=codigo, tipo=tipo, mensagem=mensagem, pagina=pagina,
                       elemento_id=elemento_id, bbox=caixa)


@lru_cache(maxsize=2)
def _verificar_tesseract_sem_prazo(executavel):
    return _verificar_tesseract(executavel, None)


def verificar_tesseract(executavel=None, *, prazo=None):
    executavel = executavel or pytesseract.pytesseract.tesseract_cmd
    if prazo is None:
        return _verificar_tesseract_sem_prazo(executavel)
    return _verificar_tesseract(executavel, prazo)


def _verificar_tesseract(executavel, prazo):
    try:
        saidas = []
        for arg in ("--version", "--list-langs"):
            timeout = 20 if prazo is None else min(20, prazo - monotonic())
            if timeout <= 0:
                raise TimeoutError("Prazo de verificação do OCR excedido.")
            saidas.append(subprocess.run([executavel, arg], capture_output=True, text=True,
                                         check=True, timeout=timeout).stdout)
        versao, idiomas = saidas
        return versao.splitlines()[0].strip(), "por" in idiomas.splitlines()
    except subprocess.TimeoutExpired:
        if prazo is not None and monotonic() >= prazo:
            raise TimeoutError("Prazo de verificação do OCR excedido.") from None
        return "indisponível", False
    except TimeoutError:
        raise
    except (OSError, subprocess.SubprocessError, IndexError):
        return "indisponível", False


def selecionar(pagina, nativas, repeticoes: Counter):
    regioes = []
    imagens = pagina.images
    if not nativas and imagens:
        return [Regiao(id="r1", bbox=intersecao(pagina.bbox, pagina.cropbox),
                       selecao="pagina_sem_texto_nativo")]
    caixas = [bbox(img) for img in imagens]
    for i, img in enumerate(imagens, 1):
        caixa = intersecao(bbox(img), pagina.cropbox)
        w, h = caixa[2] - caixa[0], caixa[3] - caixa[1]
        px, py = map(int, img["srcsize"])
        stream = img["stream"].get_rawdata()
        chave = hashlib.sha256(stream).hexdigest() if stream else None
        if chave is not None:
            repeticoes[chave] += 1
        vezes = repeticoes[chave] if chave is not None else 1
        cobertura = area(caixa) / area(pagina.bbox)
        perto = any(contem_centro((caixa[0]-18, caixa[1]-12, caixa[2]+18, caixa[3]+12), p.bbox) for p in nativas)
        sobreposicoes = sum(area(intersecao(caixa, outra)) > area(caixa) * 0.08
                            for j, outra in enumerate(caixas, 1) if i != j)
        margem = caixa[1] < pagina.bbox[1] + pagina.height * .10
        forma_icone = min(w, h) < 37 and max(w, h) < 55
        if area(caixa) == 0 or min(px, py) < 18 or (min(w, h) < 16 and cobertura < 0.004):
            selecao = "dispensada_resolucao_e_area_insuficientes"
        elif len(imagens) >= 6 and not perto and sobreposicoes >= 1 and cobertura < .10:
            selecao = "dispensada_montagem_com_regioes_sobrepostas"
        elif cobertura < 0.009 and min(w, h) < 50 and (
                perto or margem or vezes > 1 or (forma_icone and len(nativas) > 20) or max(px, py) < 130):
            selecao = "dispensada_icone_pequeno_com_evidencia_decorativa"
        else:
            selecao = "candidata_com_sobreposicao" if perto else "candidata_sem_texto_na_regiao"
        regioes.append(Regiao(id=f"r{i}", bbox=caixa, pixels_origem=(px, py), repeticoes=vezes, selecao=selecao))
    return regioes


def _dpi_seguro(pagina, limites):
    largura, altura = pagina.cropbox[2] - pagina.cropbox[0], pagina.cropbox[3] - pagina.cropbox[1]
    escala = min(limites.dpi_ocr / 72, math.sqrt(limites.pixels_render / (largura * altura)))
    dpi = math.floor(escala * 72)
    while dpi >= 72 and math.ceil(largura * dpi / 72) * math.ceil(altura * dpi / 72) > limites.pixels_render:
        dpi -= 1
    return dpi


def renderizar(pagina, caixa, dpi):
    with PDFIUM_LOCK:
        return pagina.crop(caixa, strict=False).to_image(resolution=dpi, antialias=True).original


def _preparar(imagem, limites, alternativa, preservar_polaridade=False):
    cinza = ImageOps.autocontrast(ImageOps.grayscale(imagem), cutoff=1)
    escura = not preservar_polaridade and ImageStat.Stat(cinza).median[0] < 105
    if escura:
        cinza = ImageOps.invert(cinza)
    escala = min(limites.lado_ocr / max(cinza.size), math.sqrt(limites.pixels_ocr / (cinza.width * cinza.height)))
    tamanho = tuple(max(1, int(d * escala)) for d in cinza.size)
    if tamanho != cinza.size:
        cinza = cinza.resize(tamanho, Image.Resampling.LANCZOS)
    nome = "cinza_contraste_redimensionado" + ("_invertido" if escura else "")
    if alternativa:
        cinza = cinza.point(lambda c: 255 if c > 172 else 0)
        nome += "_binarizado"
    return cinza, nome


def _ler(imagem, timeout, psm, dpi, limites):
    with TemporaryDirectory(prefix="eduorienta-ocr-") as tmp:
        caminho = Path(tmp) / "regiao.png"
        imagem.save(caminho)
        if caminho.stat().st_size > limites.bytes_temporarios_ocr:
            raise ValueError("limite_temporario_ocr")
        return pytesseract.image_to_data(str(caminho), lang="por", output_type=pytesseract.Output.DICT,
                                         config=f"--oem 3 --psm {psm} --dpi {dpi}", timeout=timeout)


def _blocos(dados, pagina, regiao, tamanho, tentativa):
    x, y, direita, fundo = regiao.bbox
    sx, sy = (direita - x) / tamanho[0], (fundo - y) / tamanho[1]
    linhas = defaultdict(list)
    for i, texto in enumerate(dados["text"]):
        if not texto.strip():
            continue
        l, t, w, h = (dados[k][i] for k in ("left", "top", "width", "height"))
        palavra = Palavra(texto=texto, confianca=float(dados["conf"][i]),
                          bbox=(x+l*sx, y+t*sy, x+(l+w)*sx, y+(t+h)*sy))
        linhas[tuple(dados[k][i] for k in ("block_num", "par_num", "line_num"))].append(palavra)
    resultado = []
    for i, ws in enumerate(linhas.values(), 1):
        bruto = " ".join(w.texto for w in ws)
        # Tokens de uma linha aproveitável nunca são suprimidos: podem conter negação,
        # valores ou prazos. Só a linha inteira sem leitura sai do fluxo tratado.
        qualidade = qualidade_linha_ocr(ws)
        recuperavel = qualidade in {"reconhecivel", "incerta"}
        if recuperavel:
            tratado, alteracoes = normalizar(bruto)
            if qualidade == "incerta":
                alteracoes.append("leitura_ocr_incerta")
        else:
            tratado, alteracoes = "", ["leitura_ocr_insuficiente" if qualidade == "ilegivel" else "ruido_ocr"]
        resultado.append(Bloco(id=f"p{pagina}-{regiao.id}-o{tentativa}-{i}", pagina=pagina, regiao_id=regiao.id,
                               metodo="tesseract", bbox=envolver(w.bbox for w in ws), palavras=ws,
                               texto_bruto=bruto, texto_tratado=tratado, transformacoes=alteracoes,
                               qualidade_ocr=qualidade,
                               confirmacao="a_confirmar" if recuperavel else "ilegivel"))
    return resultado


_VOGAIS = frozenset("aeiouáàâãéêíóôõúü")


def _nucleo(texto):
    return texto.strip(".,;:!?()[]{}\"'“”‘’«»|*-–—")


def _forma_lexical(palavra):
    """Forma de palavra ou de número, sem consultar dicionário nem corrigir a grafia."""
    nucleo = _nucleo(palavra.texto)
    if re.fullmatch(r"[0-9][0-9./:,-]*[0-9]", nucleo) and sum(c.isdigit() for c in nucleo) >= 2:
        return palavra.confianca >= 30
    if palavra.confianca < 20 or len(nucleo) < 4 or not all(c.isalpha() or c == "-" for c in nucleo):
        return False
    base = nucleo.casefold()
    return (any(c in _VOGAIS for c in base) and any(c.isalpha() and c not in _VOGAIS for c in base)
            and not re.search(r"(.)\1\1", base))


def qualidade_linha_ocr(ws):
    """Classifica a linha sem converter confiança em exatidão.

    reconhecivel: palavras com confiança alta sustentam a maior parte da linha.
    incerta: a confiança é baixa, mas a forma das palavras sustenta a maior parte da linha.
    ilegivel: há caracteres, sem forma ou confiança que sustentem uma leitura.
    ruido: sem conteúdo interpretável (sinais isolados ou fragmento de até dois caracteres).
    """
    relevantes = [w for w in ws if any(c.isalnum() for c in w.texto)]
    if not relevantes:
        return "ruido"
    ancoras = [w for w in relevantes if w.confianca >= 45 and sum(c.isalnum() for c in w.texto) >= 2]
    forte = any(w.confianca >= 60 and sum(c.isalnum() for c in w.texto) >= 3 for w in ancoras)
    if (forte or len(ancoras) >= 2) and len(ancoras) * 2 >= len(relevantes):
        return "reconhecivel"
    lexicais = [w for w in relevantes if _forma_lexical(w)]
    apoio = {id(w) for w in ancoras} | {id(w) for w in lexicais}
    if lexicais and len(apoio) * 2 >= len(relevantes) and (
            len(lexicais) >= 2 or any(len(_nucleo(w.texto)) >= 5 or any(c.isdigit() for c in w.texto)
                                      for w in lexicais)):
        return "incerta"
    altas = [w for w in ancoras if w.confianca >= 80]
    if len(altas) >= 2 or (len(relevantes) == 1 and altas):
        return "incerta"  # rótulo ou expressão curta lidos com confiança alta; o restante fica a confirmar
    # Dígitos nunca são ruído: um número não lido vira lacuna, não desaparece.
    if (sum(c.isalnum() for w in relevantes for c in w.texto) <= 2
            and not any(c.isdigit() for w in relevantes for c in w.texto)):
        return "ruido"
    return "ilegivel"


def _jpeg_embutido(pagina, regiao, limites):
    if regiao.selecao != "candidata_sem_texto_na_regiao" or pagina.rotation:
        return None
    imagem = pagina.images[int(regiao.id[1:])-1]
    stream = imagem["stream"].get_rawdata()
    if not stream or not stream.startswith(b"\xff\xd8") or len(stream) > limites.bytes_temporarios_ocr:
        return None
    if any(abs(a-b) > .01 for a, b in zip(regiao.bbox, bbox(imagem))):
        return None
    with BytesIO(stream) as f, Image.open(f) as visual:
        a, b, c, d = regiao.bbox
        proporcao = (c - a) * visual.height / ((d - b) * visual.width)
        if (visual.format != "JPEG" or visual.width * visual.height > limites.pixels_ocr
                or not 0.9 <= proporcao <= 1.1):
            return None
        return visual.copy()


def executar_regiao(pagina, regiao, limites, prazo):
    n = pagina.page_number
    dpi = _dpi_seguro(pagina, limites)
    if dpi < 72 or monotonic() >= prazo:
        return [], [problema("limite_ocr", "Limite de pixels ou de tempo de OCR excedido.", n)]
    try:
        imagem_embutida = _jpeg_embutido(pagina, regiao, limites)
        original = imagem_embutida if imagem_embutida is not None else renderizar(pagina, regiao.bbox, dpi)
    except Exception as exc:
        return [], [problema("falha_renderizacao", f"Região não renderizada ({type(exc).__name__}).", n)]
    preferido, problemas, sinal_primario = [], [], False
    with original:
        for i in range(limites.tentativas_ocr_regiao):
            if monotonic() >= prazo:
                problemas.append(problema("timeout_ocr", "Orçamento de OCR esgotado.", n))
                break
            scan = regiao.selecao == "pagina_sem_texto_nativo"
            esparso = area(regiao.bbox) > area(pagina.bbox) * 0.12 and not scan
            embutida = imagem_embutida is not None
            psm = (3 if embutida else 11 if esparso else 6) if i == 0 else (6 if embutida or esparso else 11)
            preparada, preparo = _preparar(original, limites, bool(i), preservar_polaridade=embutida and not i)
            with preparada as imagem:
                dpi_tess = min(400, max(72, round(imagem.width * 72 / (regiao.bbox[2] - regiao.bbox[0]))))
                preparo = ("jpeg_embutido_" if embutida else f"render_pdf_{dpi}dpi_") + preparo
                timeout = min(limites.timeout_ocr_s, prazo - monotonic())
                if timeout <= 0:
                    problemas.append(problema("timeout_ocr", "Orçamento de OCR esgotado no preparo.", n))
                    break
                tentativa = TentativaOCR(psm=psm, dpi=dpi_tess, pixels=imagem.size, preparo=preparo)
                regiao.tentativas.append(tentativa)
                try:
                    dados = _ler(imagem, timeout, psm, dpi_tess, limites)
                    tentativa.blocos = _blocos(dados, n, regiao, imagem.size, i+1)
                except (OSError, RuntimeError, ValueError) as exc:
                    timeout_ocr = "timeout" in str(exc).casefold()
                    tipo = "timeout_ocr" if timeout_ocr else "limite_ocr" if str(exc) == "limite_temporario_ocr" else "falha_ocr"
                    tentativa.erro = problema(tipo, f"OCR não concluído na região ({type(exc).__name__}).", n)
                    problemas.append(tentativa.erro)
                    break
            # Só leitura reconhecível encerra as tentativas; linhas incertas seguem preservadas
            # se nenhuma alternativa for melhor.
            sinal = any(b.qualidade_ocr == "reconhecivel" for b in tentativa.blocos)
            if sinal_primario:
                for b in tentativa.blocos:
                    b.descarte = "alternativa_para_conferencia_numerica"
                break
            if sinal:
                for b in preferido:
                    b.descarte = "tentativa_anterior_sem_sinal"
                preferido = tentativa.blocos
                sinal_primario = True
                if embutida and not i and any(re.search(r"\b[12][0-9]{3}\b", b.texto_bruto) for b in preferido):
                    continue
                break
            if not preferido:
                preferido = tentativa.blocos
            else:
                for b in tentativa.blocos:
                    b.descarte = "tentativa_alternativa_sem_sinal"
    return preferido, problemas


def _comparavel(texto):
    # Aspas tipográficas, caixa e espaços são variações de apresentação.
    # Separadores internos de números/datas e demais sinais permanecem no cotejo.
    texto = unicodedata.normalize("NFC", texto.casefold()).translate(str.maketrans("", "", "\"“”«»"))
    return re.findall(r"\w+(?:[./:,-]\w+)*|[^\w\s]", texto)


def deduplicar(bloco, nativas, sha=""):
    if bloco.confirmacao != "a_confirmar":
        return
    x0, top, x1, bottom = bloco.bbox
    perto = (x0-8, top-8, x1+8, bottom+8)
    candidatos = [p for p in nativas if contem_centro(perto, p.bbox)]
    candidatos.sort(key=lambda p: (round(p.bbox[1] / 6), p.bbox[0]))
    if not candidatos:
        return
    texto_nativo = normalizar(" ".join(p.texto for p in candidatos), sha)[0]
    a, b = _comparavel(bloco.texto_bruto), _comparavel(texto_nativo)
    if not a or not b:
        return
    cotejo = SequenceMatcher(None, a, b, autojunk=False)
    if not set(a).intersection(b) and not (
            any(c.isdigit() for c in bloco.texto_bruto) and any(c.isdigit() for c in texto_nativo)):
        return
    apenas_ocr, apenas_nativo = [], []
    for operacao, ini_a, fim_a, ini_b, fim_b in cotejo.get_opcodes():
        if operacao != "equal":
            apenas_ocr.extend(a[ini_a:fim_a])
            apenas_nativo.extend(b[ini_b:fim_b])
    # Similaridade é evidência de comparação, nunca autorização para suprimir diferenças.
    igual = a == b
    motivo = "duplicado_nativo" if igual else "divergencia_ocr_nativo"
    bloco.comparacao_ocr = ComparacaoOCR(texto_nativo=texto_nativo,
        bbox_nativo=envolver(p.bbox for p in candidatos), similaridade=cotejo.ratio(),
        motivo=motivo, apenas_nativo=apenas_nativo, apenas_ocr=apenas_ocr)
    if igual:
        bloco.descarte = motivo
        bloco.texto_tratado = ""
