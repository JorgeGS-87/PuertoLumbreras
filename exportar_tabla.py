"""
exportar_tabla.py
Escritura de las exportaciones de /tabla (fase 6a).

  gpkg      la capa activa en EPSG:4258 + su estilo QGIS por defecto (tabla
            layer_styles) + metadatos de capa (gpkg_metadata, formato QMD de QGIS)
  proyecto  varias capas, cada una con estilo y metadatos, más un proyecto QGIS
            incrustado (tabla qgis_projects): al abrir el .gpkg en QGIS aparece
            «GeoRuta» con todas las capas. Las capas del proyecto apuntan al propio
            archivo por su nombre (./<archivo>.gpkg): si se renombra el archivo, el
            proyecto pide localizarlas, pero cada capa sigue abriéndose con estilo.
  geojson   RFC 7946 (EPSG:4326; respecto a 4258 difiere menos de 1 m)
  shp       .zip con .shp/.shx/.dbf/.prj (4258)/.cpg (UTF-8); nombres de campo de
            más de 10 caracteres se recortan sin repetirse y se avisa
  kml       EPSG:4326 (lo exige el formato); Name = nombre del objeto
  csv       atributos sin geometría, UTF-8 con BOM (se abre bien en Excel)

Todas las funciones reciben GeoDataFrames en EPSG:4258 con columna fid. GPKG y
Shapefile se escriben en el SRC de almacenamiento de cada capa (capa['src'], 4258
salvo las capas reproyectadas); el proyecto QGIS usa 4258 y reproyecta al vuelo.
Una capa con estilo QML importado (capa['qml']) lo usa en vez del de la web.
"""
import binascii
import io
import json
import math
import os
import re
import sqlite3
import uuid
import warnings
import zipfile
from datetime import datetime

import fiona
import geopandas as gpd
import pandas as pd
from pyproj import CRS
from shapely.geometry import MultiLineString, MultiPoint, MultiPolygon
from xml.sax.saxutils import escape, quoteattr

import estilos_qgis

SRC = 'EPSG:4258'
FORMATOS = {
    'proyecto': ('application/geopackage+sqlite3', '.gpkg'),
    'gpkg':     ('application/geopackage+sqlite3', '.gpkg'),
    'geojson':  ('application/geo+json', '.geojson'),
    'shp':      ('application/zip', '.zip'),
    'kml':      ('application/vnd.google-earth.kml+xml', '.kml'),
    'csv':      ('text/csv; charset=utf-8', '.csv'),
}

# fiona trae el driver KML de GDAL pero no lo declara como escribible
fiona.supported_drivers.setdefault('KML', 'rw')


# ── Preparación común ───────────────────────────────────────────────────────

def _limpiar_valor(v):
    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.isoformat()
    if isinstance(v, str) and v.strip().lower() in ('none', 'nan'):
        return None
    return v


def _preparar(gdf):
    """Copia con valores limpios (NULL de verdad, fechas como texto) y geometrías
    de un solo tipo (si hay simples y múltiples, todas múltiples)."""
    gdf = gdf.copy()
    for c in gdf.columns:
        if c == 'geometry':
            continue
        if gdf[c].dtype == object or pd.api.types.is_datetime64_any_dtype(gdf[c].dtype):
            gdf[c] = gdf[c].map(_limpiar_valor).astype(object)
    tipos = set(gdf.geometry.geom_type.dropna())
    promover = {'LineString': MultiLineString, 'Point': MultiPoint, 'Polygon': MultiPolygon}
    for simple, multi in promover.items():
        if simple in tipos and ('Multi' + simple) in tipos:
            gdf['geometry'] = gdf.geometry.map(lambda g: multi([g]) if g is not None and g.geom_type == simple else g)
    if 'fid' in gdf.columns:
        gdf['fid'] = gdf['fid'].astype('int64')
    return gdf


def _schema_texto(gdf):
    """Esquema para fiona con las columnas object como texto (evita que una columna
    toda NULL se escriba con un tipo raro)."""
    schema = gpd.io.file.infer_schema(gdf)
    for c, t in list(schema['properties'].items()):
        if gdf[c].dtype == object:
            schema['properties'][c] = 'str'
    return schema


# ── GeoPackage ───────────────────────────────────────────────────────────────

