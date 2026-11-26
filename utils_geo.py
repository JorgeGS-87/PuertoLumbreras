"""
utils_geo.py
Utilidades geométricas y de normalización de datos GIS, sin estado propio.
Extraído de app.py como parte de la reorganización en blueprints (paso 1/9).
"""
import json
import re
import unicodedata
from math import radians, sin, cos, sqrt, atan2

import geopandas as gpd
from flask import Response


def distanciaLatLon(p1, p2):
    # Distancia en metros entre dos puntos (lat, lon) usando la fórmula de Haversine
    lat1, lon1 = radians(p1[0]), radians(p1[1])
    lat2, lon2 = radians(p2[0]), radians(p2[1])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = sin(dlat/2)**2 + cos(lat1) * cos(lat2) * sin(dlon/2)**2
    return 6371000 * 2 * atan2(sqrt(a), sqrt(1 - a))


def normalizar_lanes(valor):
    # Normaliza el número de carriles, asegurando que sea un entero positivo.
    if valor is None or str(valor).strip().lower() in ('', 'none', 'nan', 'null'):
        return 1
    try:
        return max(1, int(float(valor)))
    except Exception:
        return 1


def normalizar_maxspeed(valor):
    # Normaliza el valor de velocidad máxima, extrayendo el número y asegurando que esté entre 10 y 120 km/h.
    if valor is None or str(valor).strip().lower() in ('', 'none', 'nan', 'null'):
        return 50
    try:
        if isinstance(valor, str):
            nums = re.findall(r'\d+', valor)
            speed = int(nums[0]) if nums else 50
        else:
            speed = int(float(valor))
        return max(10, min(120, speed))
    except Exception:
        return 50


def normalizar_texto(texto):
    if texto is None:
        return ''
    txt = str(texto).strip().lower()
    txt = unicodedata.normalize('NFD', txt)
    txt = re.sub(r'[\u0300-\u036f]', '', txt)
    txt = re.sub(r'\s+', ' ', txt)
    return txt


def EPSG4258(filepath):
    """
    Lee un archivo GeoJSON/SHP y lo garantiza en EPSG:4258 (ETRS89 geográfico),
    sistema de referencia oficial del proyecto.

    ETRS89 y WGS84 comparten el elipsoide GRS80; sus coordenadas geográficas
    difieren menos de 1 m en la Península Ibérica, por lo que Leaflet las
    renderiza directamente sin conversión adicional.

    Si el CRS no está definido se infiere por el rango de coordenadas:
      - valores > 180  →  EPSG:25830 (UTM 30N / ETRS89)
      - en caso contrario →  EPSG:4258 ya geográfico
    """
    gdf = gpd.read_file(filepath)
    if gdf.crs is None:
        b = gdf.total_bounds
        gdf = gdf.set_crs('EPSG:25830' if (abs(b[0]) > 180 or abs(b[2]) > 180) else 'EPSG:4258')
    if gdf.crs.to_epsg() != 4258:
        gdf = gdf.to_crs('EPSG:4258')
    mask = ~gdf.geometry.is_valid
    if mask.any():
        gdf.loc[mask, 'geometry'] = gdf.loc[mask, 'geometry'].buffer(0)
    gdf = gdf[gdf.geometry.is_valid].copy()
    return gdf

# Alias de compatibilidad interna
EPSG4326 = EPSG4258


def gdf_json(gdf):
    """Convierte un GeoDataFrame a respuesta JSON utf-8 etiquetada como EPSG:4258."""
    gdf = gdf.copy()
    for col in gdf.columns:
        if col != 'geometry':
            try:
                gdf[col] = gdf[col].astype(str)
            except Exception:
                pass
    data = json.loads(gdf.to_json())
    # CRS oficial del proyecto: ETRS89 geográfico (EPSG:4258)
    data['crs'] = {'type': 'name', 'properties': {'name': 'EPSG:4258'}}
    return Response(json.dumps(data, ensure_ascii=False), mimetype='application/json; charset=utf-8')


def _normalizar_nombre_via(nombre):
    """
    Normaliza un nombre de vía para comparación aproximada:
    minúsculas, sin tildes, sin prefijos de tipo (calle, avenida, etc.).
    """
    if not nombre:
        return ''
    nfd = unicodedata.normalize('NFD', str(nombre))
    sin_tildes = ''.join(c for c in nfd if unicodedata.category(c) != 'Mn')
    s = sin_tildes.lower().strip()
    for prefijo in ('calle ', 'avenida ', 'avda. ', 'avda ', 'plaza ', 'paseo ',
                    'carretera ', 'camino ', 'ronda ', 'travesia ', 'travesía ',
                    'glorieta ', 'rambla ', 'urbanizacion ', 'urbanización '):
        if s.startswith(prefijo):
            s = s[len(prefijo):]
            break
    return s.strip()