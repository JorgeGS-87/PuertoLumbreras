"""
almacen_capas.py
Almacén de las capas editables de /tabla (fase 6b): un GeoPackage por capa en
DB/capas/ más un índice (DB/capas/indice.json) con su nombre, SRC de
almacenamiento, autor, versión, estilo, etc.

  vias.gpkg              capa base: si falta, se crea desde static/data/Vías_PuertoLumbreras.zip
  puntos_interes.gpkg    capa base: si falta, se crea desde static/data/PuntosDinteres.zip
  u<n>.gpkg              capas importadas, resultados de procesos y capas nuevas
  _original/u<n>.gpkg    copia de cómo se creó cada capa de usuario («Volver al original»)

Instalación nueva (sin DB/capas): todo se crea a partir de los zip, así que la
aplicación funciona igual que antes. sincronizar_db.py solo escribe en
DB/originales/: no hay conflicto.

Antes de cada cambio se guarda una copia en backups/capas/<capa>/ (las 20 más
recientes): esa pila es la que usa «Deshacer». Las carpetas se pueden cambiar con
GEORUTA_DIR_CAPAS y GEORUTA_DIR_BACKUPS_CAPAS (los tests usan carpetas temporales
y nunca tocan las reales).

El fid de cada objeto es el FID del GeoPackage (estable: no cambia al editar).
"""
import json
import os
import re
import shutil
import threading
import uuid
from collections import OrderedDict
from datetime import datetime

import fiona
import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import MultiLineString, MultiPoint, MultiPolygon, mapping, shape

from utils_geo import EPSG4258

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DIR_DATOS = os.path.join(BASE_DIR, 'static', 'data')
SRC = 'EPSG:4258'
MAX_DESHACER = 20
NOMBRE_CAPA_USUARIO = 'datos'

# Capas base: id → (archivo en DB/capas, capa dentro del gpkg, zip de static/data)
BASE = {
    'vias': ('vias.gpkg', 'vias', 'Vías_PuertoLumbreras.zip'),
    'pois': ('puntos_interes.gpkg', 'puntos_interes', 'PuntosDinteres.zip'),
}
_RE_USUARIO = re.compile(r'^u[1-9]\d{0,5}$')

# Tipos de campo: los de la tabla ↔ los de fiona
A_FIONA = {'entero': 'int', 'decimal': 'float', 'texto': 'str'}
_GEOM_FIONA = {'punto': 'Point', 'linea': 'LineString', 'poligono': 'Polygon'}

_lock = threading.RLock()
_cache = {}


class ErrorAlmacen(ValueError):
    """Error que se puede enseñar al usuario (estado HTTP en .estado)."""
    def __init__(self, mensaje, estado=400):
        super().__init__(mensaje)
        self.estado = estado


# ── Carpetas ─────────────────────────────────────────────────────────────────

def dir_capas():
    return os.environ.get('GEORUTA_DIR_CAPAS') or os.path.join(BASE_DIR, 'DB', 'capas')


def dir_backups():
    return os.environ.get('GEORUTA_DIR_BACKUPS_CAPAS') or os.path.join(BASE_DIR, 'backups', 'capas')


def es_base(capa_id):
    return capa_id in BASE


def es_usuario(capa_id):
    return isinstance(capa_id, str) and bool(_RE_USUARIO.match(capa_id))


def ruta(capa_id):
    if es_base(capa_id):
        return os.path.join(dir_capas(), BASE[capa_id][0])
    if es_usuario(capa_id):
        return os.path.join(dir_capas(), f'{capa_id}.gpkg')
    raise ErrorAlmacen('La capa no existe', 404)


def capa_gpkg(capa_id):
    return BASE[capa_id][1] if es_base(capa_id) else NOMBRE_CAPA_USUARIO


def _ahora():
    return datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


# ── Índice ───────────────────────────────────────────────────────────────────

def _ruta_indice():
    return os.path.join(dir_capas(), 'indice.json')


def leer_indice():
    with _lock:
        try:
            with open(_ruta_indice(), encoding='utf-8') as fh:
                datos = json.load(fh)
        except (OSError, ValueError):
            datos = {}
        if not isinstance(datos.get('capas'), dict):
            datos['capas'] = {}
        datos.setdefault('siguiente', 1)
        return datos


def _guardar_indice(datos):
    os.makedirs(dir_capas(), exist_ok=True)
    tmp = _ruta_indice() + f'.{uuid.uuid4().hex[:8]}.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(datos, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, _ruta_indice())