_SQL_ESTILOS = """
CREATE TABLE IF NOT EXISTS layer_styles (
    id INTEGER PRIMARY KEY AUTOINCREMENT, f_table_catalog TEXT(256), f_table_schema TEXT(256),
    f_table_name TEXT(256), f_geometry_column TEXT(256), styleName TEXT(30), styleQML TEXT,
    styleSLD TEXT, useAsDefault BOOLEAN, description TEXT, owner TEXT(30), ui TEXT(30),
    update_time DATETIME DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE TABLE IF NOT EXISTS gpkg_metadata (
    id INTEGER CONSTRAINT m_pk PRIMARY KEY ASC NOT NULL, md_scope TEXT NOT NULL DEFAULT 'dataset',
    md_standard_uri TEXT NOT NULL, mime_type TEXT NOT NULL DEFAULT 'text/xml',
    metadata TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS gpkg_metadata_reference (
    reference_scope TEXT NOT NULL, table_name TEXT, column_name TEXT, row_id_value INTEGER,
    timestamp DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    md_file_id INTEGER NOT NULL, md_parent_id INTEGER,
    CONSTRAINT crmr_mfi_fk FOREIGN KEY (md_file_id) REFERENCES gpkg_metadata(id),
    CONSTRAINT crmr_mpi_fk FOREIGN KEY (md_parent_id) REFERENCES gpkg_metadata(id));
"""
_EXT_METADATOS = 'http://www.geopackage.org/spec120/#extension_metadata'


def _escribir_capa_gpkg(ruta, capa):
    src = capa.get('src') or SRC
    gdf = _preparar(capa['gdf'])
    if gdf.crs is not None and CRS(gdf.crs) != CRS(src):
        gdf = gdf.to_crs(src)
    if len(gdf):
        gdf.to_file(ruta, driver='GPKG', layer=capa['tabla'], schema=_schema_texto(gdf), encoding='utf-8')
    else:
        # GeoPandas no escribe capas vacías con tipo: se crea con fiona
        props = {c: ('int' if c == 'fid' else 'str') for c in gdf.columns if c != 'geometry'}
        geom = {'punto': 'Point', 'linea': 'LineString', 'poligono': 'Polygon'}[capa['geom']]
        with fiona.open(ruta, 'w', driver='GPKG', layer=capa['tabla'], crs_wkt=CRS(src).to_wkt(),
                        schema={'geometry': geom, 'properties': props}):
            pass
    return gdf


_RE_RENDERER = re.compile(r'<renderer-v2\b.*?</renderer-v2>', re.S)


def renderer_de_qml(texto):
    """El elemento <renderer-v2> de un QML (para el proyecto incrustado), o None."""
    m = _RE_RENDERER.search(texto or '')
    return m.group(0) if m else None


def _anadir_estilo_y_metadatos(con, capa, gdf):
    propio = capa.get('qml')
    renderer = renderer_de_qml(propio) if propio else None
    if renderer:
        qml_texto = propio
    else:
        renderer = estilos_qgis.renderer_capa(capa['tipo_estilo'], gdf, color=capa.get('color'))
        qml_texto = estilos_qgis.qml(renderer)
    con.execute(
        'INSERT INTO layer_styles (f_table_catalog, f_table_schema, f_table_name, f_geometry_column, '
        'styleName, styleQML, styleSLD, useAsDefault, description, owner, ui) '
        "VALUES ('', '', ?, 'geom', ?, ?, '', 1, ?, 'GeoRuta', '')",
        (capa['tabla'], capa['nombre'][:30], qml_texto, f'Estilo GeoRuta: {capa["nombre"]}'))
    cur = con.execute("INSERT INTO gpkg_metadata (md_scope, md_standard_uri, mime_type, metadata) "
                      "VALUES ('dataset', 'http://mrcc.com/qgis.dtd', 'text/xml', ?)",
                      (estilos_qgis.qmd(capa['metadatos']),))
    con.execute("INSERT INTO gpkg_metadata_reference (reference_scope, table_name, md_file_id) "
                "VALUES ('table', ?, ?)", (capa['tabla'], cur.lastrowid))
    return renderer


