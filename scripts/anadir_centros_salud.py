"""
scripts/anadir_centros_salud.py
Añade la categoría de POI "Centros de salud" a static/data/PuntosDinteres.zip.

Lista revisada a mano (13/12/2026). Cada centro sale de una fuente:
  · OSM: la posición es el centroide real del objeto de OpenStreetMap (nodo,
    área o relación), descargado de la Overpass API. Teléfono y web se toman
    de OSM solo si OSM los tiene.
  · MurciaSalud + CartoCiudad: dirección del catálogo oficial de centros
    sanitarios; la posición es la del registro SEIG de CartoCiudad (IGN).
murciasalud.es bloquea el acceso automático: la lista de la Zona Básica 49
está pendiente de contrastar a mano (ver docs/REGISTRO_PROYECTO.txt).

Formato: mismo shapefile POIs.shp que el resto de categorías (EPSG:3857, UTF-8,
mismos campos) con dos campos nuevos, "subtipo" (Hospital / Centro de salud /
Consultorio) y "fuente", vacíos en los POI anteriores. "tipo" es la categoría.
Al reescribir el shapefile se quitan .sbn/.sbx (índices opcionales de ArcGIS
que geopandas no genera); .prj y .cpg se conservan tal cual.

Uso:   python scripts/anadir_centros_salud.py            (descarga y muestra la lista)
       python scripts/anadir_centros_salud.py --aplicar  (copia en backups/ y guarda)
Es idempotente: sustituye la categoría si ya existe.

Datos: © OpenStreetMap contributors (ODbL); CartoCiudad © IGN (CC BY 4.0).
"""
import io
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from datetime import datetime

import geopandas as gpd
import pandas as pd
import requests
from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polygonize, transform, unary_union

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZIP_POIS = os.path.join(BASE_DIR, 'static', 'data', 'PuntosDinteres.zip')
DIR_BACKUP = os.path.join(BASE_DIR, 'backups')
OVERPASS = os.environ.get('OVERPASS_URL', 'https://overpass-api.de/api/interpreter')
CARTOCIUDAD = 'https://www.cartociudad.es/geocoder/api/geocoder/candidatesJsonp'
USER_AGENT = 'GeoRuta/1.0 (proyecto TFT, Puerto Lumbreras)'
CATEGORIA = 'Centros de salud'
CENTRO_PUEBLO = (-1.8104, 37.5598)          # lon, lat
FUENTE_OSM = 'OSM'
FUENTE_OFICIAL = 'MurciaSalud + CartoCiudad'

# osm: (tipo, id) | seig: (id del registro, texto de búsqueda en CartoCiudad)
CENTROS = [
    dict(Nombre='CENTRO DE SALUD DE PUERTO LUMBRERAS', subtipo='Centro de salud',
         osm=('way', 508777362), CP='30890', Pedanía='PUERTO LUMBRERAS'),
    dict(Nombre='CONSULTORIO BARRIO DEL FRANCÉS', subtipo='Consultorio',
         osm=('way', 508796125), Dirección='Avda. Almería / Avda. de Astudillo s/n',
         CP='30890', Pedanía='PUERTO LUMBRERAS'),
    dict(Nombre='CONSULTORIO DE ALMENDRICOS', subtipo='Consultorio',
         seig=('SEIG_C_1430001278', 'consultorio almendricos'),
         Dirección='C/ Cortada 13', CP='30893', Pedanía='ALMENDRICOS (LORCA)'),
    dict(Nombre='CONSULTORIO DE LA CAMPANA / POZO HIGUERA', subtipo='Consultorio',
         seig=('SEIG_C_1430005083', 'consultorio la campana'),
         Dirección='C/ del Centro 1', CP='30813', Pedanía='LA CAMPANA (LORCA)'),
    dict(Nombre='HOSPITAL GENERAL UNIVERSITARIO RAFAEL MÉNDEZ', subtipo='Hospital',
         osm=('relation', 3153303), Pedanía='LORCA'),
    dict(Nombre='HOSPITAL VIRGEN DEL ALCÁZAR', subtipo='Hospital',
         osm=('way', 165395680), Pedanía='LORCA'),
    dict(Nombre='HOSPITAL LA INMACULADA', subtipo='Hospital',
         osm=('way', 1421500769), Dirección='Avda. de la Doctora Ana Parra',
         CP='04600', Pedanía='HUÉRCAL-OVERA'),
    dict(Nombre='POLICLÍNICA ÁGUILAS', subtipo='Hospital',
         osm=('node', 8661142191), Dirección='Calle Juan Gray', Pedanía='ÁGUILAS'),
]
CAMPOS = ['Nombre', 'tipo', 'Dirección', 'CP', 'Pedanía', 'Teléfono', 'email', 'URL', 'subtipo', 'fuente']

_a_utm = Transformer.from_crs(4326, 25830, always_xy=True).transform
_a_geo = Transformer.from_crs(25830, 4326, always_xy=True).transform


def _post_overpass(consulta, intentos=5):
    for i in range(intentos):
        try:
            r = requests.post(OVERPASS, data={'data': consulta},
                              headers={'User-Agent': USER_AGENT}, timeout=180)
            if r.status_code == 200:
                return r.json()
            print(f'  Overpass respondió {r.status_code}; reintento...')
        except requests.RequestException as e:
            print(f'  Overpass falló ({e}); reintento...')
        time.sleep(15 * (i + 1))
    raise RuntimeError('Overpass no responde; vuelve a intentarlo más tarde')


