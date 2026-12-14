"""
puntos_bp.py
Blueprint de puntos de interés: capas cargadas desde ZIP (admin) y capa
'_manual' con POIs creados/importados por usuarios registrados.
Extraído de app.py como parte de la reorganización en blueprints (paso 5/9).
"""
import csv as csv_mod
import io
import json
import os
import shutil
import tempfile
import zipfile
from datetime import datetime

import geopandas as gpd
import pandas as pd
from flask import (Blueprint, Response, after_this_request, current_app,
                   jsonify, request, send_file)
from shapely.geometry import Point

import state
from auth_utils import _requiere_rol
from utils_geo import EPSG4326
from utils_zip import ZipInseguroError, _extraer_zip_seguro

import logging
log = logging.getLogger(__name__)

puntos_bp = Blueprint('puntos_bp', __name__)

_MANUAL_LAYER = '_manual'   # nombre reservado para POIs creados manualmente


def leer_puntos_zip(zip_path):
    """
    Extrae de forma segura un ZIP de shapefiles de puntos y devuelve
    (nuevo_dic, total_puntos). Lanza ZipInseguroError / BadZipFile si el ZIP
    no es válido. No toca el estado global: el llamador decide cómo aplicarlo.
    """
    extract_dir = tempfile.mkdtemp(prefix='puntos_')
    try:
        _extraer_zip_seguro(zip_path, extract_dir)
        shp_files = [os.path.join(r, f)
                     for r, _, fs in os.walk(extract_dir)
                     for f in fs if f.lower().endswith('.shp')]
        nuevo_dic, total = {}, 0
        for shp in shp_files:
            nombre = os.path.splitext(os.path.basename(shp))[0]
            try:
                gdf = EPSG4326(shp)
                gdf = gdf[gdf.geometry.geom_type == 'Point']
                if gdf.empty:
                    continue
                if 'tipo' in gdf.columns:
                    for tipo_val, subgdf in gdf.groupby('tipo'):
                        clave = str(tipo_val).strip() or nombre
                        nuevo_dic[clave] = subgdf.reset_index(drop=True)
                        total += len(subgdf)
                else:
                    nuevo_dic[nombre] = gdf
                    total += len(gdf)
            except Exception as e:
                log.warning("Error leyendo capa %s: %s", nombre, e)
        return nuevo_dic, total, len(shp_files)
    finally:
        shutil.rmtree(extract_dir, ignore_errors=True)


def _asegurar_capa_manual():
    """Crea la capa _manual en state.PuntosDinteres_dic si no existe."""
    if _MANUAL_LAYER not in state.PuntosDinteres_dic:
        state.PuntosDinteres_dic[_MANUAL_LAYER] = gpd.GeoDataFrame(
            columns=['geometry', 'nombre', 'tipo', 'poi_id',
                     'direccion', 'cp', 'pedania', 'telefono', 'email', 'url'],
            geometry='geometry',
            crs='EPSG:4326'
        )


# ==================== Capas desde ZIP ====================

@puntos_bp.route('/api/cargar-puntos-interes', methods=['POST'])
@_requiere_rol('admin')
def cargar_puntos_interes():
    if 'file' not in request.files or not request.files['file'].filename.lower().endswith('.zip'):
        return jsonify({'error': 'Se requiere un archivo .zip con shapefiles'}), 400

    try:
        zip_path = os.path.join(current_app.config['UPLOAD_FOLDER'], 'puntos.zip')
        request.files['file'].save(zip_path)

        try:
            nuevo_dic, total_puntos, n_shp = leer_puntos_zip(zip_path)
        except (ZipInseguroError, zipfile.BadZipFile) as e:
            return jsonify({'error': f'ZIP no válido o inseguro: {e}'}), 400

        if n_shp == 0:
            return jsonify({'error': 'No se encontraron .shp en el ZIP'}), 400
        if not nuevo_dic:
            return jsonify({'error': 'No se pudo cargar ninguna capa válida'}), 400

        with state._puntos_lock:
            state.PuntosDinteres_dic.clear()
            state.PuntosDinteres_dic.update(nuevo_dic)

        return jsonify({
            'mensaje':      f'{len(state.PuntosDinteres_dic)} capas cargadas',
            'capas':        list(state.PuntosDinteres_dic.keys()),
            'total_capas':  len(state.PuntosDinteres_dic),
            'total_puntos': total_puntos,
        })

    except Exception:
        log.exception('cargar puntos de interés')
        return jsonify({'error': 'Error interno'}), 500