def _registrar_tablas_extra(con):
    con.executescript(_SQL_ESTILOS)
    existentes = {r[0] for r in con.execute('SELECT table_name FROM gpkg_contents')}
    if 'layer_styles' not in existentes:
        con.execute("INSERT INTO gpkg_contents (table_name, data_type, identifier, description) "
                    "VALUES ('layer_styles', 'attributes', 'layer_styles', 'Estilos de QGIS')")
    ext = {(r[0], r[2]) for r in con.execute('SELECT table_name, column_name, extension_name FROM gpkg_extensions')}
    for tabla in ('gpkg_metadata', 'gpkg_metadata_reference'):
        if (tabla, 'gpkg_metadata') not in ext:
            con.execute("INSERT INTO gpkg_extensions (table_name, column_name, extension_name, definition, scope) "
                        "VALUES (?, NULL, 'gpkg_metadata', ?, 'read-write')", (tabla, _EXT_METADATOS))


def escribir_gpkg(ruta, capas, proyecto=None):
    """capas: [{'tabla', 'nombre', 'gdf', 'geom', 'tipo_estilo', 'metadatos'}].
    proyecto: None o {'nombre', 'titulo', 'archivo'} para incrustar un proyecto QGIS."""
    escritas = []
    for capa in capas:
        escritas.append((capa, _escribir_capa_gpkg(ruta, capa)))
    con = sqlite3.connect(ruta)
    try:
        _registrar_tablas_extra(con)
        renderers = [_anadir_estilo_y_metadatos(con, capa, gdf) for capa, gdf in escritas]
        if proyecto:
            _incrustar_proyecto(con, proyecto, escritas, renderers)
        con.commit()
    finally:
        con.close()


# ── Proyecto QGIS incrustado ─────────────────────────────────────────────────

_WKT_4258 = CRS.from_epsg(4258).to_wkt()
_SRS_XML = ('<spatialrefsys nativeFormat="Wkt"><wkt>' + escape(_WKT_4258) + '</wkt>'
            '<proj4>+proj=longlat +ellps=GRS80 +no_defs</proj4><srsid>3204</srsid><srid>4258</srid>'
            '<authid>EPSG:4258</authid><description>ETRS89</description><projectionacronym>longlat</projectionacronym>'
            '<ellipsoidacronym>EPSG:7019</ellipsoidacronym><geographicflag>true</geographicflag></spatialrefsys>')


def srs_xml(src):
    """<spatialrefsys> de QGIS para un SRC EPSG (QGIS lo resuelve por authid y wkt)."""
    crs = CRS(src)
    if crs.to_epsg() == 4258:
        return _SRS_XML
    epsg = crs.to_epsg()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)      # PROJ avisa de que proj4 es aproximado
        proj4 = crs.to_proj4() or ''
    return ('<spatialrefsys nativeFormat="Wkt"><wkt>' + escape(crs.to_wkt()) + '</wkt>'
            f'<proj4>{escape(proj4)}</proj4><srid>{epsg}</srid><authid>EPSG:{epsg}</authid>'
            f'<description>{escape(crs.name)}</description>'
            f'<geographicflag>{"true" if crs.is_geographic else "false"}</geographicflag></spatialrefsys>')
_GEOM_QGIS = {'punto': ('Point', 'Point'), 'linea': ('Line', 'LineString'), 'poligono': ('Polygon', 'Polygon')}


def _wkb_type(gdf, geom):
    tipos = set(gdf.geometry.geom_type.dropna())
    base = _GEOM_QGIS[geom][1]
    return ('Multi' + base) if any(t.startswith('Multi') for t in tipos) else base


