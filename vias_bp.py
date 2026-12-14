"""
vias_bp.py
Blueprint de gestión de la capa de vías: carga desde archivo, recorte por
polígono, eliminación (con restauración de la capa por defecto), y lectura
del GeoJSON actual. También expone _cargar_vias_defecto(), usada por
capasDarranque() en app.py al arrancar el servidor.
Extraído de app.py como parte de la reorganización en blueprints (paso 4/9).
"""
import os
import shutil
import tempfile
import zipfile

from flask import Blueprint, jsonify, request

import state
from auth_utils import _requiere_rol
from utils_geo import EPSG4326, normalizar_lanes, normalizar_maxspeed, gdf_json
from utils_zip import ZipInseguroError, _extraer_zip_seguro
from routing_core import crear_grafo

import logging
log = logging.getLogger(__name__)

vias_bp = Blueprint('vias_bp', __name__)


def _resolver_ruta_vias_defecto():
    """
    Devuelve la ruta al archivo de vías por defecto:
      static/data/Vias_PuertoLumbreras.zip  (shapefile comprimido, ya recortado)
    Devuelve (ruta, etiqueta) o (None, None) si no existe.
    """
    zip_path = os.path.join('static', 'data', 'Vías_PuertoLumbreras.zip')
    if os.path.exists(zip_path):
        return zip_path, 'Vías_PuertoLumbreras.zip'
    return None, None


def _cargar_vias_defecto():
    """
    Carga la capa de vías por defecto (ya recortada al perímetro de
    Puerto Lumbreras) y normaliza sus atributos.
    Devuelve (gdf, grafo) o lanza excepción si no hay fuente disponible.
    """
    # Fase 6b: si /tabla ya creó DB/capas/vias.gpkg (la capa que edita el admin), la
    # red sale de ahí; si no existe o no se puede leer, del zip como siempre.
    gdf = None
    try:
        import almacen_capas
        gdf = almacen_capas.vias_para_grafo()
        etiqueta = 'DB/capas/vias.gpkg'
    except Exception:
        log.exception("No se pudo leer DB/capas/vias.gpkg: se usa el zip de static/data")
        gdf = None
    if gdf is None:
        ruta, etiqueta = _resolver_ruta_vias_defecto()
        if ruta is None:
            raise FileNotFoundError("No se encontró ninguna capa de vías por defecto.")
        gdf = EPSG4326(ruta)
    gdf['lanes']    = gdf['lanes'].apply(normalizar_lanes)       if 'lanes'    in gdf.columns else 1
    gdf['maxspeed'] = gdf['maxspeed'].apply(normalizar_maxspeed) if 'maxspeed' in gdf.columns else 50

    grafo = crear_grafo(gdf)
    log.info("Vías cargadas desde '%s': %d | Grafo: %d nodos", etiqueta, len(gdf), grafo.number_of_nodes())
    return gdf, grafo


@vias_bp.route('/api/cargar-vias', methods=['POST'])
@_requiere_rol('admin')
def cargar_vias():
    if 'file' not in request.files or request.files['file'].filename == '':
        return jsonify({'error': 'No se envió ningún archivo'}), 400

    tmp_dir = None
    try:
        file    = request.files['file']
        fname   = file.filename.lower()
        tmp_dir = tempfile.mkdtemp(prefix='vias_')

        if fname.endswith('.shp'):
            return jsonify({'error': 'Sube el shapefile comprimido en .zip (con .shp, .dbf, .shx y .prj juntos)'}), 400
        elif fname.endswith(('.geojson', '.json')):
            filepath = os.path.join(tmp_dir, 'vias.geojson')
            file.save(filepath)
        elif fname.endswith('.zip'):
            zip_path = os.path.join(tmp_dir, 'vias.zip')
            file.save(zip_path)
            extract_dir = os.path.join(tmp_dir, 'extract')
            try:
                _extraer_zip_seguro(zip_path, extract_dir)
            except (ZipInseguroError, zipfile.BadZipFile) as e:
                return jsonify({'error': f'ZIP no válido o inseguro: {e}'}), 400
            shp = next((os.path.join(r, f)
                        for r, _, fs in os.walk(extract_dir)
                        for f in fs if f.lower().endswith('.shp')), None)
            if not shp:
                return jsonify({'error': 'No se encontró .shp en el ZIP'}), 400
            filepath = shp
        else:
            return jsonify({'error': 'Formato no soportado. Use .geojson, .shp o .zip'}), 400

        gdf = EPSG4326(filepath)

        b = gdf.total_bounds
        if not (-180 <= b[0] <= 180 and -180 <= b[2] <= 180 and -90 <= b[1] <= 90 and -90 <= b[3] <= 90):
            return jsonify({'error': 'Coordenadas fuera de rango EPSG:4326'}), 400

        gdf['lanes']    = gdf['lanes'].apply(normalizar_lanes)       if 'lanes'    in gdf.columns else 1
        gdf['maxspeed'] = gdf['maxspeed'].apply(normalizar_maxspeed) if 'maxspeed' in gdf.columns else 50

        nuevo_grafo = crear_grafo(gdf)

        with state._vias_lock:
            state.vias_gdf   = gdf
            state.grafo_vias = nuevo_grafo
            state.vias_es_personalizada = True

        log.info("Vías: %d | Grafo: %d nodos, %d aristas", len(gdf),
         state.grafo_vias.number_of_nodes(), state.grafo_vias.number_of_edges())

        return jsonify({
            'mensaje':       f'{len(gdf)} vías cargadas',
            'total_vias':    len(gdf),
            'nodos_grafo':   state.grafo_vias.number_of_nodes(),
            'aristas_grafo': state.grafo_vias.number_of_edges(),
            'columnas':      list(gdf.columns),
            'bounds':        b.tolist(),
            'crs':           str(gdf.crs),
            'vias_personalizadas': True,
        })

    except Exception:
        log.exception('cargar vías')
        return jsonify({'error': 'Error interno'}), 500
    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)