def meta(capa_id):
    """Metadatos de la capa en el índice (dict vacío si no hay)."""
    return dict(leer_indice()['capas'].get(capa_id) or {})


def actualizar_meta(capa_id, **cambios):
    with _lock:
        datos = leer_indice()
        m = datos['capas'].setdefault(capa_id, {})
        m.update(cambios)
        _guardar_indice(datos)
        return dict(m)


def capas_usuario():
    """[(id, meta)] de las capas de usuario, por orden de creación."""
    capas = leer_indice()['capas']
    ids = [c for c in capas if es_usuario(c) and os.path.exists(ruta(c))]
    return [(c, dict(capas[c])) for c in sorted(ids, key=lambda c: int(c[1:]))]


# ── Lectura y escritura de GeoPackage ────────────────────────────────────────

def _tipo_tabla(tipo_fiona):
    base = str(tipo_fiona).split(':')[0]
    if base in ('int', 'int32', 'int64'):
        return 'entero'
    if base == 'float':
        return 'decimal'
    return 'texto'


def leer_gpkg(ruta_gpkg, capa):
    """GeoDataFrame con la columna fid (el FID del GeoPackage) y en
    gdf.attrs['tipos'] el tipo de cada campo (entero, decimal, texto)."""
    with fiona.open(ruta_gpkg, layer=capa) as src:
        crs = src.crs_wkt or None
        esquema = OrderedDict(src.schema['properties'])
        fids, filas, geoms = [], [], []
        for f in src:
            fids.append(int(f.id))
            filas.append(dict(f['properties']))
            geoms.append(shape(f['geometry']) if f['geometry'] else None)
    tipos = {c: _tipo_tabla(t) for c, t in esquema.items()}
    columnas = OrderedDict([('fid', pd.Series(fids, dtype='int64'))])
    for c in esquema:
        valores = [fila.get(c) for fila in filas]
        if tipos[c] == 'entero' and all(v is not None for v in valores):
            columnas[c] = pd.Series(valores, dtype='int64')
        elif tipos[c] == 'decimal' and all(v is not None for v in valores):
            columnas[c] = pd.Series(valores, dtype='float64')
        else:
            columnas[c] = pd.Series(valores, dtype=object)
    gdf = gpd.GeoDataFrame(pd.DataFrame(columnas), geometry=gpd.GeoSeries(geoms, crs=crs), crs=crs)
    gdf.attrs['tipos'] = tipos
    return gdf


def valor_limpio(v, tipo=None):
    """Valor apto para escribir (None para NULL; tipos de Python)."""
    if v is None:
        return None
    if isinstance(v, (np.generic,)):
        v = v.item()
    if isinstance(v, float) and (np.isnan(v) or np.isinf(v)):
        return None
    if isinstance(v, (pd.Timestamp, datetime)):
        v = v.isoformat()
    if v is pd.NA or v is pd.NaT:
        return None
    if tipo == 'entero':
        if isinstance(v, bool):
            return int(v)
        if isinstance(v, float):
            return int(v) if v.is_integer() else None
        return v if isinstance(v, int) else None
    if tipo == 'decimal':
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    if tipo == 'texto':
        return v if isinstance(v, str) else str(v)
    return v


def tipos_de(gdf):
    """Tipo de cada campo (attrs['tipos'] si lo trae; si no, por el contenido)."""
    guardados = gdf.attrs.get('tipos') or {}
    out = OrderedDict()
    for c in gdf.columns:
        if c in ('fid', 'geometry'):
            continue
        if c in guardados:
            out[c] = guardados[c]
            continue
        s = gdf[c]
        if pd.api.types.is_bool_dtype(s.dtype) or pd.api.types.is_integer_dtype(s.dtype):
            out[c] = 'entero'
        elif pd.api.types.is_float_dtype(s.dtype):
            out[c] = 'decimal'
        else:
            no_nulos = [v for v in s if valor_limpio(v) is not None]
            if no_nulos and all(isinstance(v, (int, np.integer)) and not isinstance(v, bool) for v in no_nulos):
                out[c] = 'entero'
            elif no_nulos and all(isinstance(v, (int, float, np.number)) and not isinstance(v, bool) for v in no_nulos):
                out[c] = 'decimal'
            else:
                out[c] = 'texto'
    return out


def familia(gdf, por_defecto='punto'):
    tipos = set(gdf.geometry.geom_type.dropna()) if len(gdf) else set()
    if tipos and tipos <= {'LineString', 'MultiLineString'}:
        return 'linea'
    if tipos and tipos <= {'Polygon', 'MultiPolygon'}:
        return 'poligono'
    if tipos and tipos <= {'Point', 'MultiPoint'}:
        return 'punto'
    return por_defecto


