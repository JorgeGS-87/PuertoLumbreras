"""
importar_capas.py
Lectura y validación de los archivos que el admin añade en /tabla (fase 6b):

  .gpkg                  GeoPackage (se elige la capa si trae varias)
  .zip                   Shapefile comprimido (.shp, .shx, .dbf y .prj; si trae varios, se elige)
  .geojson / .json       GeoJSON (sin «crs» es EPSG:4326, como dice el RFC 7946)
  .kml / .kmz            KML (siempre EPSG:4326); se elige la carpeta si trae varias
  .csv / .txt            puntos a partir de dos columnas X / Y y el SRC que se indique
  .qml                   estilo de QGIS para una capa que ya existe

Todo se valida antes de guardar: tamaño, número de objetos y de campos, un único
tipo de geometría (si hay varios, se elige cuál), geometrías vacías (se quitan) o
no válidas (se reparan), Z (se quita), SRC (si el archivo no lo trae, hay que
indicarlo) y que, ya en EPSG:4258, los datos caigan en España.
"""
import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter

import fiona
import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import CRS

from utils_zip import ZipInseguroError, _extraer_zip_seguro

SRC = 'EPSG:4258'
MAX_BYTES = 50 * 1024 * 1024
MAX_OBJETOS = 50000
MAX_CAMPOS = 100
MAX_QML = 2 * 1024 * 1024
# SRC que se pueden indicar a mano (los habituales en España)
SRC_PERMITIDOS = {
    'EPSG:4258': 'ETRS89 geográficas (lon, lat)',
    'EPSG:4326': 'WGS84 geográficas (lon, lat)',
    'EPSG:25830': 'ETRS89 / UTM 30N (metros)',
    'EPSG:25829': 'ETRS89 / UTM 29N (metros)',
    'EPSG:25831': 'ETRS89 / UTM 31N (metros)',
    'EPSG:23030': 'ED50 / UTM 30N (metros)',
    'EPSG:3857': 'Web Mercator (metros)',
}
ESPANA = (-19.5, 27.0, 5.0, 44.5)          # oeste, sur, este, norte (con Canarias)
EXTENSIONES = ('.gpkg', '.zip', '.geojson', '.json', '.kml', '.kmz', '.csv', '.txt', '.qml')
FAMILIAS = {'Point': 'punto', 'MultiPoint': 'punto', 'LineString': 'linea', 'MultiLineString': 'linea',
            'LinearRing': 'linea', 'Polygon': 'poligono', 'MultiPolygon': 'poligono'}
NOMBRES_FAMILIA = {'punto': 'puntos', 'linea': 'líneas', 'poligono': 'polígonos'}
# Campos que LIBKML añade a cada objeto: se quitan si no traen nada
_CAMPOS_KML = ('timestamp', 'begin', 'end', 'altitudeMode', 'tessellate', 'extrude', 'visibility',
               'drawOrder', 'icon', 'snippet')
_X = ('x', 'lon', 'lng', 'long', 'longitud', 'longitude', 'coord_x', 'coordx', 'utm_x', 'este', 'easting', 'xcoord')
_Y = ('y', 'lat', 'latitud', 'latitude', 'coord_y', 'coordy', 'utm_y', 'norte', 'northing', 'ycoord')

# GDAL abre los KML con LIBKML; fiona no lo declara
fiona.supported_drivers.setdefault('LIBKML', 'r')
fiona.supported_drivers.setdefault('KML', 'rw')


class ErrorImportar(ValueError):
    pass


# ── Archivo subido ───────────────────────────────────────────────────────────

def extension(nombre):
    ext = os.path.splitext(str(nombre or ''))[1].lower()
    if ext not in EXTENSIONES:
        raise ErrorImportar('Formato no admitido. Usa GeoPackage, Shapefile (.zip), GeoJSON, KML/KMZ, CSV o QML')
    return ext


def nombre_base(nombre):
    """Nombre del archivo sin extensión, para proponerlo como nombre de la capa."""
    base = os.path.splitext(os.path.basename(str(nombre or '').replace('\\', '/')))[0].strip()
    return re.sub(r'\s+', ' ', base)[:80] or 'Capa importada'


