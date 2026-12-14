"""
capas_tabla.py
Capas que expone /tabla, todas servidas en EPSG:4258 y con un «fid» estable:

  vias            DB/capas/vias.gpkg (creada desde Vías_PuertoLumbreras.zip)    → fid = fid_ del zip
  pois            DB/capas/puntos_interes.gpkg (desde PuntosDinteres.zip)       → fid = orden en el zip (1…n)
  obstaculos      tabla SQL obstaculos_compartidos (4258)           → fid = id   (solo registrados)
  mis_obstaculos  SesionObstaculos del propio usuario (4258)        → fid = 1…n  (solo registrados)
  eventos         tabla SQL eventos_compartidos (4258)              → fid = id
  u1, u2…         DB/capas/u<n>.gpkg: capas importadas, resultados de procesos y
                  capas nuevas (las ven todos; las que salen de una capa solo para
                  registrados, solo los registrados)

Vías, POIs y capas de usuario viven en almacen_capas.py (fase 6b; solo el admin
las edita). Se leen tal cual (sin normalizar maxspeed ni lanes: lo que se ve y se
exporta son los datos, no la copia que usa el grafo), en 2D. El mapa y la API
siempre trabajan en 4258 aunque una capa se guarde en otro SRC (Reproyectar); los
cálculos en metros usan EPSG:25830.
"""
import json
import os
from datetime import datetime

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point, Polygon