def _incrustar_proyecto(con, proyecto, escritas, renderers):
    capas_xml, arbol, orden, extension = [], [], [], None
    for (capa, gdf), renderer in zip(escritas, renderers):
        lid = f'{capa["tabla"]}_{uuid.uuid4().hex[:12]}'
        fuente = f'./{proyecto["archivo"]}|layername={capa["tabla"]}'
        geometria = _GEOM_QGIS[capa['geom']][0]
        visible = 'Qt::Checked' if capa.get('visible', True) else 'Qt::Unchecked'
        arbol.append(f'<layer-tree-layer id="{lid}" name={quoteattr(capa["nombre"])} providerKey="ogr" '
                     f'source={quoteattr(fuente)} checked="{visible}" expanded="1"><customproperties><Option/></customproperties></layer-tree-layer>')
        orden.append(f'<layer id="{lid}"/>')
        capas_xml.append(
            f'<maplayer type="vector" geometry="{geometria}" wkbType="{_wkb_type(gdf, capa["geom"])}" '
            f'styleCategories="AllStyleCategories" hasScaleBasedVisibilityFlag="0" readOnly="0" labelsEnabled="0">'
            f'<id>{lid}</id><datasource>{escape(fuente)}</datasource>'
            f'<layername>{escape(capa["nombre"])}</layername><srs>{srs_xml(capa.get("src") or SRC)}</srs>'
            f'<resourceMetadata>{estilos_qgis.recurso_metadatos(capa["metadatos"])}</resourceMetadata>'
            f'<provider encoding="UTF-8">ogr</provider>{renderer}</maplayer>')
        if len(capa['gdf']) and capa.get('visible', True):
            b = capa['gdf'].total_bounds              # en 4258, el SRC del proyecto
            extension = b if extension is None else [min(extension[0], b[0]), min(extension[1], b[1]),
                                                     max(extension[2], b[2]), max(extension[3], b[3])]
    if extension is None:
        extension = [-1.95, 37.45, -1.70, 37.62]
    x0, y0, x1, y1 = extension
    mx, my = (x1 - x0) * 0.05 or 0.005, (y1 - y0) * 0.05 or 0.005
    qgs = (
        f"{estilos_qgis.DOCTYPE}\n"
        f'<qgis version="{estilos_qgis.VERSION_QGIS}" projectname={quoteattr(proyecto["titulo"])}>'
        f'<homePath path=""/><title>{escape(proyecto["titulo"])}</title>'
        f'<projectCrs>{_SRS_XML}</projectCrs>'
        f'<layer-tree-group><customproperties><Option/></customproperties>{"".join(arbol)}</layer-tree-group>'
        f'<projectlayers>{"".join(capas_xml)}</projectlayers>'
        f'<layerorder>{"".join(orden)}</layerorder>'
        f'<mapcanvas name="theMapCanvas" annotationsVisible="1"><units>degrees</units>'
        f'<extent><xmin>{x0 - mx}</xmin><ymin>{y0 - my}</ymin><xmax>{x1 + mx}</xmax><ymax>{y1 + my}</ymax></extent>'
        f'<rotation>0</rotation><destinationsrs>{_SRS_XML}</destinationsrs><rendermaptile>0</rendermaptile></mapcanvas>'
        f'<properties><Paths><Absolute type="bool">false</Absolute></Paths>'
        f'<Measurement><DistanceUnits type="QString">meters</DistanceUnits><AreaUnits type="QString">m2</AreaUnits></Measurement>'
        f'</properties></qgis>\n')
    qgz = io.BytesIO()
    with zipfile.ZipFile(qgz, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr(f'{proyecto["nombre"]}.qgs', qgs.encode('utf-8'))
    meta = json.dumps({'last_modified_time': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
                       'last_modified_user': 'GeoRuta'})
    con.execute('CREATE TABLE IF NOT EXISTS qgis_projects(name TEXT PRIMARY KEY, metadata BLOB, content BLOB)')
    con.execute('INSERT OR REPLACE INTO qgis_projects (name, metadata, content) VALUES (?, ?, ?)',
                (proyecto['nombre'], meta, binascii.hexlify(qgz.getvalue()).decode('ascii')))


# ── Otros formatos ───────────────────────────────────────────────────────────

def escribir_geojson(ruta, gdf):
    gdf = _preparar(gdf).to_crs('EPSG:4326')
    datos = json.loads(gdf.to_json(na='null', show_bbox=False, drop_id=True))
    for f, fid in zip(datos['features'], gdf['fid']):
        f['id'] = int(fid)
    with open(ruta, 'w', encoding='utf-8') as fh:
        json.dump(datos, fh, ensure_ascii=False)


def nombres_dbf(columnas):
    """Nombres de campo de 10 caracteres como máximo, sin repetirse.
    Devuelve (renombrado, avisos)."""
    usados, renombrado, avisos = set(), {}, []
    for c in columnas:
        nuevo = c[:10]
        i = 1
        while nuevo.lower() in usados:
            sufijo = f'_{i}'
            nuevo = c[:10 - len(sufijo)] + sufijo
            i += 1
        usados.add(nuevo.lower())
        renombrado[c] = nuevo
        if nuevo != c:
            avisos.append(f'{c} → {nuevo}')
    return renombrado, avisos


def escribir_shp_zip(ruta_zip, gdf, nombre, carpeta, src=SRC):
    gdf = _preparar(gdf)
    if gdf.crs is not None and CRS(gdf.crs) != CRS(src):
        gdf = gdf.to_crs(src)
    renombrado, avisos = nombres_dbf([c for c in gdf.columns if c != 'geometry'])
    gdf = gdf.rename(columns=renombrado)
    base = os.path.join(carpeta, nombre)
    schema = _schema_texto(gdf) if len(gdf) else None
    if len(gdf):
        gdf.to_file(base + '.shp', driver='ESRI Shapefile', encoding='utf-8', schema=schema)
    else:
        geom = 'Point'
        with fiona.open(base + '.shp', 'w', driver='ESRI Shapefile', crs_wkt=CRS(src).to_wkt(), encoding='utf-8',
                        schema={'geometry': geom, 'properties': {c: 'str' for c in gdf.columns if c != 'geometry'}}):
            pass
    with open(base + '.cpg', 'w', encoding='ascii') as fh:
        fh.write('UTF-8')
    with zipfile.ZipFile(ruta_zip, 'w', zipfile.ZIP_DEFLATED) as z:
        for ext in ('.shp', '.shx', '.dbf', '.prj', '.cpg'):
            if os.path.exists(base + ext):
                z.write(base + ext, arcname=nombre + ext)
    return avisos


def _columna_nombre(gdf):
    for c in ('nombre', 'Nombre', 'name', 'obs_id'):
        if c in gdf.columns:
            return c
    return None


def escribir_kml(ruta, gdf, titulo):
    gdf = _preparar(gdf).to_crs('EPSG:4326')
    col = _columna_nombre(gdf)
    gdf = gdf.copy()
    gdf.insert(0, 'Name', gdf[col].map(lambda v: '' if v is None else str(v)) if col else gdf['fid'].astype(str))
    if 'Description' not in gdf.columns:
        gdf.insert(1, 'Description', '')
    gdf.to_file(ruta, driver='KML', layer=titulo, schema=_schema_texto(gdf) if len(gdf) else None)


def escribir_csv(ruta, gdf):
    df = pd.DataFrame(_preparar(gdf).drop(columns='geometry'))
    df.to_csv(ruta, index=False, encoding='utf-8-sig')


def nombre_seguro(texto):
    t = re.sub(r'[^\w\-]+', '_', texto, flags=re.UNICODE).strip('_')
    return t[:60] or 'capa'


def nombre_ascii(texto):
    """Nombre de tabla ASCII en minúsculas (como espera QGIS): «Buffer 50 m · Vías» → buffer_50_m_vias."""
    import unicodedata
    t = unicodedata.normalize('NFKD', str(texto)).encode('ascii', 'ignore').decode('ascii').lower()
    t = re.sub(r'[^a-z0-9]+', '_', t).strip('_')
    return (t[:50] or 'capa')


# Caracteres que Windows no admite en un nombre de archivo, y nombres reservados
_PROHIBIDOS_WINDOWS = set('<>:"/\\|?*')
_RESERVADOS_WINDOWS = {'CON', 'PRN', 'AUX', 'NUL'} | {f'COM{i}' for i in range(1, 10)} | {f'LPT{i}' for i in range(1, 10)}


def validar_nombre_archivo(texto, extension='.gpkg'):
    """Nombre de archivo válido en Windows, con la extensión al final.
    Lanza ValueError con el motivo si no lo es."""
    if not isinstance(texto, str):
        raise ValueError('Escribe el nombre del archivo')
    nombre = texto.strip()
    if nombre.lower().endswith(extension):
        nombre = nombre[:-len(extension)].rstrip()
    if not nombre:
        raise ValueError('Escribe el nombre del archivo')
    malos = sorted({c for c in nombre if c in _PROHIBIDOS_WINDOWS or ord(c) < 32})
    if malos:
        vistos = ' '.join(repr(c)[1:-1] if ord(c) < 32 else c for c in malos)
        raise ValueError(f'El nombre no puede llevar estos caracteres: {vistos}')
    if nombre.endswith('.') or nombre.endswith(' '):
        raise ValueError('El nombre no puede terminar en punto ni en espacio')
    if nombre.split('.')[0].upper() in _RESERVADOS_WINDOWS:
        raise ValueError(f'«{nombre}» es un nombre reservado en Windows')
    if len(nombre) > 120:
        raise ValueError('El nombre es demasiado largo (120 caracteres como máximo)')
    return nombre + extension