@puntos_bp.route('/api/obtener-puntos-interes')
def obtener_puntos_interes():
    # Si el diccionario está vacío, intentar recarga desde disco antes de fallar
    if not state.PuntosDinteres_dic:
        puntos_path = os.path.join('static', 'data', 'PuntosDinteres.zip')
        try:                                   # fase 6b: el gpkg editado en /tabla, si existe
            import almacen_capas
            dic_tabla = almacen_capas.pois_por_tipo()
        except Exception:
            log.exception("No se pudo leer DB/capas/puntos_interes.gpkg")
            dic_tabla = None
        if dic_tabla:
            with state._puntos_lock:
                state.PuntosDinteres_dic.update(dic_tabla)
        elif os.path.exists(puntos_path):
            try:
                nuevo_dic, _, _ = leer_puntos_zip(puntos_path)
                if nuevo_dic:
                    with state._puntos_lock:
                        state.PuntosDinteres_dic.update(nuevo_dic)
                log.info("Puntos recargados automáticamente: %d capas", len(state.PuntosDinteres_dic))
            except Exception:
                log.exception("No se pudo recargar PuntosDinteres.zip")

    if not state.PuntosDinteres_dic:
        return jsonify({'error': 'No hay puntos cargados'}), 404
    try:
        features   = []
        capas_info = {}
        for nombre, gdf in state.PuntosDinteres_dic.items():
            gdf_copy = gdf.copy()
            for col in gdf_copy.columns:
                if col != 'geometry':
                    try: gdf_copy[col] = gdf_copy[col].astype(str)
                    except Exception: pass
            data = json.loads(gdf_copy.to_json())
            for feat in data['features']:
                feat['properties']['_capa'] = nombre
                features.append(feat)
            capas_info[nombre] = {'total': len(gdf)}
        result = {'type': 'FeatureCollection', 'features': features, 'capas': capas_info}
        return Response(json.dumps(result, ensure_ascii=False),
                        mimetype='application/json; charset=utf-8')
    except Exception:
        log.exception('obtener puntos de interés')
        return jsonify({'error': 'Error interno'}), 500


@puntos_bp.route('/api/eliminar-puntos-interes', methods=['POST'])
@_requiere_rol('admin')
def eliminar_puntos_interes():
    with state._puntos_lock:
        state.PuntosDinteres_dic.clear()
    return jsonify({'mensaje': 'Puntos eliminados'})


# ==================== Capa _manual ====================

@puntos_bp.route('/api/añadir-poi', methods=['POST'])
@_requiere_rol('registrado', 'admin')
def añadir_poi():
    """
    Añade un punto a la capa _manual.
    Body JSON: { lat, lon, nombre, tipo, poi_id?, direccion?, cp?, pedania?, telefono?, email?, url? }
    """
    data = request.get_json(force=True, silent=True) or {}

    try:
        lat = float(data['lat'])
        lon = float(data['lon'])
    except (KeyError, TypeError, ValueError):
        return jsonify({'error': 'Faltan o son inválidos lat/lon'}), 400

    nombre = str(data.get('nombre', '')).strip() or 'POI sin nombre'
    tipo   = str(data.get('tipo',   '')).strip()
    poi_id = str(data.get('poi_id', '')).strip() or None

    campos_opcionales = ('direccion', 'cp', 'pedania', 'telefono', 'email', 'url')
    extra = {c: str(data.get(c, '') or '').strip() for c in campos_opcionales}

    with state._pois_shp_lock:
        _asegurar_capa_manual()
        capa = state.PuntosDinteres_dic[_MANUAL_LAYER]

        if poi_id and 'poi_id' in capa.columns and poi_id in capa['poi_id'].values:
            return jsonify({'error': f'El ID "{poi_id}" ya existe en la capa manual'}), 409

        fila = {'geometry': Point(lon, lat), 'nombre': nombre, 'tipo': tipo, 'poi_id': poi_id}
        fila.update(extra)

        nueva_fila = gpd.GeoDataFrame([fila], crs='EPSG:4326')
        for col in nueva_fila.columns:
            if col not in capa.columns:
                capa[col] = None
        for col in capa.columns:
            if col not in nueva_fila.columns:
                nueva_fila[col] = None

        state.PuntosDinteres_dic[_MANUAL_LAYER] = gpd.GeoDataFrame(
            pd.concat([capa, nueva_fila], ignore_index=True), crs='EPSG:4326'
        )
        total = len(state.PuntosDinteres_dic[_MANUAL_LAYER])

    return jsonify({'mensaje': 'POI añadido', 'total_manual': total})


