"""
capas_tabla.py
Capas que expone /tabla (fase 6a), todas en EPSG:4258 y con un «fid» estable:

  vias            Vías_PuertoLumbreras.zip (SRC del archivo: 4326)  → fid = fid_ del shapefile
  pois            PuntosDinteres.zip       (SRC del archivo: 3857)  → fid = orden en el archivo (1…n)
  obstaculos      tabla SQL obstaculos_compartidos (4258)           → fid = id   (solo registrados)
  mis_obstaculos  SesionObstaculos del propio usuario (4258)        → fid = 1…n  (solo registrados)
  eventos         tabla SQL eventos_compartidos (4258)              → fid = id

Vías y POIs se leen tal cual están en su archivo (sin normalizar maxspeed ni
lanes: lo que se ve y se exporta son los datos, no la copia que usa el grafo),
en 2D (los archivos traen Z = 0) y se guardan en caché mientras el archivo no cambie. El mapa y la API siempre
trabajan en 4258; los cálculos en metros usan EPSG:25830.
"""
import json
import os
import threading
from datetime import datetime

import geopandas as gpd
import pandas as pd
import shapely
from shapely.geometry import Point, Polygon

from utils_geo import EPSG4258

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DIR_DATOS = os.path.join(BASE_DIR, 'static', 'data')
SRC = 'EPSG:4258'

_ROLES_TODOS = ('invitado', 'registrado', 'admin', None)
_ROLES_REG = ('registrado', 'admin')

# id → nombre, color del panel, tipo de geometría, roles que la ven, metadatos
CAPAS = {
    'vias': {
        'nombre': 'Vías', 'color': '#64748b', 'geom': 'linea', 'roles': _ROLES_TODOS,
        'titulo': 'Vías de Puerto Lumbreras',
        'resumen': 'Red viaria usada por GeoRuta para el cálculo de rutas (recorte del término municipal).',
        'licencia': 'ODbL', 'derechos': '© OpenStreetMap contributors', 'palabras': ['transportation'],
        'archivo_src': 'EPSG:4326 (Vías_PuertoLumbreras.zip)',
    },
    'pois': {
        'nombre': 'Puntos de interés', 'color': '#2563eb', 'geom': 'punto', 'roles': _ROLES_TODOS,
        'titulo': 'Puntos de interés de Puerto Lumbreras',
        'resumen': 'Centros de salud, centros escolares, farmacias, gasolineras y otros puntos de interés.',
        'licencia': 'Según el campo «fuente» de cada punto', 'derechos': '', 'palabras': ['location'],
        'archivo_src': 'EPSG:3857 (PuntosDinteres.zip)',
    },
    'obstaculos': {
        'nombre': 'Obstáculos compartidos', 'color': '#ea580c', 'geom': 'punto', 'roles': _ROLES_REG,
        'titulo': 'Obstáculos de la capa compartida',
        'resumen': 'Obstáculos que los usuarios registrados comparten en tiempo real.',
        'licencia': 'Uso interno del proyecto GeoRuta', 'derechos': '', 'palabras': ['transportation'],
        'archivo_src': 'EPSG:4258 (base de datos)',
    },
    'mis_obstaculos': {
        'nombre': 'Mis obstáculos', 'color': '#c2410c', 'geom': 'punto', 'roles': _ROLES_REG,
        'titulo': 'Mis obstáculos (guardados)',
        'resumen': 'Obstáculos privados del usuario, tal como se guardaron en su sesión.',
        'licencia': 'Uso interno del proyecto GeoRuta', 'derechos': '', 'palabras': ['transportation'],
        'archivo_src': 'EPSG:4258 (sesión del usuario)',
    },
    'eventos': {
        'nombre': 'Eventos', 'color': '#15803d', 'geom': 'poligono', 'roles': _ROLES_TODOS,
        'titulo': 'Eventos (zonas con horario)',
        'resumen': 'Zonas con horario que penalizan las vías de dentro mientras están activas.',
        'licencia': 'Uso interno del proyecto GeoRuta', 'derechos': '', 'palabras': ['society'],
        'archivo_src': 'EPSG:4258 (base de datos)',
    },
}
ORDEN = ['vias', 'pois', 'obstaculos', 'mis_obstaculos', 'eventos']
NOMBRE_NIVEL = {1: 'Precaución', 2: 'Peligro', 3: 'Bloqueado'}


