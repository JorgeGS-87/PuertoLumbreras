"""
edicion_capas.py
Aplica a una capa los cambios que manda la tabla al pulsar «Guardar» (fase 6b):

  {
    "campos_nuevos":   [{"nombre": "aforo", "tipo": "entero|decimal|texto"}],
    "modificados":     [{"fid": 12, "props": {"name": "Calle Mayor"}, "geometry": {GeoJSON}}],
    "nuevos":          [{"props": {...}, "geometry": {GeoJSON}}],
    "borrados":        [3, 7],
    "campos_borrados": ["aforo"]
  }

Las geometrías llegan en EPSG:4258 (las del mapa). Todo se valida antes de tocar
nada: si algo no vale, no se aplica ningún cambio (y el mensaje dice qué y dónde).
Los objetos nuevos reciben fid = el mayor que ha existido + 1 (no se reutilizan).
"""
import math
import re

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import shape

import importar_capas

MAX_CAMBIOS = 5000
MAX_TEXTO = 2000
MAX_CAMPOS = 100
RESERVADOS = {'fid', 'geometry', 'geom', 'ogc_fid'}
TIPOS = ('entero', 'decimal', 'texto')
_RE_CAMPO = re.compile(r'^[^\W\d]\w{0,62}$', re.UNICODE)
FAMILIA_GEOJSON = {'Point': 'punto', 'MultiPoint': 'punto', 'LineString': 'linea', 'MultiLineString': 'linea',
                   'Polygon': 'poligono', 'MultiPolygon': 'poligono'}


class ErrorEdicion(ValueError):
    pass


def validar_nombre_campo(nombre, existentes=()):
    if not isinstance(nombre, str) or not _RE_CAMPO.match(nombre.strip()):
        raise ErrorEdicion('Nombre de campo no válido: letras, números y _ (empieza por letra, hasta 63)')
    nombre = nombre.strip()
    if nombre.lower() in RESERVADOS:
        raise ErrorEdicion(f'«{nombre}» es un nombre reservado')
    if nombre.lower() in {c.lower() for c in existentes}:
        raise ErrorEdicion(f'Ya hay un campo «{nombre}»')
    return nombre


def convertir_valor(v, tipo, campo, fid=None):
    """Valor del cliente → valor del tipo del campo (o ErrorEdicion)."""
    donde = f' (fid {fid})' if fid is not None else ''
    if v is None or (isinstance(v, str) and v.strip() == '' and tipo != 'texto'):
        return None
    if tipo == 'texto':
        if isinstance(v, bool):
            v = 'true' if v else 'false'
        if isinstance(v, (int, float)):
            v = str(v)
        if not isinstance(v, str):
            raise ErrorEdicion(f'«{campo}»{donde}: se esperaba un texto')
        if len(v) > MAX_TEXTO:
            raise ErrorEdicion(f'«{campo}»{donde}: el texto pasa de {MAX_TEXTO} caracteres')
        return v
    if isinstance(v, bool):
        raise ErrorEdicion(f'«{campo}»{donde}: se esperaba un número')
    if isinstance(v, str):
        t = v.strip().replace(' ', '')
        if ',' in t and '.' not in t:
            t = t.replace(',', '.')
        try:
            v = float(t) if tipo == 'decimal' or '.' in t or 'e' in t.lower() else int(t)
        except ValueError:
            raise ErrorEdicion(f'«{campo}»{donde}: «{v}» no es un número')
    if not isinstance(v, (int, float)) or (isinstance(v, float) and not math.isfinite(v)):
        raise ErrorEdicion(f'«{campo}»{donde}: se esperaba un número')
    if tipo == 'entero':
        if isinstance(v, float):
            if not v.is_integer():
                raise ErrorEdicion(f'«{campo}»{donde}: {v} no es un número entero')
            v = int(v)
        if abs(v) > 2 ** 63 - 1:
            raise ErrorEdicion(f'«{campo}»{donde}: número demasiado grande')
        return int(v)
    return float(v)


def geometria(dato, familia, donde=''):
    """GeoJSON (EPSG:4258) → geometría válida de la familia de la capa."""
    if not isinstance(dato, dict) or dato.get('type') not in FAMILIA_GEOJSON:
        raise ErrorEdicion(f'Geometría no válida{donde}')
    if FAMILIA_GEOJSON[dato['type']] != familia:
        nombres = importar_capas.NOMBRES_FAMILIA
        raise ErrorEdicion(f'Esta capa es de {nombres[familia]}: no admite {nombres[FAMILIA_GEOJSON[dato["type"]]]}{donde}')
    try:
        g = shape(dato)
    except Exception:
        raise ErrorEdicion(f'Geometría no válida{donde}')
    if g.is_empty:
        raise ErrorEdicion(f'Geometría vacía{donde}')
    coords = shapely.get_coordinates(g)
    if len(coords) > 100000 or not np.isfinite(coords).all():
        raise ErrorEdicion(f'Geometría no válida{donde}')
    o, s, e, n = importar_capas.ESPANA
    if not ((coords[:, 0] >= o).all() and (coords[:, 0] <= e).all() and (coords[:, 1] >= s).all() and (coords[:, 1] <= n).all()):
        raise ErrorEdicion(f'La geometría cae fuera de España{donde}')
    g = shapely.force_2d(g)
    if familia == 'linea' and g.length == 0:
        raise ErrorEdicion(f'La línea necesita al menos dos puntos distintos{donde}')
    if familia == 'poligono':
        if not g.is_valid:
            g = importar_capas._partes_de_familia(shapely.make_valid(g), 'poligono')
        if g is None or g.area == 0:
            raise ErrorEdicion(f'El polígono necesita al menos tres puntos que no estén alineados{donde}')
    return g