@puntos_bp.route('/api/eliminar-poi', methods=['POST'])
@_requiere_rol('registrado', 'admin')
def eliminar_poi():
    """Elimina un POI de la capa _manual por poi_id o índice. Body: { poi_id } o { idx }"""
    data = request.get_json(force=True, silent=True) or {}

    with state._pois_shp_lock:
        if _MANUAL_LAYER not in state.PuntosDinteres_dic:
            return jsonify({'error': 'No hay POIs manuales'}), 404

        capa = state.PuntosDinteres_dic[_MANUAL_LAYER]

        if 'poi_id' in data and data['poi_id'] is not None:
            mascara = capa['poi_id'] == str(data['poi_id'])
            if not mascara.any():
                return jsonify({'error': f'POI con id "{data["poi_id"]}" no encontrado'}), 404
            capa = capa[~mascara].reset_index(drop=True)
        elif 'idx' in data:
            idx = int(data['idx'])
            if idx < 0 or idx >= len(capa):
                return jsonify({'error': 'Índice fuera de rango'}), 400
            capa = capa.drop(index=idx).reset_index(drop=True)
        else:
            return jsonify({'error': 'Se requiere poi_id o idx'}), 400

        state.PuntosDinteres_dic[_MANUAL_LAYER] = capa
        return jsonify({'mensaje': 'POI eliminado', 'total_manual': len(capa)})