class CapaNoDisponible(LookupError):
    """La capa no existe o el rol no puede verla (el mensaje dice cuál)."""
    def __init__(self, mensaje, estado=404):
        super().__init__(mensaje)
        self.estado = estado


def puede_ver(capa_id, rol):
    info = CAPAS.get(capa_id)
    return bool(info) and rol in info['roles']


def capas_para(rol):
    return [c for c in ORDEN if puede_ver(c, rol)]


# ── Archivos (con caché por fecha de modificación) ──────────────────────────

_cache = {}
_cache_lock = threading.Lock()


def _leer_cacheado(clave, ruta, lector):
    marca = os.path.getmtime(ruta)
    with _cache_lock:
        if clave in _cache and _cache[clave][0] == (ruta, marca):
            return _cache[clave][1]
    gdf = lector(ruta)
    with _cache_lock:
        _cache[clave] = ((ruta, marca), gdf)
    return gdf


def _ordenar(gdf):
    # Los archivos traen Z = 0 en todos los vértices: se trabaja en 2D (mapa, cálculos y exportación)
    gdf = gdf.set_geometry(shapely.force_2d(gdf.geometry.to_numpy()), crs=gdf.crs)
    cols = ['fid'] + [c for c in gdf.columns if c not in ('fid', 'geometry')] + ['geometry']
    return gdf[cols]


def _leer_vias(ruta):
    gdf = EPSG4258('zip://' + ruta)
    gdf = gdf.rename(columns={'fid_': 'fid'}).reset_index(drop=True)
    # Alguna vía añadida a mano no trae fid_: se le da el siguiente libre (determinista
    # mientras el archivo no cambie)
    faltan = gdf['fid'].isna()
    if faltan.any():
        siguiente = int(gdf['fid'].max()) + 1 if (~faltan).any() else 1
        gdf.loc[faltan, 'fid'] = range(siguiente, siguiente + int(faltan.sum()))
    gdf['fid'] = gdf['fid'].astype('int64')
    if not gdf['fid'].is_unique:
        raise ValueError('fid_ repetido en la capa de vías')
    return _ordenar(gdf.reset_index(drop=True))


def _leer_pois(ruta):
    gdf = EPSG4258('zip://' + ruta).reset_index(drop=True)
    gdf.insert(0, 'fid', range(1, len(gdf) + 1))
    gdf['fid'] = gdf['fid'].astype('int64')
    return _ordenar(gdf)


def _vias():
    return _leer_cacheado('vias', os.path.join(DIR_DATOS, 'Vías_PuertoLumbreras.zip'), _leer_vias)


def _pois():
    return _leer_cacheado('pois', os.path.join(DIR_DATOS, 'PuntosDinteres.zip'), _leer_pois)


# ── Base de datos ────────────────────────────────────────────────────────────

def _vacia(columnas):
    return gpd.GeoDataFrame({c: pd.Series(dtype='object') for c in columnas},
                            geometry=gpd.GeoSeries([], crs=SRC), crs=SRC)


def _obstaculos():
    from models import ObstaculoCompartido
    filas = ObstaculoCompartido.query.order_by(ObstaculoCompartido.id).all()
    cols = ['fid', 'obs_id', 'nivel_val', 'nivel', 'calle', 'autor', 'creado_en', 'modificado_por', 'modificado_en']
    if not filas:
        return _vacia(cols)
    datos = []
    for o in filas:
        n = max(1, min(3, o.nivel_val or 1))
        datos.append({'fid': o.id, 'obs_id': o.obs_id, 'nivel_val': n, 'nivel': NOMBRE_NIVEL[n],
                      'calle': o.portal or None, 'autor': o.autor,
                      'creado_en': _fecha(o.creado_en),
                      'modificado_por': o.modificado_por,
                      'modificado_en': _fecha(o.modificado_en) if o.modificado_por else None,
                      'geometry': Point(o.lng, o.lat)})
    return gpd.GeoDataFrame(datos, geometry='geometry', crs=SRC)[cols + ['geometry']]