@vias_bp.route('/api/obtener-vias')
def obtener_vias():
    if state.vias_gdf is None:
        return jsonify({'error': 'No hay vías cargadas'}), 404
    try:
        return gdf_json(state.vias_gdf)
    except Exception:
        log.exception('obtener vías')
        return jsonify({'error': 'Error interno'}), 500


@vias_bp.route('/api/eliminar-vias', methods=['POST'])
@_requiere_rol('admin')
def eliminar_vias():
    try:
        gdf_defecto, grafo_defecto = _cargar_vias_defecto()
        with state._vias_lock:
            state.vias_gdf, state.grafo_vias = gdf_defecto, grafo_defecto
            state.vias_es_personalizada = False
        log.info("eliminar-vias: capa por defecto restaurada (%d vías)", len(state.vias_gdf))
        return jsonify({
            'mensaje':            'Capa eliminada — vías por defecto restauradas',
            'osm_restaurada':     True,
            'vias_personalizadas': False,
            'total_vias':         len(state.vias_gdf),
            'nodos_grafo':        state.grafo_vias.number_of_nodes(),
        })
    except Exception:
        log.exception("eliminar-vias: no se pudo restaurar la capa por defecto")

    return jsonify({'mensaje': 'No se pudo restaurar la capa por defecto; se mantiene la actual', 'osm_restaurada': False})


@vias_bp.route('/api/recortar-capa', methods=['POST'])
@_requiere_rol('admin')
def recortar_capa():
    if state.vias_gdf is None:
        return jsonify({'error': 'No hay vías cargadas'}), 404
    if 'file' not in request.files:
        return jsonify({'error': 'Falta el archivo polígono'}), 400

    tmp_dir = None
    try:
        file    = request.files['file']
        fname   = file.filename.lower()
        tmp_dir = tempfile.mkdtemp(prefix='clip_')

        if fname.endswith('.zip'):
            zip_path = os.path.join(tmp_dir, 'clip.zip')
            file.save(zip_path)
            extract_dir = os.path.join(tmp_dir, 'extract')
            try:
                _extraer_zip_seguro(zip_path, extract_dir)
            except (ZipInseguroError, zipfile.BadZipFile) as e:
                return jsonify({'error': f'ZIP no válido o inseguro: {e}'}), 400
            shp = next((os.path.join(r, f)
                        for r, _, fs in os.walk(extract_dir)
                        for f in fs if f.lower().endswith('.shp')), None)
            if not shp:
                return jsonify({'error': 'No se encontró .shp en el ZIP'}), 400
            clip_path = shp
        elif fname.endswith(('.geojson', '.json')):
            clip_path = os.path.join(tmp_dir, 'clip.geojson')
            file.save(clip_path)
        else:
            return jsonify({'error': 'Formato no soportado (.geojson o .zip)'}), 400

        clip_gdf  = EPSG4326(clip_path)
        poligono = clip_gdf.unary_union

        vias_actual = state.vias_gdf
        nuevo_gdf   = vias_actual[vias_actual.intersects(poligono)].reset_index(drop=True)
        if nuevo_gdf.empty:
            return jsonify({'error': 'El polígono no intersecta ninguna vía'}), 400

        nuevo_grafo = crear_grafo(nuevo_gdf)
        with state._vias_lock:
            antes            = len(state.vias_gdf)
            state.vias_gdf   = nuevo_gdf
            state.grafo_vias = nuevo_grafo

        return jsonify({
            'mensaje':       f'Vías recortadas: {len(state.vias_gdf)} de {antes}',
            'total_antes':   antes,
            'total_despues': len(state.vias_gdf),
            'eliminados':    antes - len(state.vias_gdf),
            'nodos_grafo':   state.grafo_vias.number_of_nodes(),
            'aristas_grafo': state.grafo_vias.number_of_edges(),
            'bounds':        state.vias_gdf.total_bounds.tolist(),
        })

    except Exception:
        log.exception('recortar capa')
        return jsonify({'error': 'Error interno'}), 500
    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)