def _geometrias_uniformes(geoms):
    """Si hay simples y múltiples del mismo tipo, todas múltiples. Devuelve (lista, tipo fiona)."""
    tipos = {g.geom_type for g in geoms if g is not None}
    promover = {'LineString': MultiLineString, 'Point': MultiPoint, 'Polygon': MultiPolygon}
    for simple, multi in promover.items():
        if simple in tipos and ('Multi' + simple) in tipos:
            geoms = [multi([g]) if g is not None and g.geom_type == simple else g for g in geoms]
            tipos = {g.geom_type for g in geoms if g is not None}
    return geoms, (tipos.pop() if len(tipos) == 1 else None)


def escribir_gpkg(ruta_gpkg, capa, gdf, src, geom, tipos=None):
    """Escribe la capa (sustituyendo el archivo de forma atómica). gdf en `src`,
    con columna fid (se respeta como FID)."""
    tipos = OrderedDict(tipos or tipos_de(gdf))
    os.makedirs(os.path.dirname(ruta_gpkg), exist_ok=True)
    geoms, tipo_geom = _geometrias_uniformes(list(gdf.geometry))
    esquema = {'geometry': tipo_geom or _GEOM_FIONA[geom],
               'properties': OrderedDict([('fid', 'int')] + [(c, A_FIONA[t]) for c, t in tipos.items()])}
    tmp = os.path.join(os.path.dirname(ruta_gpkg), f'.{uuid.uuid4().hex[:10]}.tmp.gpkg')
    fids = [int(f) for f in gdf['fid']]
    columnas = {c: list(gdf[c]) for c in tipos}
    try:
        with fiona.open(tmp, 'w', driver='GPKG', layer=capa, crs_wkt=gpd.GeoSeries([], crs=src).crs.to_wkt(),
                        schema=esquema, encoding='utf-8') as dst:
            registros = []
            for i, (fid, g) in enumerate(zip(fids, geoms)):
                props = OrderedDict([('fid', fid)] + [(c, valor_limpio(columnas[c][i], t)) for c, t in tipos.items()])
                registros.append({'geometry': mapping(g) if g is not None else None, 'properties': props})
            dst.writerecords(registros)
        os.replace(tmp, ruta_gpkg)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    with _lock:
        _cache.pop(ruta_gpkg, None)


# ── Capas base desde los zip ─────────────────────────────────────────────────

def _ordenar(gdf):
    # Los zip traen Z = 0 en todos los vértices: se trabaja en 2D
    gdf = gdf.set_geometry(shapely.force_2d(gdf.geometry.to_numpy()), crs=gdf.crs)
    cols = ['fid'] + [c for c in gdf.columns if c not in ('fid', 'geometry')] + ['geometry']
    return gdf[cols]


def leer_zip_vias(ruta_zip):
    gdf = EPSG4258('zip://' + ruta_zip)
    gdf = gdf.rename(columns={'fid_': 'fid'}).reset_index(drop=True)
    # Alguna vía añadida a mano no trae fid_: se le da el siguiente libre
    faltan = gdf['fid'].isna()
    if faltan.any():
        siguiente = int(gdf['fid'].max()) + 1 if (~faltan).any() else 1
        gdf.loc[faltan, 'fid'] = range(siguiente, siguiente + int(faltan.sum()))
    gdf['fid'] = gdf['fid'].astype('int64')
    if not gdf['fid'].is_unique:
        raise ValueError('fid_ repetido en la capa de vías')
    return _ordenar(gdf.reset_index(drop=True))


def leer_zip_pois(ruta_zip):
    gdf = EPSG4258('zip://' + ruta_zip).reset_index(drop=True)
    gdf.insert(0, 'fid', range(1, len(gdf) + 1))
    gdf['fid'] = gdf['fid'].astype('int64')
    return _ordenar(gdf)


def leer_zip_base(capa_id):
    ruta_zip = os.path.join(DIR_DATOS, BASE[capa_id][2])
    return leer_zip_vias(ruta_zip) if capa_id == 'vias' else leer_zip_pois(ruta_zip)