import almacen_capas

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
        'archivo_src': 'DB/capas/vias.gpkg (creada desde Vías_PuertoLumbreras.zip, que está en EPSG:4326)',
    },
    'pois': {
        'nombre': 'Puntos de interés', 'color': '#2563eb', 'geom': 'punto', 'roles': _ROLES_TODOS,
        'titulo': 'Puntos de interés de Puerto Lumbreras',
        'resumen': 'Centros de salud, centros escolares, farmacias, gasolineras y otros puntos de interés.',
        'licencia': 'Según el campo «fuente» de cada punto', 'derechos': '', 'palabras': ['location'],
        'archivo_src': 'DB/capas/puntos_interes.gpkg (creada desde PuntosDinteres.zip, que está en EPSG:3857)',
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
EDITABLES_BASE = ('vias', 'pois')
# Campos que usan el grafo de rutas y el mapa: se pueden editar, pero no borrar
PROTEGIDOS = {'vias': ('highway', 'oneway', 'maxspeed', 'lanes', 'name', 'junction'),
              'pois': ('Nombre', 'tipo')}
NOMBRE_NIVEL = {1: 'Precaución', 2: 'Peligro', 3: 'Bloqueado'}


class CapaNoDisponible(LookupError):
    """La capa no existe o el rol no puede verla (el mensaje dice cuál)."""
    def __init__(self, mensaje, estado=404):
        super().__init__(mensaje)
        self.estado = estado


def info(capa_id):
    """Datos de la capa (los fijos de CAPAS o los del índice para las de usuario), o None."""
    if capa_id in CAPAS:
        return CAPAS[capa_id]
    if not almacen_capas.es_usuario(capa_id):
        return None
    m = almacen_capas.meta(capa_id)
    if not m or not os.path.exists(almacen_capas.ruta(capa_id)):
        return None
    origen = {'importada': 'importada', 'proceso': 'resultado de un proceso', 'nueva': 'capa nueva'}.get(m.get('origen'), '')
    return {
        'nombre': m.get('nombre') or capa_id, 'color': m.get('color') or '#7c3aed', 'geom': m.get('geom') or 'punto',
        'roles': _ROLES_REG if m.get('roles') == 'registrados' else _ROLES_TODOS,
        'titulo': m.get('nombre') or capa_id,
        'resumen': (m.get('detalle') or '') + (f' Creada por {m["autor"]} el {m.get("creado_en", "")[:10]}.' if m.get('autor') else ''),
        'licencia': m.get('licencia') or 'La de los datos de origen', 'derechos': '', 'palabras': [],
        'archivo_src': f'{m.get("src") or SRC} ({origen or "capa de usuario"}, DB/capas)',
    }


def ids_capas():
    return ORDEN + [c for c, _ in almacen_capas.capas_usuario()]


def puede_ver(capa_id, rol):
    datos = info(capa_id)
    return bool(datos) and rol in datos['roles']


def puede_editar(capa_id, rol):
    return rol == 'admin' and (capa_id in EDITABLES_BASE or almacen_capas.es_usuario(capa_id)) and bool(info(capa_id))


def capas_para(rol):
    return [c for c in ids_capas() if puede_ver(c, rol)]


# ── Capas del almacén (DB/capas) ─────────────────────────────────────────────

def _del_almacen(capa_id):
    """Copia en EPSG:4258 (con los tipos de campo en attrs['tipos'])."""
    gdf = almacen_capas.leer(capa_id)
    tipos = dict(gdf.attrs.get('tipos') or {})
    gdf = gdf.copy()
    if gdf.crs is not None and gdf.crs.to_epsg() != 4258:
        gdf = gdf.to_crs(SRC)
    gdf.attrs['tipos'] = tipos
    return gdf


def _vias():
    return _del_almacen('vias')


def _pois():
    return _del_almacen('pois')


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
    if not info(capa_id):
        raise CapaNoDisponible('La capa no existe', 404)
    if not puede_ver(capa_id, rol):
        raise CapaNoDisponible('Esta capa solo la ven los usuarios registrados', 403)
    if capa_id in EDITABLES_BASE or almacen_capas.es_usuario(capa_id):
        return _del_almacen(capa_id)
    if capa_id == 'obstaculos':
        return _obstaculos()
    if capa_id == 'mis_obstaculos':
        return _mis_obstaculos(usuario)
    return _eventos()


def tipo_campo(serie, tipos=None):
    if tipos and serie.name in tipos:
        return tipos[serie.name]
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


def src_almacen(capa_id):
    """SRC en que se guarda la capa (y en que se exportan GPKG y Shapefile)."""
    if capa_id in EDITABLES_BASE or almacen_capas.es_usuario(capa_id):
        return almacen_capas.src_de(capa_id)
    return SRC


def describir(capa_id, gdf, rol=None):
    datos = info(capa_id)
    tipos = gdf.attrs.get('tipos') or {}
    campos = [{'nombre': c, 'tipo': tipo_campo(gdf[c], tipos)} for c in gdf.columns if c != 'geometry']
    salida = {'id': capa_id, 'nombre': datos['nombre'], 'color': datos['color'], 'geom': datos['geom'],
              'n': int(len(gdf)), 'campos': campos, 'src': src_almacen(capa_id), 'src_mapa': SRC,
              'src_archivo': datos['archivo_src'], 'editable': puede_editar(capa_id, rol),
              'tipo': 'usuario' if almacen_capas.es_usuario(capa_id) else ('base' if capa_id in EDITABLES_BASE else 'servidor'),
              'protegidos': list(PROTEGIDOS.get(capa_id, ()))}
    if capa_id in EDITABLES_BASE or almacen_capas.es_usuario(capa_id):
        m = almacen_capas.meta(capa_id)
        salida.update({'version': int(m.get('version') or 1), 'modificado_por': m.get('modificado_por'),
                       'modificado_en': m.get('modificado_en'), 'estilo_web': m.get('estilo_web'),
                       'estilo_qml': bool(m.get('qml'))})
        if almacen_capas.es_usuario(capa_id):
            salida.update({'origen': m.get('origen'), 'detalle': m.get('detalle'), 'autor': m.get('autor'),
                           'creado_en': m.get('creado_en'), 'solo_registrados': m.get('roles') == 'registrados'})
        if salida['editable']:
            salida['deshacer'] = almacen_capas.n_deshacer(capa_id)
    return salida


def metadatos(capa_id, extra=''):
    datos = info(capa_id)
    src = src_almacen(capa_id)
    resumen = datos['resumen'] + (f' {extra}' if extra else '') + \
        f' Sistema de referencia: {src}. Origen de los datos: {datos["archivo_src"]}.'
    return {'id': f'georuta:{capa_id}', 'titulo': datos['titulo'], 'resumen': resumen.strip(),
            'licencia': datos['licencia'], 'derechos': datos['derechos'], 'palabras': datos['palabras'],
            'fecha': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'), 'src': src}
