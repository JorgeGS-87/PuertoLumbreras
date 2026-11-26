"""
obstaculos_bp.py
Blueprint de exportación/importación de obstáculos (GeoPackage, shapefile
ZIP, GeoJSON y CSV, este último con resolución de portal → coordenadas).
Extraído de app.py como parte de la reorganización en blueprints (paso 7/9).
"""
import csv
import io
import os
import shutil
import tempfile
import zipfile
from datetime import datetime

import geopandas as gpd
from flask import (Blueprint, Response, after_this_request, jsonify, request,
                   send_file)
from shapely.geometry import Point

import state
from auth_utils import _requiere_rol
from utils_geo import _normalizar_nombre_via
from utils_zip import ZipInseguroError, _extraer_zip_seguro

import logging
log = logging.getLogger(__name__)

obstaculos_bp = Blueprint('obstaculos_bp', __name__)


# ==================== GeoPackage / Shapefile ====================

@obstaculos_bp.route('/api/exportar-obstaculos', methods=['POST'])
@_requiere_rol('registrado', 'admin')
def exportar_obstaculos():
    """Exporta obstáculos como GeoPackage (.gpkg) o shapefile comprimido (.zip)."""
    data     = request.get_json(force=True, silent=True) or {}
    features = data.get('obstaculos', [])
    formato  = data.get('formato', 'gpkg').lower()

    if not features:
        return jsonify({'error': 'No hay obstáculos que exportar'}), 400

    try:
        registros = []
        for obs in features:
            try:
                nivel_val = max(1, min(3, int(obs.get('nivel', 2))))
            except (ValueError, TypeError):
                nivel_val = 2
            registros.append({
                'geometry':       Point(obs['lon'], obs['lat']),
                'id':             str(obs.get('id', '')),
                'nivel':          nivel_val,
                'vias_afectadas': str(obs.get('vias_afectadas', '')),
                'fecha_creacion': str(obs.get('fecha_creacion', '')),
            })

        gdf   = gpd.GeoDataFrame(registros, crs='EPSG:4326')
        sello = datetime.now().strftime('%Y%m%d_%H%M%S')

        tmp_dir = tempfile.mkdtemp(prefix='obs_export_')

        @after_this_request
        def _limpiar_temporal_obs(response):
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return response

        if formato == 'shp':
            gdf.to_file(os.path.join(tmp_dir, 'obstaculos.shp'), driver='ESRI Shapefile')
            zip_path = os.path.join(tmp_dir, 'obstaculos_shapefile.zip')
            with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
                for root, _, files in os.walk(tmp_dir):
                    for filename in files:
                        if filename.lower().endswith(('.shp', '.shx', '.dbf', '.prj', '.cpg')):
                            zf.write(os.path.join(root, filename), arcname=filename)
            return send_file(zip_path, mimetype='application/zip',
                             as_attachment=True, download_name=f'obstaculos_{sello}.zip')

        gpkg_path = os.path.join(tmp_dir, 'obstaculos.gpkg')
        gdf.to_file(gpkg_path, driver='GPKG', layer='obstaculos')
        return send_file(gpkg_path, mimetype='application/geopackage+sqlite3',
                         as_attachment=True, download_name=f'obstaculos_{sello}.gpkg')

    except Exception:
        import traceback; log.exception('exportar obstáculos')
        return jsonify({'error': 'Error interno'}), 500


@obstaculos_bp.route('/api/importar-obstaculos', methods=['POST'])
@_requiere_rol('registrado', 'admin')
def importar_obstaculos():
    """Lee un .gpkg/.geojson/.zip/.shp de obstáculos y devuelve las features como JSON."""
    if 'file' not in request.files:
        return jsonify({'error': 'No se recibió ningún archivo'}), 400

    archivo = request.files['file']
    nombre  = archivo.filename.lower()
    if not nombre.endswith(('.gpkg', '.geojson', '.zip', '.shp')):
        return jsonify({'error': 'Formato no soportado. Usa .gpkg, .geojson, .zip o .shp'}), 400

    tmp_dir = tempfile.mkdtemp(prefix='obs_import_')
    try:
        if nombre.endswith('.zip'):
            zip_path = os.path.join(tmp_dir, archivo.filename)
            archivo.save(zip_path)
            try:
                _extraer_zip_seguro(zip_path, tmp_dir)
            except (ZipInseguroError, zipfile.BadZipFile) as e:
                return jsonify({'error': f'ZIP no válido o inseguro: {e}'}), 400
            ruta_tmp = next((os.path.join(r, f)
                             for r, _, fs in os.walk(tmp_dir)
                             for f in fs if f.lower().endswith('.shp')), None)
            if not ruta_tmp:
                return jsonify({'error': 'No se encontró .shp dentro del ZIP'}), 400
        else:
            ruta_tmp = os.path.join(tmp_dir, archivo.filename)
            archivo.save(ruta_tmp)

        gdf = gpd.read_file(ruta_tmp)
        if gdf.crs is None:
            gdf = gdf.set_crs('EPSG:4326')
        elif gdf.crs.to_epsg() != 4326:
            gdf = gdf.to_crs('EPSG:4326')

        gdf = gdf[gdf.geometry.geom_type == 'Point'].reset_index(drop=True)
        if gdf.empty:
            return jsonify({'error': 'El archivo no contiene geometrías de punto válidas'}), 400

        def _val(row, col, default):
            return row[col] if col in row and row[col] is not None else default

        features = []
        for _, row in gdf.iterrows():
            if 'nivel' in row and row['nivel'] is not None:
                try:
                    nivel_val = max(1, min(3, int(row['nivel'])))
                except Exception:
                    nivel_val = 1
            else:
                nivel_val = 1  # Amarillo por defecto

            features.append({
                'lat':            row.geometry.y,
                'lon':            row.geometry.x,
                'id':             _val(row, 'id', None),
                'nivel':          nivel_val,
                'vias_afectadas': str(_val(row, 'vias_afectadas', '')),
                'fecha_creacion': str(_val(row, 'fecha_creacion', '')),
            })

        return jsonify({'obstaculos': features, 'total': len(features)})

    except Exception:
        log.exception('importar obstáculos')
        return jsonify({'error': 'Error interno'}), 500
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ==================== CSV ====================