def asegurar(capa_id):
    """Crea el gpkg de una capa base desde su zip si falta. Devuelve la ruta."""
    r = ruta(capa_id)
    if os.path.exists(r) or not es_base(capa_id):
        return r
    with _lock:
        if not os.path.exists(r):
            gdf = leer_zip_base(capa_id)
            escribir_gpkg(r, capa_gpkg(capa_id), gdf, SRC, 'linea' if capa_id == 'vias' else 'punto')
            m = meta(capa_id)
            actualizar_meta(capa_id, tipo='base', src=SRC, version=int(m.get('version') or 0) + 1,
                            creado_en=m.get('creado_en') or _ahora(), origen_zip=BASE[capa_id][2])
    return r


def leer(capa_id):
    """GeoDataFrame de la capa (en su SRC de almacenamiento) con fid; en caché
    mientras el archivo no cambie. No modificar el resultado: es compartido."""
    r = asegurar(capa_id)
    if not os.path.exists(r):
        raise ErrorAlmacen('La capa no existe', 404)
    est = os.stat(r)
    marca = (est.st_mtime_ns, est.st_size)
    with _lock:
        if r in _cache and _cache[r][0] == marca:
            return _cache[r][1]
    gdf = leer_gpkg(r, capa_gpkg(capa_id))
    with _lock:
        _cache[r] = (marca, gdf)
    return gdf


def src_de(capa_id):
    return meta(capa_id).get('src') or SRC


def version(capa_id):
    if es_base(capa_id):
        asegurar(capa_id)
    return int(meta(capa_id).get('version') or 1)


# ── Copias, deshacer y original ──────────────────────────────────────────────

def _dir_copias(capa_id):
    return os.path.join(dir_backups(), capa_id)


def copias(capa_id):
    d = _dir_copias(capa_id)
    if not os.path.isdir(d):
        return []
    return sorted(os.path.join(d, f) for f in os.listdir(d) if f.endswith('.gpkg'))


def n_deshacer(capa_id):
    return len(copias(capa_id))


def copia_previa(capa_id):
    """Copia el gpkg actual a backups/capas/<capa>/ (se guardan las 20 últimas)."""
    r = ruta(capa_id)
    if not os.path.exists(r):
        return None
    d = _dir_copias(capa_id)
    os.makedirs(d, exist_ok=True)
    destino = os.path.join(d, f'{capa_id}_{datetime.now().strftime("%Y%m%d_%H%M%S_%f")}.gpkg')
    shutil.copy2(r, destino)
    for vieja in copias(capa_id)[:-MAX_DESHACER]:
        os.remove(vieja)
    return destino


def _restaurar_archivo(origen, capa_id):
    r = ruta(capa_id)
    tmp = os.path.join(os.path.dirname(r), f'.{uuid.uuid4().hex[:10]}.tmp.gpkg')
    shutil.copy2(origen, tmp)
    os.replace(tmp, r)
    os.utime(r)                      # marca nueva: invalida la caché aunque el contenido sea viejo
    with _lock:
        _cache.pop(r, None)


def deshacer(capa_id, usuario):
    with _lock:
        pila = copias(capa_id)
        if not pila:
            raise ErrorAlmacen('No hay cambios guardados que deshacer', 409)
        _restaurar_archivo(pila[-1], capa_id)
        os.remove(pila[-1])
        return marcar_cambio(capa_id, usuario)


def ruta_original(capa_id):
    return os.path.join(dir_capas(), '_original', f'{capa_id}.gpkg')


def guardar_original(capa_id):
    os.makedirs(os.path.dirname(ruta_original(capa_id)), exist_ok=True)
    shutil.copy2(ruta(capa_id), ruta_original(capa_id))


def volver_al_original(capa_id, usuario):
    """Capas base: se rehacen desde su zip. Capas de usuario: como se crearon.
    Antes se guarda una copia, así que también se puede deshacer."""
    with _lock:
        copia_previa(capa_id)
        if es_base(capa_id):
            gdf = leer_zip_base(capa_id)
            escribir_gpkg(ruta(capa_id), capa_gpkg(capa_id), gdf, SRC, 'linea' if capa_id == 'vias' else 'punto')
            actualizar_meta(capa_id, src=SRC)
        else:
            if not os.path.exists(ruta_original(capa_id)):
                raise ErrorAlmacen('No se encuentra la copia original de esta capa', 409)
            _restaurar_archivo(ruta_original(capa_id), capa_id)
        return marcar_cambio(capa_id, usuario)


def marcar_cambio(capa_id, usuario):
    m = meta(capa_id)
    return actualizar_meta(capa_id, version=int(m.get('version') or 1) + 1,
                           modificado_por=usuario, modificado_en=_ahora())