def preparar(ruta, ext, carpeta):
    """Desempaqueta si hace falta. Devuelve {'tipo', 'ruta', 'capas': [nombres]}."""
    if os.path.getsize(ruta) > MAX_BYTES:
        raise ErrorImportar(f'El archivo pasa de {MAX_BYTES // (1024 * 1024)} MB')
    if ext == '.qml':
        return {'tipo': 'qml', 'ruta': ruta, 'capas': []}
    if ext in ('.csv', '.txt'):
        return {'tipo': 'csv', 'ruta': ruta, 'capas': ['csv']}
    if ext in ('.zip', '.kmz'):
        destino = os.path.join(carpeta, 'extraido')
        try:
            _extraer_zip_seguro(ruta, destino)
        except (ZipInseguroError, zipfile.BadZipFile) as e:
            raise ErrorImportar(f'El zip no es válido: {e}')
        buscadas = ('.kml',) if ext == '.kmz' else ('.shp',)
        hallados = sorted(os.path.join(r, f) for r, _, fs in os.walk(destino) for f in fs if f.lower().endswith(buscadas))
        if not hallados:
            raise ErrorImportar('El KMZ no trae ningún .kml' if ext == '.kmz' else
                                'El zip no trae ningún .shp (debe ir con .shx, .dbf y .prj)')
        if ext == '.kmz':
            return _capas_ogr(hallados[0], 'kml')
        return {'tipo': 'shp', 'ruta': destino, 'archivos': {os.path.splitext(os.path.basename(h))[0]: h for h in hallados},
                'capas': [os.path.splitext(os.path.basename(h))[0] for h in hallados]}
    return _capas_ogr(ruta, {'.gpkg': 'gpkg', '.kml': 'kml'}.get(ext, 'geojson'))


def _capas_ogr(ruta, tipo):
    try:
        capas = fiona.listlayers(ruta)
    except Exception:
        raise ErrorImportar('No se puede leer el archivo: ¿está dañado o es de otro formato?')
    if not capas:
        raise ErrorImportar('El archivo no trae ninguna capa')
    return {'tipo': tipo, 'ruta': ruta, 'capas': capas}


def _abrir(prep, capa):
    if prep['tipo'] == 'shp':
        return fiona.open(prep['archivos'][capa])
    return fiona.open(prep['ruta'], layer=capa)


# ── Análisis (lo que se enseña antes de importar) ────────────────────────────

def _src_texto(crs_wkt):
    if not crs_wkt:
        return None
    try:
        crs = CRS(crs_wkt)
    except Exception:
        return None
    epsg = crs.to_epsg(min_confidence=70)
    return f'EPSG:{epsg}' if epsg else crs.name


def analizar(prep):
    if prep['tipo'] == 'qml':
        return {'formato': 'qml'}
    if prep['tipo'] == 'csv':
        df, sep = leer_csv(prep['ruta'])
        cols = [str(c) for c in df.columns]
        x = next((c for c in cols if c.strip().lower() in _X), None)
        y = next((c for c in cols if c.strip().lower() in _Y), None)
        sugerido = None
        if x and y:
            xs, ys = _numeros(df[x]), _numeros(df[y])
            if xs.notna().any() and ys.notna().any():
                geograficas = xs.abs().max() <= 180 and ys.abs().max() <= 90
                sugerido = 'EPSG:4326' if geograficas else 'EPSG:25830'
        return {'formato': 'csv', 'capas': [{'nombre': 'csv', 'n': int(len(df)), 'campos': cols,
                                             'familias': {'punto': int(len(df))}, 'src': None}],
                'columnas': cols, 'x': x, 'y': y, 'src_sugerido': sugerido, 'separador': sep}
    capas = []
    for nombre in prep['capas']:
        with _abrir(prep, nombre) as src:
            n = len(src)
            if n > MAX_OBJETOS:
                raise ErrorImportar(f'La capa «{nombre}» tiene {n} objetos (como máximo {MAX_OBJETOS})')
            familias = Counter()
            for f in src:
                g = f['geometry']
                if g is not None:
                    tipo = g['type'] if isinstance(g, dict) else g.type
                    familias[FAMILIAS.get(tipo, 'otra')] += 1
            capas.append({'nombre': nombre, 'n': n, 'campos': list(src.schema['properties']),
                          'familias': dict(familias),
                          'src': 'EPSG:4326' if prep['tipo'] == 'kml' else _src_texto(src.crs_wkt)})
    return {'formato': prep['tipo'], 'capas': capas}


# ── CSV ──────────────────────────────────────────────────────────────────────

