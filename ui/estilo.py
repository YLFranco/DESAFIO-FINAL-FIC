"""Identidade visual da branch prototipo, aplicada às páginas Streamlit."""

from html import escape
from pathlib import Path

ARQUIVOS = Path(__file__).resolve().parent / "static" / "identidade"
FONTE = "Segoe UI, Arial, sans-serif"
CORES = {
    "ink": "#14243C",
    "ink_soft": "#344760",
    "muted": "#5E6D83",
    "brand": "#1D357F",
    "brand_dark": "#112461",
    "brand_deep": "#000444",
    "brand_light": "#EAF0FB",
    "brand_pale": "#F3F6FD",
    "accent": "#009AE5",
    "accent_dark": "#0075AD",
    "accent_light": "#E9F7FF",
    "surface": "#FFFFFF",
    "canvas": "#F5F7FB",
    "line": "#DFE5F0",
    "line_light": "#EDF0F6",
    "blue": "#29649E",
    "amber": "#925510",
    "amber_bg": "#FFF4DF",
    "red": "#B13B45",
    "red_bg": "#FFF0F1",
    "green": "#24734D",
    "green_bg": "#EAF6EE",
    "review": "#6F55A0",
    "review_bg": "#F0EBF8",
}

variaveis = "\n".join(f"--edu-{nome.replace('_', '-')}: {cor};" for nome, cor in CORES.items())
CSS = f"<style>:root {{ {variaveis} }}\n{Path(__file__).with_suffix('.css').read_text(encoding='utf-8')}</style>"


def cabecalho(pagina: str) -> str:
    return f"""
<header class="edu-topo" aria-label="EduOrienta MT">
  <a class="edu-marca-seduc" href="https://www3.seduc.mt.gov.br/" target="_blank" rel="noopener noreferrer"
     aria-label="Portal de referência da SEDUC-MT (abre em nova aba)">
    <img src="app/static/identidade/seduc-mt.png" width="533" height="144"
         alt="SEDUC · Secretaria de Estado de Educação · Governo de Mato Grosso">
  </a>
  <div class="edu-contexto">
    <span class="edu-trilha"><strong>EduOrienta MT</strong><span aria-hidden="true"> / </span>{escape(pagina)}</span>
    <span class="edu-subtitulo">Portal de atendimento educacional</span>
  </div>
</header>
<div class="edu-aviso" role="note">
  <strong>Protótipo acadêmico · dados fictícios</strong>
  <span>Use apenas dados e documentos fictícios. Nenhum pedido é enviado à SEDUC-MT.</span>
</div>
"""


RODAPE = """
<footer class="edu-rodape">
  <div class="edu-rodape-texto">
    <strong>EduOrienta MT</strong>
    <span>Mais clareza para sua vida escolar.</span>
    <small>Projeto acadêmico · Demonstração de interface · 2026</small>
  </div>
  <a class="edu-risc" href="https://risc.unemat.br/" target="_blank" rel="noopener noreferrer"
     aria-label="Conheça o RISC da UNEMAT (abre em nova aba)">
    <span class="edu-risc-marca">
      <img src="app/static/identidade/risc-unemat-original.png" width="1962" height="2132" alt="RISC · UNEMAT" loading="lazy">
    </span>
    <span class="edu-risc-texto">
      <small>Projeto acadêmico</small>
      <strong>RISC · UNEMAT</strong>
      <small>Redes Inteligentes e Soluções Criativas</small>
    </span>
  </a>
</footer>
"""