def guardar(capa_id, gdf, usuario, tipos=None):
    """Guarda la capa entera (copia previa, escritura atómica, versión + 1)."""
    with _lock:
        m = meta(capa_id)
        src = m.get('src') or SRC
        geom = m.get('geom') or ('linea' if capa_id == 'vias' else 'punto')
        copia_previa(capa_id)
        escribir_gpkg(ruta(capa_id), capa_gpkg(capa_id), gdf, src, geom, tipos)
        return marcar_cambio(capa_id, usuario)


# ── Capas de usuario ─────────────────────────────────────────────────────────

PALETA = ['#7c3aed', '#0891b2', '#db2777', '#65a30d', '#b45309', '#4f46e5', '#0d9488', '#be123c']
MAX_CAPAS_USUARIO = 100


def crear_capa_usuario(gdf, *, nombre, geom, src, origen, detalle, autor, solo_registrados=False, tipos=None):
    """Guarda una capa nueva (gdf en `src`, con fid) y devuelve su id (u<n>)."""
    with _lock:
        datos = leer_indice()
        if len(capas_usuario()) >= MAX_CAPAS_USUARIO:
            raise ErrorAlmacen(f'Hay demasiadas capas ({MAX_CAPAS_USUARIO}): elimina alguna antes', 409)
        n = int(datos.get('siguiente') or 1)
        while os.path.exists(os.path.join(dir_capas(), f'u{n}.gpkg')):
            n += 1
        capa_id = f'u{n}'
        escribir_gpkg(ruta(capa_id), NOMBRE_CAPA_USUARIO, gdf, src, geom, tipos)
        guardar_original(capa_id)
        datos = leer_indice()
        datos['siguiente'] = n + 1
        datos['capas'][capa_id] = {
            'tipo': 'usuario', 'nombre': nombre, 'geom': geom, 'src': src, 'origen': origen,
            'detalle': detalle, 'autor': autor, 'creado_en': _ahora(), 'version': 1,
            'roles': 'registrados' if solo_registrados else 'todos',
            'color': PALETA[(n - 1) % len(PALETA)],
        }
        _guardar_indice(datos)
        return capa_id


def renombrar(capa_id, nombre, usuario):
    if not es_usuario(capa_id):
        raise ErrorAlmacen('Las capas base no se pueden renombrar', 400)
    actualizar_meta(capa_id, nombre=nombre)
    return marcar_cambio(capa_id, usuario)


def eliminar_capa_usuario(capa_id):
    """Quita la capa del índice y deja su archivo en backups/capas/eliminadas/."""
    if not es_usuario(capa_id):
        raise ErrorAlmacen('Las capas base no se pueden eliminar', 400)
    with _lock:
        r = ruta(capa_id)
        if not os.path.exists(r):
            raise ErrorAlmacen('La capa no existe', 404)
        d = os.path.join(dir_backups(), 'eliminadas')
        os.makedirs(d, exist_ok=True)
        shutil.move(r, os.path.join(d, f'{capa_id}_{datetime.now().strftime("%Y%m%d_%H%M%S")}.gpkg'))
        if os.path.exists(ruta_original(capa_id)):
            os.remove(ruta_original(capa_id))
        datos = leer_indice()
        datos['capas'].pop(capa_id, None)
        _guardar_indice(datos)
        _cache.pop(r, None)


# ── Para el grafo y los POIs del servidor (v1 / v3) ─────────────────────────

def hay_gpkg(capa_id):
    return os.path.exists(ruta(capa_id))


def vias_para_grafo():
    """Vías del gpkg en EPSG:4326 con las columnas del zip original (fid_), o None
    si todavía no existe el gpkg (entonces se usa el zip, como siempre)."""
    if not hay_gpkg('vias'):
        return None
    gdf = leer('vias').copy()
    gdf = gdf.rename(columns={'fid': 'fid_'})
    return gdf.to_crs('EPSG:4326')


def pois_por_tipo():
    """{tipo: GeoDataFrame EPSG:4326} como leer_puntos_zip, o None si no hay gpkg."""
    if not hay_gpkg('pois'):
        return None
    gdf = leer('pois').copy().drop(columns=['fid']).to_crs('EPSG:4326')
    gdf = gdf[gdf.geometry.notna() & (gdf.geometry.geom_type == 'Point')]
    if 'tipo' not in gdf.columns:
        return {'PuntosDinteres': gdf.reset_index(drop=True)}
    out = {}
    for tipo, sub in gdf.groupby(gdf['tipo'].map(lambda t: '' if t is None else str(t).strip())):
        out[tipo or 'PuntosDinteres'] = sub.reset_index(drop=True)
    return out