def leer_csv(ruta):
    for cod in ('utf-8-sig', 'cp1252'):
        try:
            with open(ruta, encoding=cod) as fh:
                muestra = fh.read(20000)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ErrorImportar('No se reconoce la codificación del CSV (usa UTF-8)')
    primera = muestra.splitlines()[0] if muestra.strip() else ''
    sep = max([';', ',', '\t', '|'], key=primera.count) if primera else ','
    try:
        df = pd.read_csv(ruta, sep=sep, encoding=cod, dtype=str, keep_default_na=False, nrows=MAX_OBJETOS + 1)
    except Exception:
        raise ErrorImportar('No se puede leer el CSV')
    if len(df) > MAX_OBJETOS:
        raise ErrorImportar(f'El CSV tiene más de {MAX_OBJETOS} filas')
    if df.shape[1] < 2:
        raise ErrorImportar('El CSV necesita al menos dos columnas (X e Y)')
    return df, sep


def _numeros(serie):
    """Texto → número admitiendo coma decimal (37,56)."""
    s = serie.astype(str).str.strip().str.replace(' ', '', regex=False)
    con_coma = s.str.contains(',', regex=False) & ~s.str.contains('.', regex=False)
    s = s.where(~con_coma, s.str.replace(',', '.', regex=False))
    return pd.to_numeric(s, errors='coerce')


def _desde_csv(prep, x, y, src):
    df, _ = leer_csv(prep['ruta'])
    if x not in df.columns or y not in df.columns or x == y:
        raise ErrorImportar('Elige las columnas X e Y del CSV')
    xs, ys = _numeros(df[x]), _numeros(df[y])
    ok = xs.notna() & ys.notna()
    avisos = [f'{int((~ok).sum())} fila(s) sin coordenadas válidas no se han importado'] if (~ok).any() else []
    df = df[ok].copy()
    gdf = gpd.GeoDataFrame(df.drop(columns=[x, y]), geometry=gpd.points_from_xy(xs[ok], ys[ok]), crs=src)
    # Texto vacío → NULL y números como números
    for c in gdf.columns:
        if c == 'geometry':
            continue
        col = gdf[c].replace('', None)
        num = _numeros(col.fillna(''))
        if col.notna().any() and num[col.notna()].notna().all():
            enteros = (num.dropna() % 1 == 0).all()
            gdf[c] = [None if pd.isna(v) else (int(v) if enteros else float(v)) for v in num]
        else:
            gdf[c] = col
    return gdf, avisos


# ── Lectura y limpieza ───────────────────────────────────────────────────────

def _nombres_campo(columnas):
    """Nombres de campo válidos y sin repetir. Devuelve {original: nuevo} y avisos."""
    usados, out, avisos = set(), {}, []
    for c in columnas:
        nuevo = re.sub(r'[^\w]+', '_', str(c).strip(), flags=re.UNICODE).strip('_') or 'campo'
        if nuevo[0].isdigit():
            nuevo = 'c_' + nuevo
        if nuevo.lower() in ('fid', 'geometry', 'geom', 'ogc_fid'):
            nuevo = nuevo + '_orig'
        nuevo = nuevo[:63]
        base, i = nuevo, 1
        while nuevo.lower() in usados:
            nuevo = f'{base[:60]}_{i}'
            i += 1
        usados.add(nuevo.lower())
        out[c] = nuevo
        if nuevo != c:
            avisos.append(f'{c} → {nuevo}')
    return out, avisos


def _valor_simple(v):
    if v is None:
        return None
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (bool, np.bool_)):
        return int(v)
    if isinstance(v, (pd.Timestamp,)) or hasattr(v, 'isoformat'):
        return None if pd.isna(v) else v.isoformat()
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, float) and (np.isnan(v) or np.isinf(v)):
        return None
    return v


def _partes_de_familia(g, fam):
    """De una geometría (quizá GeometryCollection tras repararla), solo las partes de la familia."""
    if g is None or g.is_empty:
        return None
    if FAMILIAS.get(g.geom_type) == fam:
        return g
    if g.geom_type == 'GeometryCollection':
        partes = [p for p in shapely.get_parts(g) if FAMILIAS.get(p.geom_type) == fam]
        if not partes:
            return None
        return partes[0] if len(partes) == 1 else shapely.union_all(partes)
    return None