def _lista(cambios, clave):
    v = cambios.get(clave) or []
    if not isinstance(v, list):
        raise ErrorEdicion(f'«{clave}» debe ser una lista')
    return v


def aplicar(gdf, tipos, cambios, familia, protegidos=(), limite=MAX_CAMBIOS):
    """gdf (EPSG:4258, con fid) + cambios → (gdf nuevo, tipos nuevos, resumen).
    limite: cambios como máximo (None sin límite: la calculadora puede tocar toda la capa)."""
    if not isinstance(cambios, dict):
        raise ErrorEdicion('Cambios no válidos')
    claves = ('campos_nuevos', 'modificados', 'nuevos', 'borrados', 'campos_borrados')
    listas = {k: _lista(cambios, k) for k in claves}
    if sum(len(v) for v in listas.values()) == 0:
        raise ErrorEdicion('No hay cambios que guardar')
    if limite and sum(len(v) for v in listas.values()) > limite:
        raise ErrorEdicion(f'Demasiados cambios de una vez (como máximo {limite}): guarda por partes')
    gdf = gdf.copy()
    tipos = dict(tipos)
    resumen = {k: 0 for k in claves}

    # 1. Campos nuevos
    for c in listas['campos_nuevos']:
        if not isinstance(c, dict) or c.get('tipo') not in TIPOS:
            raise ErrorEdicion('Campo nuevo no válido (nombre y tipo: entero, decimal o texto)')
        nombre = validar_nombre_campo(c.get('nombre'), list(tipos))
        if len(tipos) >= MAX_CAMPOS:
            raise ErrorEdicion(f'Demasiados campos (como máximo {MAX_CAMPOS})')
        tipos[nombre] = c['tipo']
        gdf[nombre] = pd.Series([None] * len(gdf), index=gdf.index, dtype=object)
        resumen['campos_nuevos'] += 1

    existentes = set(int(f) for f in gdf['fid'])
    fila_de = {int(f): i for i, f in zip(gdf.index, gdf['fid'])}

    def props_validas(props, fid=None):
        if props is None:
            return {}
        if not isinstance(props, dict):
            raise ErrorEdicion('Atributos no válidos')
        out = {}
        for campo, v in props.items():
            if campo == 'fid':
                continue
            if campo not in tipos:
                raise ErrorEdicion(f'El campo «{campo}» no existe')
            out[campo] = convertir_valor(v, tipos[campo], campo, fid)
        return out

    # 2. Modificados (atributos y/o geometría)
    for m in listas['modificados']:
        if not isinstance(m, dict) or not isinstance(m.get('fid'), int) or isinstance(m.get('fid'), bool):
            raise ErrorEdicion('Cambio no válido: falta el fid')
        fid = m['fid']
        if fid not in existentes:
            raise ErrorEdicion(f'El objeto {fid} ya no existe: recarga la capa')
        props = props_validas(m.get('props'), fid)
        i = fila_de[fid]
        for campo, v in props.items():
            if gdf[campo].dtype != object:
                gdf[campo] = gdf[campo].astype(object)
            gdf.at[i, campo] = v
        if m.get('geometry') is not None:
            gdf.at[i, 'geometry'] = geometria(m['geometry'], familia, f' (fid {fid})')
        resumen['modificados'] += 1

    # 3. Nuevos
    siguiente = (max(existentes) if existentes else 0) + 1
    filas = []
    for k, n in enumerate(listas['nuevos']):
        if not isinstance(n, dict):
            raise ErrorEdicion('Objeto nuevo no válido')
        props = props_validas(n.get('props'))
        g = geometria(n.get('geometry'), familia, f' (objeto nuevo {k + 1})')
        fila = {c: props.get(c) for c in tipos}
        fila.update({'fid': siguiente, 'geometry': g})
        filas.append(fila)
        siguiente += 1
    if filas:
        extra = gpd.GeoDataFrame(filas, geometry='geometry', crs=gdf.crs)
        for c in tipos:
            gdf[c] = gdf[c].astype(object)
            extra[c] = extra[c].astype(object)
        gdf = pd.concat([gdf, extra[gdf.columns]], ignore_index=True)
        gdf = gpd.GeoDataFrame(gdf, geometry='geometry', crs=extra.crs)
        resumen['nuevos'] = len(filas)

    # 4. Borrados
    borrar = set()
    for fid in listas['borrados']:
        if not isinstance(fid, int) or isinstance(fid, bool) or fid not in existentes:
            raise ErrorEdicion(f'No se puede borrar el objeto {fid}: no existe')
        borrar.add(fid)
    if borrar:
        gdf = gdf[~gdf['fid'].isin(borrar)]
        resumen['borrados'] = len(borrar)

    # 5. Campos borrados
    for nombre in listas['campos_borrados']:
        if nombre not in tipos:
            raise ErrorEdicion(f'El campo «{nombre}» no existe')
        if nombre in protegidos:
            raise ErrorEdicion(f'El campo «{nombre}» lo usan las rutas o el mapa: no se puede borrar')
        gdf = gdf.drop(columns=[nombre])
        tipos.pop(nombre)
        resumen['campos_borrados'] += 1

    gdf = gdf.reset_index(drop=True)
    gdf['fid'] = gdf['fid'].astype('int64')
    gdf = gdf[['fid'] + list(tipos) + ['geometry']]
    gdf.attrs['tipos'] = tipos
    return gdf, tipos, resumen


def valores_calculados(serie, tipo, campo):
    """Resultado de la calculadora → valores del tipo del campo."""
    out = []
    for fid, v in serie.items():
        if isinstance(v, float) and not math.isfinite(v):
            v = None
        if tipo == 'entero' and isinstance(v, float) and not v.is_integer():
            v = round(v)
        out.append(convertir_valor(v, tipo, campo, fid))
    return out