@obstaculos_bp.route('/api/exportar-obstaculos-csv', methods=['POST'])
@_requiere_rol('registrado', 'admin')
def exportar_obstaculos_csv():
    """CSV: id, Nombre, coord_lat, coord_lon, Nivel, Cruce, Calles, Portal"""
    data     = request.get_json(force=True, silent=True) or {}
    features = data.get('obstaculos', [])

    if not features:
        return jsonify({'error': 'No hay obstáculos que exportar'}), 400

    try:
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(['id', 'Nombre', 'coord_lat', 'coord_lon', 'Nivel', 'Cruce', 'Calles', 'Portal'])

        for obs in features:
            try:
                nivel_val = max(1, min(3, int(obs.get('Nivel', obs.get('nivel', 1)))))
            except (ValueError, TypeError):
                nivel_val = 2

            coord_lat = obs.get('coord_lat')
            coord_lon = obs.get('coord_lon')
            if coord_lat is None or coord_lon is None:
                continue

            obs_id = obs.get('id', '')
            writer.writerow([
                obs_id,
                obs.get('Nombre', obs.get('nombre', str(obs_id))) or str(obs_id),
                coord_lat,
                coord_lon,
                nivel_val,
                obs.get('Cruce',  obs.get('cruce',  'No')),
                obs.get('Calles', obs.get('calles', '')),
                obs.get('Portal', obs.get('portal', '')),
            ])

        nombre = f"obstaculos_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        return Response(
            output.getvalue(),
            mimetype='text/csv; charset=utf-8',
            headers={'Content-Disposition': f'attachment; filename={nombre}'}
        )

    except Exception:
        log.exception('exportar obstáculos CSV')
        return jsonify({'error': 'Error interno'}), 500