def _nivel_de_obstruccion(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 1
    return min((1, 2, 3), key=lambda n: abs({1: 0.33, 2: 0.67, 3: 0.99}[n] - x))


def _mis_obstaculos(usuario):
    from models import SesionObstaculos
    cols = ['fid', 'obs_id', 'nivel_val', 'nivel', 'calle']
    reg = SesionObstaculos.query.filter_by(usuario=usuario).first() if usuario else None
    try:
        lista = json.loads(reg.datos_json) if reg else []
    except (TypeError, ValueError):
        lista = []
    datos = []
    for o in lista if isinstance(lista, list) else []:
        try:
            lat, lng = float(o['lat']), float(o['lng'])
        except (KeyError, TypeError, ValueError):
            continue
        n = _nivel_de_obstruccion(o.get('obstruccion'))
        datos.append({'fid': len(datos) + 1, 'obs_id': str(o.get('obsId') or '') or None, 'nivel_val': n,
                      'nivel': NOMBRE_NIVEL[n], 'calle': str(o.get('portal') or '') or None,
                      'geometry': Point(lng, lat)})
    if not datos:
        return _vacia(cols)
    return gpd.GeoDataFrame(datos, geometry='geometry', crs=SRC)[cols + ['geometry']]


def _eventos():
    from eventos_compartidos_bp import evento_a_dict
    from models import EventoCompartido
    cols = ['fid', 'nombre', 'inicio', 'fin', 'duracion_h', 'nivel_val', 'nivel', 'autor',
            'creado_en', 'modificado_por', 'modificado_en']
    filas = EventoCompartido.query.order_by(EventoCompartido.id).all()
    if not filas:
        return _vacia(cols)
    datos = []
    for ev in filas:
        d = evento_a_dict(ev)
        datos.append({'fid': d['id'], 'nombre': d['nombre'], 'inicio': d['inicio'], 'fin': d['fin'],
                      'duracion_h': d['duracion'], 'nivel_val': d['nivel'], 'nivel': NOMBRE_NIVEL[d['nivel']],
                      'autor': d['autor'], 'creado_en': d['creado_en'],
                      'modificado_por': d['modificado_por'], 'modificado_en': d['modificado_en'],
                      'geometry': Polygon([(lon, lat) for lat, lon in d['vertices']])})
    return gpd.GeoDataFrame(datos, geometry='geometry', crs=SRC)[cols + ['geometry']]


def _fecha(valor):
    return valor.strftime('%Y-%m-%dT%H:%M:%SZ') if isinstance(valor, datetime) else None


# ── API del módulo ───────────────────────────────────────────────────────────

def cargar(capa_id, rol, usuario=None):
    """GeoDataFrame (EPSG:4258, columna fid) de la capa, comprobando el rol."""
    if capa_id not in CAPAS:
        raise CapaNoDisponible('La capa no existe', 404)
    if not puede_ver(capa_id, rol):
        raise CapaNoDisponible('Esta capa solo la ven los usuarios registrados', 403)
    if capa_id == 'vias':
        return _vias().copy()
    if capa_id == 'pois':
        return _pois().copy()
    if capa_id == 'obstaculos':
        return _obstaculos()
    if capa_id == 'mis_obstaculos':
        return _mis_obstaculos(usuario)
    return _eventos()


def tipo_campo(serie):
    if pd.api.types.is_bool_dtype(serie.dtype):
        return 'logico'
    if pd.api.types.is_integer_dtype(serie.dtype):
        return 'entero'
    if pd.api.types.is_float_dtype(serie.dtype):
        return 'decimal'
    no_nulos = serie.dropna()
    if len(no_nulos) and no_nulos.map(lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)).all():
        return 'decimal'
    return 'texto'


def describir(capa_id, gdf):
    info = CAPAS[capa_id]
    campos = [{'nombre': c, 'tipo': tipo_campo(gdf[c])} for c in gdf.columns if c != 'geometry']
    return {'id': capa_id, 'nombre': info['nombre'], 'color': info['color'], 'geom': info['geom'],
            'n': int(len(gdf)), 'campos': campos, 'src': SRC, 'src_archivo': info['archivo_src'],
            'editable': False}


def metadatos(capa_id, extra=''):
    info = CAPAS[capa_id]
    resumen = info['resumen'] + (f' {extra}' if extra else '') + \
        f' Sistema de referencia: {SRC}. Origen de los datos: {info["archivo_src"]}.'
    return {'id': f'georuta:{capa_id}', 'titulo': info['titulo'], 'resumen': resumen,
            'licencia': info['licencia'], 'derechos': info['derechos'], 'palabras': info['palabras'],
            'fecha': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'), 'src': SRC}
