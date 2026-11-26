"""
eventos_bp.py
Blueprint de exportación/importación de eventos especiales (polígonos),
solo admin. Compatible con QGIS (GeoPackage o shapefile en ZIP).
Extraído de app.py como parte de la reorganización en blueprints (paso 7/9).
"""
import os
import shutil
import tempfile
import zipfile
from datetime import datetime

import geopandas as gpd
from flask import Blueprint, after_this_request, jsonify, request, send_file
from shapely.geometry import Polygon as ShapelyPolygon

from auth_utils import _requiere_rol
from utils_zip import ZipInseguroError, _extraer_zip_seguro

import logging
log = logging.getLogger(__name__)

eventos_bp = Blueprint('eventos_bp', __name__)


@eventos_bp.route('/api/exportar-eventos', methods=['POST'])
@_requiere_rol('admin')
def exportar_eventos():
    data     = request.get_json(force=True, silent=True) or {}
    features = data.get('eventos', [])
    formato  = data.get('formato', 'gpkg').lower()

    if not features:
        return jsonify({'error': 'No hay eventos que exportar'}), 400

    try:
        registros = []
        for ev in features:
            # vertices llegan como [[lon, lat], ...]
            coords = [(v[0], v[1]) for v in ev.get('vertices', [])]
            if len(coords) < 3:
                continue
            registros.append({
                'geometry':     ShapelyPolygon(coords),
                'nombre':       str(ev.get('nombre',       '')),
                'fecha_inicio': str(ev.get('fecha_inicio', '')),
                'fecha_fin':    str(ev.get('fecha_fin',    '')),
                'afluencia':    int(ev.get('afluencia',    50)),
                'duracion':     float(ev.get('duracion',   1)),
            })

        if not registros:
            return jsonify({'error': 'Ningún evento tiene geometría válida'}), 400

        gdf = gpd.GeoDataFrame(registros, crs='EPSG:4326')
        sello = datetime.now().strftime('%Y%m%d_%H%M%S')

        tmp_dir = tempfile.mkdtemp(prefix='ev_export_')

        @after_this_request
        def _limpiar_temporal_ev(response):
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return response

        if formato == 'shp':
            gdf.to_file(os.path.join(tmp_dir, 'eventos.shp'), driver='ESRI Shapefile')
            zip_path = os.path.join(tmp_dir, 'eventos_shapefile.zip')
            with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
                for root, _, files in os.walk(tmp_dir):
                    for filename in files:
                        if filename.lower().endswith(('.shp', '.shx', '.dbf', '.prj', '.cpg')):
                            zf.write(os.path.join(root, filename), arcname=filename)
            return send_file(zip_path, mimetype='application/zip',
                             as_attachment=True, download_name=f'eventos_{sello}.zip')

        gpkg_path = os.path.join(tmp_dir, 'eventos.gpkg')
        gdf.to_file(gpkg_path, driver='GPKG', layer='eventos')
        return send_file(gpkg_path, mimetype='application/geopackage+sqlite3',
                         as_attachment=True, download_name=f'eventos_{sello}.gpkg')

    except Exception:
        log.exception('exportar eventos')
        return jsonify({'error': 'Error interno'}), 500


@eventos_bp.route('/api/importar-eventos', methods=['POST'])
@_requiere_rol('admin')
def importar_eventos():
    if 'file' not in request.files:
        return jsonify({'error': 'No se recibió ningún archivo'}), 400

    archivo = request.files['file']
    nombre  = archivo.filename.lower()
    if not nombre.endswith(('.gpkg', '.geojson', '.zip', '.shp')):
        return jsonify({'error': 'Formato no soportado. Usa .gpkg, .geojson, .zip o .shp'}), 400

    tmp_dir = tempfile.mkdtemp(prefix='ev_import_')
    try:
        if nombre.endswith('.zip'):
            zip_path = os.path.join(tmp_dir, archivo.filename)
            archivo.save(zip_path)
            try:
                _extraer_zip_seguro(zip_path, tmp_dir)
            except (ZipInseguroError, zipfile.BadZipFile) as e:
                return jsonify({'error': f'ZIP no válido o inseguro: {e}'}), 400
            ruta_lectura = next((os.path.join(r, f)
                                 for r, _, fs in os.walk(tmp_dir)
                                 for f in fs if f.lower().endswith('.shp')), None)
            if not ruta_lectura:
                return jsonify({'error': 'No se encontró .shp dentro del ZIP'}), 400
        else:
            ruta_lectura = os.path.join(tmp_dir, archivo.filename)
            archivo.save(ruta_lectura)

        gdf = gpd.read_file(ruta_lectura)
        if gdf.crs is None:
            gdf = gdf.set_crs('EPSG:4326')
        elif gdf.crs.to_epsg() != 4326:
            gdf = gdf.to_crs('EPSG:4326')

        gdf = gdf[gdf.geometry.geom_type.isin(['Polygon', 'MultiPolygon'])].reset_index(drop=True)
        if gdf.empty:
            return jsonify({'error': 'El archivo no contiene polígonos válidos'}), 400

        def _val(row, col, default):
            return row[col] if col in row.index and row[col] is not None else default

        features = []
        for _, row in gdf.iterrows():
            geom = row.geometry
            if geom.geom_type == 'MultiPolygon':   # usar el polígono más grande
                geom = max(geom.geoms, key=lambda g: g.area)
            coords = [[lon, lat] for lon, lat in geom.exterior.coords]
            features.append({
                'vertices':     coords,
                'nombre':       str(_val(row, 'nombre',       'Evento importado')),
                'fecha_inicio': str(_val(row, 'fecha_inicio', '')),
                'fecha_fin':    str(_val(row, 'fecha_fin',    '')),
                'afluencia':    int(_val(row, 'afluencia',    50)),
                'duracion':     float(_val(row, 'duracion',   1)),
            })

        return jsonify({'eventos': features, 'total': len(features)})

    except Exception:
        log.exception('importar eventos')
        return jsonify({'error': 'Error interno'}), 500
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)