def _centroide(elem):
    """Centroide real (calculado en ETRS89 / UTM 30N) de un nodo, área o multipolígono."""
    if elem['type'] == 'node':
        return elem['lon'], elem['lat']
    if elem['type'] == 'way':
        geom = Polygon([(p['lon'], p['lat']) for p in elem['geometry']])
    else:
        def anillos(rol):
            lineas = [LineString([(p['lon'], p['lat']) for p in m['geometry']])
                      for m in elem['members'] if m['type'] == 'way' and m['role'] == rol]
            return unary_union(list(polygonize(unary_union(lineas)))) if lineas else None
        geom = anillos('outer')
        interior = anillos('inner')
        if interior is not None:
            geom = geom.difference(interior)
    c = transform(_a_geo, transform(_a_utm, geom).centroid)
    return c.x, c.y


def descargar_osm():
    ids = {}
    for c in CENTROS:
        if 'osm' in c:
            ids.setdefault(c['osm'][0], []).append(str(c['osm'][1]))
    consulta = '[out:json][timeout:120];(' + ''.join(
        f'{t}(id:{",".join(v)});' for t, v in ids.items()) + ');out geom;'
    return {(e['type'], e['id']): e for e in _post_overpass(consulta)['elements']}


def buscar_seig(id_registro, texto):
    r = requests.get(CARTOCIUDAD, params={'q': texto, 'limit': 10},
                     headers={'User-Agent': USER_AGENT}, timeout=60)
    r.raise_for_status()
    t = r.text
    for cand in json.loads(t[t.find('(') + 1:t.rfind(')')]):
        if cand.get('id') == id_registro:
            return cand['lng'], cand['lat']
    raise RuntimeError(f'CartoCiudad no devuelve el registro {id_registro}')


def construir():
    osm = descargar_osm()
    filas = []
    for c in CENTROS:
        fila = {k: '' for k in CAMPOS}
        fila.update({k: v for k, v in c.items() if k in CAMPOS})
        fila['tipo'] = CATEGORIA
        if 'osm' in c:
            elem = osm[c['osm']]
            lon, lat = _centroide(elem)
            tags = elem.get('tags', {})
            fila['Teléfono'] = tags.get('phone') or tags.get('contact:phone') or ''
            fila['URL'] = tags.get('website') or tags.get('contact:website') or ''
            fila['fuente'] = FUENTE_OSM
        else:
            lon, lat = buscar_seig(*c['seig'])
            fila['fuente'] = FUENTE_OFICIAL
        fila['geometry'] = Point(lon, lat)
        filas.append(fila)
    return gpd.GeoDataFrame(filas, geometry='geometry', crs='EPSG:4326')


def main():
    aplicar = '--aplicar' in sys.argv[1:]
    nuevos = construir()
    centro = transform(_a_utm, Point(*CENTRO_PUEBLO))
    for _, f in nuevos.iterrows():
        km = transform(_a_utm, f.geometry).distance(centro) / 1000
        print(f"{f['Nombre']:<46} {f['subtipo']:<15} {f.geometry.y:.6f}, {f.geometry.x:.6f}"
              f"  {km:5.1f} km  {f['fuente']:<26} {f['Teléfono']} {f['URL']}")
    if not aplicar:
        print('Nada escrito. Para guardar: python scripts/anadir_centros_salud.py --aplicar')
        return

    with zipfile.ZipFile(ZIP_POIS) as z:
        originales = {i.filename: (i, z.read(i)) for i in z.infolist()}
    tmp = tempfile.mkdtemp(prefix='pois_')
    try:
        for nombre, (_, datos) in originales.items():
            with open(os.path.join(tmp, nombre), 'wb') as f:
                f.write(datos)
        shp = os.path.join(tmp, 'POIs.shp')
        actuales = gpd.read_file(shp, encoding='utf-8')
        crs = actuales.crs
        actuales = actuales[actuales['tipo'] != CATEGORIA]          # idempotente
        for campo in ('subtipo', 'fuente'):
            if campo not in actuales.columns:
                actuales[campo] = ''
        todos = pd.concat([actuales[CAMPOS + ['geometry']], nuevos.to_crs(crs)[CAMPOS + ['geometry']]],
                          ignore_index=True)
        todos = gpd.GeoDataFrame(todos, geometry='geometry', crs=crs).fillna('')

        salida = os.path.join(tmp, 'salida')
        os.makedirs(salida)
        todos.to_file(os.path.join(salida, 'POIs.shp'), encoding='utf-8')

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            for ext in ('cpg', 'dbf', 'prj', 'shp', 'shx'):
                nombre = f'POIs.{ext}'
                if ext in ('prj', 'cpg'):          # se conservan tal cual
                    datos = originales[nombre][1]
                else:
                    with open(os.path.join(salida, nombre), 'rb') as f:
                        datos = f.read()
                z.writestr(nombre, datos)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    os.makedirs(DIR_BACKUP, exist_ok=True)
    copia = os.path.join(DIR_BACKUP, f'PuntosDinteres_{datetime.now():%Y-%m-%d_%H%M%S}_antes_centros_salud.zip')
    shutil.copy2(ZIP_POIS, copia)
    with open(ZIP_POIS + '.tmp', 'wb') as f:
        f.write(buf.getvalue())
    os.replace(ZIP_POIS + '.tmp', ZIP_POIS)
    print(f'Guardado {os.path.relpath(ZIP_POIS, BASE_DIR)} ({len(todos)} POI). '
          f'Copia del original: {os.path.relpath(copia, BASE_DIR)}')


if __name__ == '__main__':
    main()