@puntos_bp.route('/api/importar-pois', methods=['POST'])
@_requiere_rol('registrado', 'admin')
def importar_pois():
    """Importa POIs desde .gpkg / .geojson / .shp / .zip / .csv y los AÑADE a la capa _manual."""
    if 'file' not in request.files:
        return jsonify({'error': 'No se recibió ningún archivo'}), 400

    archivo = request.files['file']
    nombre  = archivo.filename.lower()

    tmp_dir = tempfile.mkdtemp(prefix='poi_import_')
    try:
        if nombre.endswith('.csv'):
            contenido = archivo.read().decode('utf-8-sig', errors='replace')
            df = pd.read_csv(io.StringIO(contenido))
            df.columns = [c.strip().lower() for c in df.columns]
            lat_col = next((c for c in df.columns if c in ('lat', 'latitud', 'latitude', 'coord_lat')), None)
            lon_col = next((c for c in df.columns if c in ('lon', 'lng', 'longitud', 'longitude', 'coord_lon')), None)
            if not lat_col or not lon_col:
                return jsonify({'error': 'El CSV debe tener columnas de latitud y longitud'}), 400
            df = df.dropna(subset=[lat_col, lon_col])
            geometrias = [Point(row[lon_col], row[lat_col]) for _, row in df.iterrows()]
            gdf = gpd.GeoDataFrame(df, geometry=geometrias, crs='EPSG:4326')
        else:
            if nombre.endswith('.zip'):
                zip_path = os.path.join(tmp_dir, archivo.filename)
                archivo.save(zip_path)
                try:
                    _extraer_zip_seguro(zip_path, tmp_dir)
                except (ZipInseguroError, zipfile.BadZipFile) as e:
                    return jsonify({'error': f'ZIP no válido o inseguro: {e}'}), 400
                ruta = next((os.path.join(r, f)
                             for r, _, fs in os.walk(tmp_dir)
                             for f in fs if f.lower().endswith('.shp')), None)
                if not ruta:
                    return jsonify({'error': 'No se encontró .shp dentro del ZIP'}), 400
            else:
                ruta = os.path.join(tmp_dir, archivo.filename)
                archivo.save(ruta)

            gdf = gpd.read_file(ruta)
            if gdf.crs is None:
                gdf = gdf.set_crs('EPSG:4326')
            elif gdf.crs.to_epsg() != 4326:
                gdf = gdf.to_crs('EPSG:4326')

        gdf = gdf[gdf.geometry.geom_type == 'Point'].reset_index(drop=True)
        if gdf.empty:
            return jsonify({'error': 'El archivo no contiene puntos válidos'}), 400

        cols = [c.lower() for c in gdf.columns]
        def _col(opciones):
            for op in opciones:
                if op in cols:
                    return gdf.columns[cols.index(op)]
            return None

        nom_col  = _col(['nombre', 'name', 'denominaci', 'dencorta'])
        tipo_col = _col(['tipo', 'amenity', 'type', 'building', 'tipo_centr'])
        id_col   = _col(['poi_id', 'id', 'fid'])

        with state._pois_shp_lock:
            _asegurar_capa_manual()

            nuevas_filas = []
            for _, row in gdf.iterrows():
                nuevas_filas.append({
                    'geometry': row.geometry,
                    'nombre':   str(row[nom_col]).strip()  if nom_col  else '',
                    'tipo':     str(row[tipo_col]).strip() if tipo_col else '',
                    'poi_id':   str(row[id_col]).strip()   if id_col   else None,
                })

            nueva_gdf = gpd.GeoDataFrame(nuevas_filas, crs='EPSG:4326')
            state.PuntosDinteres_dic[_MANUAL_LAYER] = gpd.GeoDataFrame(
                pd.concat([state.PuntosDinteres_dic[_MANUAL_LAYER], nueva_gdf], ignore_index=True),
                crs='EPSG:4326'
            )
            total = len(state.PuntosDinteres_dic[_MANUAL_LAYER])

        return jsonify({'mensaje': f'{len(nuevas_filas)} POI(s) importados',
                        'total_manual': total, 'importados': len(nuevas_filas)})

    except Exception:
        log.exception('importar POIs')
        return jsonify({'error': 'Error interno'}), 500
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@puntos_bp.route('/api/exportar-pois', methods=['POST'])
@_requiere_rol('registrado', 'admin')
def exportar_pois():
    """Exporta la capa _manual como .gpkg, .shp (zip) o .csv. Body: { formato }"""
    with state._pois_shp_lock:
        if _MANUAL_LAYER not in state.PuntosDinteres_dic or state.PuntosDinteres_dic[_MANUAL_LAYER].empty:
            return jsonify({'error': 'No hay POIs manuales que exportar'}), 400
        capa = state.PuntosDinteres_dic[_MANUAL_LAYER].copy()

    data    = request.get_json(force=True, silent=True) or {}
    formato = data.get('formato', 'gpkg').lower()

    fecha   = datetime.now().strftime('%Y%m%d_%H%M%S')
    tmp_dir = tempfile.mkdtemp(prefix='poi_export_')

    @after_this_request
    def _limpiar_temporal_pois(response):
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return response

    try:
        if formato == 'csv':
            rows = []
            for _, row in capa.iterrows():
                rows.append({
                    'poi_id': row.get('poi_id', ''),
                    'nombre': row.get('nombre', ''),
                    'tipo':   row.get('tipo', ''),
                    'lat':    row.geometry.y,
                    'lon':    row.geometry.x,
                })
            buf = io.StringIO()
            writer = csv_mod.DictWriter(buf, fieldnames=['poi_id', 'nombre', 'tipo', 'lat', 'lon'])
            writer.writeheader()
            writer.writerows(rows)
            return Response(
                buf.getvalue().encode('utf-8-sig'),
                mimetype='text/csv; charset=utf-8',
                headers={'Content-Disposition': f'attachment; filename=pois_{fecha}.csv'}
            )

        if formato == 'shp':
            shp_path = os.path.join(tmp_dir, 'pois.shp')
            capa.to_file(shp_path, driver='ESRI Shapefile')
            zip_path = os.path.join(tmp_dir, 'pois_shapefile.zip')
            with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
                for root, _, files in os.walk(tmp_dir):
                    for filename in files:
                        if filename.lower().endswith(('.shp', '.shx', '.dbf', '.prj', '.cpg')):
                            zf.write(os.path.join(root, filename), arcname=filename)
            return send_file(zip_path, mimetype='application/zip',
                             as_attachment=True, download_name=f'pois_{fecha}.zip')

        gpkg_path = os.path.join(tmp_dir, 'pois.gpkg')
        capa.to_file(gpkg_path, driver='GPKG', layer='pois')
        return send_file(gpkg_path, mimetype='application/geopackage+sqlite3',
                         as_attachment=True, download_name=f'pois_{fecha}.gpkg')

    except Exception:
        log.exception('exportar POIs')
        return jsonify({'error': 'Error interno'}), 500


@puntos_bp.route('/api/limpiar-pois-manuales', methods=['POST'])
@_requiere_rol('registrado', 'admin')
def limpiar_pois_manuales():
    """Vacía solo la capa _manual, dejando las capas del ZIP intactas."""
    with state._pois_shp_lock:
        if _MANUAL_LAYER in state.PuntosDinteres_dic:
            state.PuntosDinteres_dic[_MANUAL_LAYER] = gpd.GeoDataFrame(
                columns=['geometry', 'nombre', 'tipo', 'poi_id'],
                geometry='geometry',
                crs='EPSG:4326'
            )
        return jsonify({'mensaje': 'POIs manuales eliminados'})