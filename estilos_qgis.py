"""
estilos_qgis.py
Estilos QGIS (QML) y metadatos (QMD) de las capas que exporta /tabla.

La simbología no se copia: se lee de static/js/layers/symbology.js (la misma
que pinta el mapa) con expresiones regulares estrictas. Si el archivo cambia de
forma que ya no se puede leer, falla de forma visible (y lo detecta un test).
"""
import os
import re
from functools import lru_cache
from xml.sax.saxutils import escape, quoteattr

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RUTA_SIMBOLOGIA = os.path.join(BASE_DIR, 'static', 'js', 'layers', 'symbology.js')
VERSION_QGIS = '3.34.12-Prizren'
DOCTYPE = "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>"

# Colores de los niveles de la v3 (window.v3Niveles de v3-obstaculos.js)
NIVELES = {1: ('Precaución', '#eab308'), 2: ('Peligro', '#ea580c'), 3: ('Bloqueado', '#dc2626')}


def _bloque(texto, nombre):
    m = re.search(r'const\s+' + nombre + r'\s*=\s*([\{\[])(.*?)^[\}\]];', texto, re.S | re.M)
    if not m:
        raise ValueError(f'No se encuentra {nombre} en symbology.js')
    return m.group(2)


@lru_cache(maxsize=1)
def simbologia():
    """{'vias': {highway: (color, grosor_px, dash|None)}, 'puntos': {tipo: color},
    'paleta_puntos': [colores], 'libre': índice de la paleta para tipos nuevos}"""
    texto = open(RUTA_SIMBOLOGIA, encoding='utf-8').read()
    vias = {}
    for linea in _bloque(texto, 'simbologiaVias').splitlines():
        linea = linea.strip()
        if not linea:
            continue
        m = re.fullmatch(r"'(\w+)':\s*\{\s*color:\s*'(#[0-9A-Fa-f]{6})',\s*weight:\s*([\d.]+),\s*"
                         r"dashArray:\s*(null|'[\d.,\s]+')\s*\},?", linea)
        if not m:
            raise ValueError(f'Línea de simbologiaVias no reconocida: {linea}')
        dash = None if m.group(4) == 'null' else m.group(4).strip("'")
        vias[m.group(1)] = (m.group(2).lower(), float(m.group(3)), dash)
    puntos = {}
    for linea in _bloque(texto, 'simbologiaPuntos').splitlines():
        linea = linea.strip()
        if not linea:
            continue
        m = re.fullmatch(r"'([^']+)':\s*'(#[0-9A-Fa-f]{6})',?", linea)
        if not m:
            raise ValueError(f'Línea de simbologiaPuntos no reconocida: {linea}')
        puntos[m.group(1)] = m.group(2).lower()
    paleta = [c.lower() for c in re.findall(r"'(#[0-9A-Fa-f]{6})'", _bloque(texto, 'puntosAttrPalette'))]
    libre = re.search(r'const\s+PUNTOS_COLOR_LIBRE\s*=\s*(\d+)\s*;', texto)
    if 'default' not in vias or not paleta or not libre:
        raise ValueError('symbology.js incompleto (default, paleta o PUNTOS_COLOR_LIBRE)')
    return {'vias': vias, 'puntos': puntos, 'paleta_puntos': paleta, 'libre': int(libre.group(1))}


def colores_puntos(tipos):
    """Color de cada tipo de POI: el fijo de simbologiaPuntos o, para los demás,
    la paleta por orden desde PUNTOS_COLOR_LIBRE (como el mapa)."""
    s = simbologia()
    out, i = {}, s['libre']
    for t in tipos:
        if t in s['puntos']:
            out[t] = s['puntos'][t]
        else:
            out[t] = s['paleta_puntos'][i % len(s['paleta_puntos'])]
            i += 1
    return out


# ── QML ──────────────────────────────────────────────────────────────────────

def _rgba(color, alfa=255):
    c = color.lstrip('#')
    return f'{int(c[0:2], 16)},{int(c[2:4], 16)},{int(c[4:6], 16)},{alfa}'


def _opciones(**kw):
    return ''.join(f'<Option name="{k}" type="QString" value={quoteattr(str(v))}/>' for k, v in kw.items())


def _simbolo_linea(nombre, color, grosor_px, dash=None, alfa=0.9):
    dash_qgis = ';'.join(x.strip() for x in dash.split(',')) if dash else '5;2'
    capa = _opciones(line_color=_rgba(color), line_width=grosor_px, line_width_unit='Pixel',
                     line_style='solid', capstyle='round', joinstyle='round',
                     use_custom_dash='1' if dash else '0', customdash=dash_qgis, customdash_unit='Pixel')
    return (f'<symbol type="line" name="{nombre}" alpha="{alfa}" clip_to_extent="1" force_rhr="0">'
            f'<layer class="SimpleLine" enabled="1" locked="0" pass="0"><Option type="Map">{capa}</Option></layer></symbol>')


def _simbolo_punto(nombre, color, tam_mm=3.4):
    capa = _opciones(color=_rgba(color), name='circle', size=tam_mm, size_unit='MM',
                     outline_color='255,255,255,255', outline_width=0.5, outline_width_unit='MM',
                     outline_style='solid', joinstyle='round')
    return (f'<symbol type="marker" name="{nombre}" alpha="1" clip_to_extent="1" force_rhr="0">'
            f'<layer class="SimpleMarker" enabled="1" locked="0" pass="0"><Option type="Map">{capa}</Option></layer></symbol>')


