"""Identidade visual reaproveitada do prototipo (prototipo/CORES.md e styles.css).

As cores-base ficam em .streamlit/config.toml; aqui ficam apenas ajustes que o
tema nao cobre. O HTML inserido e estatico e nunca recebe dados do usuario.
"""

CORES = {
    "brand": "#1D357F",
    "brand_deep": "#000444",
    "brand_light": "#EAF0FB",
    "accent": "#009AE5",
    "accent_dark": "#0075AD",
    "ink": "#14243C",
    "muted": "#5E6D83",
    "line": "#DFE5F0",
}

CSS = f"""
<style>
  :focus-visible {{ outline: 3px solid {CORES["accent_dark"]} !important; outline-offset: 3px; }}
  .edu-cabecalho {{ display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 14px;
    padding-bottom: 10px; margin-bottom: 4px; border-bottom: 1px solid {CORES["line"]}; }}
  .edu-marca {{ color: {CORES["brand_deep"]}; font-size: 1.45rem; font-weight: 750; letter-spacing: -.03em; }}
  .edu-marca strong {{ color: {CORES["brand"]}; }}
  .edu-subtitulo {{ color: {CORES["muted"]}; font-size: .78rem; font-weight: 650;
    letter-spacing: .1em; text-transform: uppercase; }}
  .edu-aviso {{ margin: 8px 0 18px; padding: 8px 14px; border-radius: 8px; background: {CORES["brand_light"]};
    color: {CORES["ink"]}; font-size: .9rem; }}
  .edu-aviso strong {{ color: {CORES["brand"]}; }}
</style>
"""

CABECALHO = """
<header class="edu-cabecalho">
  <span class="edu-marca">EduOrienta <strong>MT</strong></span>
  <span class="edu-subtitulo">Portal de atendimento educacional</span>
</header>
<div class="edu-aviso" role="note">
  <strong>Protótipo acadêmico</strong> · dados fictícios.
  Não é um canal oficial da SEDUC-MT e nenhum pedido é enviado à Secretaria.
</div>
"""