def limpiar(gdf, familia=None):
    """GeoDataFrame en EPSG:4258 listo para guardar (fid 1…n). Devuelve (gdf, familia, avisos)."""
    avisos = []
    if gdf.crs is None:
        raise ErrorImportar('El archivo no indica su sistema de referencia: elige uno')
    vacias = gdf.geometry.isna() | gdf.geometry.is_empty
    if vacias.all():
        raise ErrorImportar('El archivo no trae geometrías')
    if vacias.any():
        avisos.append(f'{int(vacias.sum())} objeto(s) sin geometría no se han importado')
        gdf = gdf[~vacias]
    gdf = gdf.set_geometry(shapely.force_2d(gdf.geometry.to_numpy()), crs=gdf.crs)
    familias = Counter(FAMILIAS.get(t, 'otra') for t in gdf.geometry.geom_type)
    familias.pop('otra', None)
    if not familias:
        raise ErrorImportar('El archivo no trae puntos, líneas ni polígonos')
    if familia is None:
        if len(familias) > 1:
            detalle = ', '.join(f'{n} {NOMBRES_FAMILIA[f]}' for f, n in familias.items())
            raise ErrorImportar(f'La capa mezcla geometrías ({detalle}): elige cuáles importar')
        familia = next(iter(familias))
    if familia not in familias:
        raise ErrorImportar(f'La capa no tiene {NOMBRES_FAMILIA.get(familia, familia)}')
    otras = sum(n for f, n in familias.items() if f != familia)
    if otras:
        avisos.append(f'{otras} objeto(s) de otro tipo de geometría no se han importado')
    gdf = gdf[gdf.geometry.geom_type.map(FAMILIAS) == familia]
    no_validas = ~gdf.geometry.is_valid
    if no_validas.any():
        reparadas = gpd.GeoSeries(shapely.make_valid(gdf.geometry.to_numpy()), index=gdf.index, crs=gdf.crs)
        gdf = gdf.set_geometry(reparadas.map(lambda g: _partes_de_familia(g, familia)))
        quedan = gdf.geometry.notna()
        avisos.append(f'{int(no_validas.sum())} geometría(s) no válida(s) reparada(s)')
        if (~quedan).any():
            avisos.append(f'{int((~quedan).sum())} objeto(s) sin geometría útil tras repararla se han quitado')
            gdf = gdf[quedan]
    if len(gdf) > MAX_OBJETOS:
        raise ErrorImportar(f'Demasiados objetos ({len(gdf)}; como máximo {MAX_OBJETOS})')
    try:
        gdf = gdf.to_crs(SRC)
    except Exception:
        raise ErrorImportar('No se puede transformar al sistema de referencia del proyecto (EPSG:4258)')
    x0, y0, x1, y1 = gdf.total_bounds
    if not (np.isfinite([x0, y0, x1, y1]).all() and ESPANA[0] <= x0 and x1 <= ESPANA[2] and ESPANA[1] <= y0 and y1 <= ESPANA[3]):
        raise ErrorImportar('Las coordenadas no caen en España: revisa el sistema de referencia (SRC)')
    # Campos
    columnas = [c for c in gdf.columns if c != 'geometry']
    for c in _CAMPOS_KML:
        if c in columnas and gdf[c].map(lambda v: _valor_simple(v) in (None, '', 0, -1)).all():
            columnas.remove(c)
    if len(columnas) > MAX_CAMPOS:
        raise ErrorImportar(f'Demasiados campos ({len(columnas)}; como máximo {MAX_CAMPOS})')
    renombre, cambios = _nombres_campo(columnas)
    if cambios:
        avisos.append('Campos renombrados: ' + ', '.join(cambios))
    datos = {'fid': np.arange(1, len(gdf) + 1, dtype='int64')}
    for c in columnas:
        datos[renombre[c]] = pd.Series([_valor_simple(v) for v in gdf[c]], dtype=object)
    salida = gpd.GeoDataFrame(datos, geometry=gdf.geometry.reset_index(drop=True).values, crs=SRC)
    return salida, familia, avisos


def leer(prep, capa=None, familia=None, src=None, x=None, y=None):
    """Lee la capa elegida y la deja lista (ver limpiar). src solo se usa si el
    archivo no trae SRC (o para el CSV)."""
    if src is not None and src not in SRC_PERMITIDOS:
        raise ErrorImportar('Sistema de referencia no admitido')
    if prep['tipo'] == 'csv':
        if not src:
            raise ErrorImportar('Indica el sistema de referencia de las coordenadas del CSV')
        gdf, avisos = _desde_csv(prep, x, y, src)
        salida, fam, mas = limpiar(gdf, 'punto')
        return salida, fam, avisos + mas
    if capa is None:
        if len(prep['capas']) > 1:
            raise ErrorImportar('El archivo trae varias capas: elige una')
        capa = prep['capas'][0]
    if capa not in prep['capas']:
        raise ErrorImportar('Esa capa no está en el archivo')
    try:
        ruta = prep['archivos'][capa] if prep['tipo'] == 'shp' else prep['ruta']
        gdf = gpd.read_file(ruta) if prep['tipo'] == 'shp' else gpd.read_file(ruta, layer=capa)
    except Exception:
        raise ErrorImportar('No se puede leer la capa: ¿está dañada?')
    if len(gdf) > MAX_OBJETOS:
        raise ErrorImportar(f'Demasiados objetos ({len(gdf)}; como máximo {MAX_OBJETOS})')
    # Los enteros con algún NULL llegan como decimales: el esquema del archivo dice que son enteros
    try:
        with _abrir(prep, capa) as coleccion:
            enteros = [c for c, tp in coleccion.schema['properties'].items() if str(tp).split(':')[0] in ('int', 'int32', 'int64')]
    except Exception:
        enteros = []
    for c in enteros:
        if c in gdf.columns and pd.api.types.is_float_dtype(gdf[c].dtype):
            gdf[c] = pd.Series([None if pd.isna(v) else int(v) for v in gdf[c]], index=gdf.index, dtype=object)
    if prep['tipo'] == 'kml':
        gdf = gdf.set_crs('EPSG:4326', allow_override=True)
    elif gdf.crs is None:
        if not src:
            raise ErrorImportar('El archivo no indica su sistema de referencia: elige uno')
        gdf = gdf.set_crs(src)
    return limpiar(gdf, familia)