@obstaculos_bp.route('/api/importar-obstaculos-csv', methods=['POST'])
@_requiere_rol('registrado', 'admin')
def importar_obstaculos_csv():
    """
    Importa obstáculos desde CSV. Soporta varios nombres de columna:
      Latitud: coord_lat, lat, latitude · Longitud: coord_lon, lng, longitude
      Nivel: Nivel, barrier_level, level
    Portal es solo el número de portal; coord_lat/coord_lon pueden omitirse si hay Portal.
    """
    if 'file' not in request.files:
        return jsonify({'error': 'No se recibió ningún archivo'}), 400

    archivo = request.files['file']
    if not archivo.filename.lower().endswith('.csv'):
        return jsonify({'error': 'Formato no soportado. Usa .csv'}), 400

    try:
        contenido = archivo.read().decode('utf-8')

        # Detectar separador automáticamente
        muestra = contenido[:1024]
        try:
            separador = csv.Sniffer().sniff(muestra, delimiters=',;\t').delimiter
        except Exception:
            separador = ',' if ',' in muestra else ';'

        reader = csv.DictReader(io.StringIO(contenido), delimiter=separador)
        if not reader.fieldnames:
            return jsonify({'error': 'CSV vacío o formato inválido'}), 400

        fieldnames_lower = {f.lower().strip(): f for f in reader.fieldnames}

        def obtener_campo(row, posibles_nombres):
            for nombre_var in posibles_nombres:
                if nombre_var.lower() in fieldnames_lower:
                    campo_real = fieldnames_lower[nombre_var.lower()]
                    return (row.get(campo_real) or '').strip()
            return ''

        features       = []
        errores_portal = []
        filas_saltadas = 0

        for fila_num, row in enumerate(reader, start=2):
            try:
                # ── Nivel ───────────────────────────────────────────────
                nivel_str = obtener_campo(row, ['Nivel', 'barrier_level', 'level'])
                if nivel_str:
                    try:
                        nivel_int = int(float(nivel_str.replace(',', '.')))
                        if 1 <= nivel_int <= 4:
                            nivel = nivel_int
                        elif 0 <= nivel_int <= 100:   # probablemente porcentaje
                            nivel = max(1, min(4, round(nivel_int / 25))) if nivel_int > 0 else 1
                        else:
                            nivel = 2
                    except Exception:
                        nivel = 2
                else:
                    nivel = 2

                # ── ID (obligatorio) ────────────────────────────────────
                obs_id = obtener_campo(row, ['id', 'ID', 'obstacle_id'])
                if not obs_id:
                    filas_saltadas += 1
                    continue

                nombre_obs = obtener_campo(row, ['Nombre', 'name', 'Name']) or obs_id
                cruce      = obtener_campo(row, ['Cruce', 'crossing', 'is_crossing']) or 'No'
                calles     = obtener_campo(row, ['Calles', 'street', 'Street'])
                portal_raw = obtener_campo(row, ['Portal', 'portal_number', 'house_number'])

                coord_lat = None
                coord_lon = None

                # ── Portal → coordenadas ────────────────────────────────
                if portal_raw:
                    if not portal_raw.isdigit():
                        errores_portal.append(
                            f"Fila {fila_num}: Portal debe ser un número (valor='{portal_raw}')")
                    elif ';' in calles or cruce.lower() in ('sí', 'si', 'yes', 'true'):
                        errores_portal.append(
                            f"Fila {fila_num}: Portal ignorado — Calles tiene varios elementos o Cruce=Sí")
                    elif not calles:
                        errores_portal.append(
                            f"Fila {fila_num}: Portal='{portal_raw}' pero Calles está vacío")
                    elif state.portales_gdf is None:
                        errores_portal.append(
                            f"Fila {fila_num}: capa de portales no cargada")
                    else:
                        nombre_norm = _normalizar_nombre_via(calles)
                        df_p = state.portales_gdf[
                            state.portales_gdf['_nombre_norm'].str.contains(
                                nombre_norm, case=False, na=False, regex=False)
                        ]

                        if not df_p.empty:
                            mask_num = df_p['_numero_str'] == portal_raw
                            if not mask_num.any():
                                mask_num = df_p['_numero_str'].str.lstrip('0') == portal_raw.lstrip('0')
                            if mask_num.any():
                                df_p = df_p[mask_num]

                        if df_p.empty:
                            errores_portal.append(
                                f"Fila {fila_num}: '{calles} {portal_raw}' no encontrado en portales")
                        else:
                            hit       = df_p.iloc[0]
                            coord_lat = float(hit.geometry.y)
                            coord_lon = float(hit.geometry.x)
                            cruce     = 'No'
                            nombre_via_encontrada = (str(hit.get('tipo_vial', '')) + ' ' +
                                                     str(hit.get('nombre_via', ''))).strip()
                            if nombre_via_encontrada:
                                calles = nombre_via_encontrada

                # ── Coordenadas directas (fallback) ─────────────────────
                if coord_lat is None:
                    lat_str = obtener_campo(row, ['coord_lat', 'lat', 'latitude'])
                    lon_str = obtener_campo(row, ['coord_lon', 'lng', 'longitude', 'lon'])

                    if lat_str and lon_str:
                        try:
                            coord_lat = float(lat_str.replace(',', '.'))
                            coord_lon = float(lon_str.replace(',', '.'))
                            if not (-90 <= coord_lat <= 90 and -180 <= coord_lon <= 180):
                                filas_saltadas += 1
                                continue
                        except (ValueError, TypeError):
                            filas_saltadas += 1
                            continue
                    else:
                        filas_saltadas += 1
                        continue

                features.append({
                    'lat':    coord_lat,
                    'lon':    coord_lon,
                    'nivel':  nivel,
                    'id':     obs_id,
                    'Nombre': nombre_obs,
                    'Cruce':  cruce,
                    'Calles': calles,
                    'portal': portal_raw,
                })

            except Exception as e:
                log.warning("Importación CSV: fila %s omitida (%s)", fila_num, e)
                filas_saltadas += 1
                continue

        if not features:
            msg = f'No se pudieron leer obstáculos válidos del CSV (saltadas {filas_saltadas} filas)'
            if errores_portal:
                msg += '. Errores: ' + '; '.join(errores_portal[:3])
            return jsonify({'error': msg}), 400

        resp = {'obstaculos': features, 'total': len(features)}
        if errores_portal:
            resp['avisos'] = errores_portal
        if filas_saltadas > 0:
            resp['filas_saltadas'] = filas_saltadas
        return jsonify(resp)

    except Exception:
        log.exception('importar obstáculos CSV')
        return jsonify({'error': 'Error al procesar el CSV'}), 500