def _simbolo_poligono(nombre, color):
    capa = _opciones(color=_rgba(color, 46), style='solid', outline_color=_rgba(color, 230),
                     outline_style='solid', outline_width=0.66, outline_width_unit='MM', joinstyle='round')
    return (f'<symbol type="fill" name="{nombre}" alpha="1" clip_to_extent="1" force_rhr="0">'
            f'<layer class="SimpleFill" enabled="1" locked="0" pass="0"><Option type="Map">{capa}</Option></layer></symbol>')


def _categorizado(campo, categorias, simbolos, tipo_valor='string'):
    """categorias: [(valor, etiqueta)] en el mismo orden que simbolos."""
    cats = ''.join(f'<category value={quoteattr(str(v))} symbol="{i}" label={quoteattr(str(e))} '
                   f'render="true" type="{tipo_valor}"/>' for i, (v, e) in enumerate(categorias))
    return (f'<renderer-v2 type="categorizedSymbol" attr={quoteattr(campo)} symbollevels="0" '
            f'enableorderby="0" forceraster="0" referencescale="-1">'
            f'<categories>{cats}</categories><symbols>{"".join(simbolos)}</symbols></renderer-v2>')


def renderer_capa(tipo, gdf, campo_tipo_poi='tipo', color=None):
    """Elemento <renderer-v2> para la capa (tipo: vias, pois, obstaculos, eventos u otra)."""
    if tipo == 'vias':
        s = simbologia()['vias']
        presentes = [v for v in s if v != 'default']
        cats = [(k, k) for k in presentes] + [('', 'Otras')]
        sims = [_simbolo_linea(str(i), *s[k]) for i, k in enumerate(presentes)]
        sims.append(_simbolo_linea(str(len(presentes)), *s['default']))
        return _categorizado('highway', cats, sims)
    if tipo == 'pois' and campo_tipo_poi in gdf.columns:
        tipos = sorted({str(t) for t in gdf[campo_tipo_poi].dropna() if str(t).strip()})
        col = colores_puntos(tipos)
        cats = [(t, t) for t in tipos]
        sims = [_simbolo_punto(str(i), col[t]) for i, t in enumerate(tipos)]
        return _categorizado(campo_tipo_poi, cats, sims)
    if tipo in ('obstaculos', 'mis_obstaculos', 'eventos'):
        cats = [(n, f'{n} · {NIVELES[n][0]}') for n in (1, 2, 3)]
        hacer = _simbolo_poligono if tipo == 'eventos' else _simbolo_punto
        sims = [hacer(str(i), NIVELES[n][1]) for i, n in enumerate((1, 2, 3))]
        return _categorizado('nivel_val', cats, sims, 'integer')
    geom = _tipo_geom(gdf)
    color = color or '#7c3aed'
    simbolo = {'linea': _simbolo_linea('0', color, 2), 'poligono': _simbolo_poligono('0', color)}.get(
        geom, _simbolo_punto('0', color))
    return f'<renderer-v2 type="singleSymbol" symbollevels="0" enableorderby="0" forceraster="0" referencescale="-1"><symbols>{simbolo}</symbols></renderer-v2>'


def _tipo_geom(gdf):
    tipos = set(gdf.geometry.geom_type.dropna()) if len(gdf) else set()
    if tipos and tipos <= {'LineString', 'MultiLineString'}:
        return 'linea'
    if tipos and tipos <= {'Polygon', 'MultiPolygon'}:
        return 'poligono'
    return 'punto'


def qml(renderer):
    return (f'{DOCTYPE}\n<qgis version="{VERSION_QGIS}" styleCategories="Symbology">\n'
            f'{renderer}\n</qgis>\n')


# ── Metadatos (QMD, el formato de metadatos de capa de QGIS) ────────────────

def recurso_metadatos(meta):
    """Hijos de <resourceMetadata> / <qgis> con título, resumen, licencia, etc."""
    claves = ''.join(f'<keyword>{escape(k)}</keyword>' for k in meta.get('palabras', []))
    return (f'<identifier>{escape(meta["id"])}</identifier><parentidentifier>georuta</parentidentifier>'
            f'<language>spa</language><type>dataset</type>'
            f'<title>{escape(meta["titulo"])}</title><abstract>{escape(meta["resumen"])}</abstract>'
            f'<keywords vocabulary="gmd:topicCategory">{claves}</keywords>'
            f'<links/><dates><date type="Created" value="{escape(meta["fecha"])}"/></dates>'
            f'<fees></fees><rights>{escape(meta.get("derechos", ""))}</rights>'
            f'<license>{escape(meta["licencia"])}</license><encoding>UTF-8</encoding>'
            f'<crs><spatialrefsys nativeFormat="Wkt"><authid>{escape(meta["src"])}</authid></spatialrefsys></crs>')


def qmd(meta):
    return f'{DOCTYPE}\n<qgis version="{VERSION_QGIS}">{recurso_metadatos(meta)}</qgis>\n'