# ── QML ──────────────────────────────────────────────────────────────────────

def _color(texto):
    """'r,g,b,a' (o 'r,g,b,a,rgb:…' de QGIS 3.28+) → '#rrggbb'."""
    partes = str(texto or '').split(',')
    try:
        r, g, b = (max(0, min(255, int(float(p)))) for p in partes[:3])
    except (TypeError, ValueError):
        return None
    return f'#{r:02x}{g:02x}{b:02x}'


def _color_simbolo(simbolo):
    """Color principal de un <symbol>: el de su primera capa (relleno, línea o marcador)."""
    if simbolo is None:
        return None
    capa = simbolo.find('layer')
    if capa is None:
        return None
    props = {o.get('name'): o.get('value') for o in capa.iter('Option') if o.get('name')}
    props.update({p.get('k'): p.get('v') for p in capa.iter('prop') if p.get('k')})
    for clave in ('color', 'line_color', 'outline_color'):
        if props.get(clave):
            c = _color(props[clave])
            if c:
                return c
    return None


def leer_qml(ruta, campos=()):
    """(texto, estilo_web, avisos) de un QML. estilo_web es lo que entiende el
    mapa de /tabla: un color, colores por categoría o por rangos."""
    if os.path.getsize(ruta) > MAX_QML:
        raise ErrorImportar('El QML es demasiado grande')
    try:
        texto = open(ruta, encoding='utf-8').read()
    except UnicodeDecodeError:
        raise ErrorImportar('El QML debe estar en UTF-8')
    if '<!ENTITY' in texto:
        raise ErrorImportar('El QML no es válido')
    try:
        raiz = ET.fromstring(texto)
    except ET.ParseError:
        raise ErrorImportar('El QML no es un XML válido')
    rend = raiz.find('.//renderer-v2') if raiz.tag == 'qgis' else None
    if rend is None:
        raise ErrorImportar('El QML no trae simbología (renderer-v2)')
    simbolos = {s.get('name'): s for s in rend.iter('symbol')}
    tipo, avisos = rend.get('type'), []
    if tipo == 'singleSymbol':
        estilo = {'tipo': 'unico', 'color': _color_simbolo(next(iter(simbolos.values()), None))}
    elif tipo == 'categorizedSymbol':
        colores, otro = {}, None
        for cat in rend.iter('category'):
            c = _color_simbolo(simbolos.get(cat.get('symbol')))
            if cat.get('value') in ('', None):
                otro = c
            else:
                colores[cat.get('value')] = c
        estilo = {'tipo': 'categorias', 'campo': rend.get('attr'), 'colores': colores, 'otro': otro}
    elif tipo == 'graduatedSymbol':
        rangos = []
        for r in rend.iter('range'):
            try:
                rangos.append([float(r.get('lower')), float(r.get('upper')), _color_simbolo(simbolos.get(r.get('symbol')))])
            except (TypeError, ValueError):
                continue
        estilo = {'tipo': 'rangos', 'campo': rend.get('attr'), 'rangos': rangos}
    else:
        estilo = {'tipo': 'unico', 'color': _color_simbolo(next(iter(simbolos.values()), None))}
        avisos.append(f'Simbología «{tipo}»: en el mapa web se usa solo su primer color; QGIS la verá completa')
    campo = estilo.get('campo')
    if campo and campos and campo not in campos:
        avisos.append(f'El estilo usa el campo «{campo}», que no está en la capa')
    return texto, estilo, avisos
