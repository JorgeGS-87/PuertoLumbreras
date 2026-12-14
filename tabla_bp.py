"""
tabla_bp.py
API de /tabla: consulta y exportar (fase 6a). Lectura para todos los roles,
cada uno con las capas que puede ver (capas_tabla.capas_para); la edición, la
importación y los procesos (fase 6b, solo admin) están en tabla_admin_bp.py.

  GET  /api/tabla/capas               capas visibles para el rol (nombre, nº, campos, SRC)
  GET  /api/tabla/capas/<id>          GeoJSON en EPSG:4258 (id de cada objeto = fid)
  POST /api/tabla/seleccionar         expresión o localización + modo → fids
  POST /api/tabla/exportar            formato + alcance (todo / filtrado / selección)

Las expresiones las interpreta expresiones.py (sin eval ni SQL).
"""
import json
import math
import os
import re
import shutil
import tempfile
from datetime import datetime

import geopandas as gpd
import shapely
from shapely.geometry import mapping
from flask import Blueprint, Response, after_this_request, jsonify, request, send_file, session

import almacen_capas
import capas_tabla
import exportar_tabla
from expresiones import ErrorExpresion, evaluar

import logging
log = logging.getLogger(__name__)

tabla_bp = Blueprint('tabla_bp', __name__)

SRC_METRICO = 'EPSG:25830'
MAX_DISTANCIA_M = 5000
MAX_FIDS = 100000
MODOS = ('nueva', 'anadir', 'quitar', 'dentro')
RELACIONES = {'distancia': None, 'intersecan': 'intersects', 'dentro': 'within',
              'contienen': 'contains', 'tocan': 'touches'}
_RE_CAPA = re.compile(r'^[a-z0-9_]{1,40}$')
# Nombre de la tabla en el GeoPackage (ASCII, como espera QGIS)
TABLAS_GPKG = {'vias': 'vias', 'pois': 'puntos_interes', 'obstaculos': 'obstaculos_compartidos',
               'mis_obstaculos': 'mis_obstaculos', 'eventos': 'eventos'}


def _rol():
    if not session.get('autenticado'):
        return None
    rol = session.get('rol')
    return rol if rol in ('invitado', 'registrado', 'admin') else None


def _cargar(capa_id):
    if not isinstance(capa_id, str) or not _RE_CAPA.match(capa_id):
        raise capas_tabla.CapaNoDisponible('La capa no existe', 404)
    return capas_tabla.cargar(capa_id, _rol(), session.get('usuario'))


def _error_capa(e):
    return jsonify({'error': str(e)}), e.estado


def _fids(valor, nombre='fids'):
    if valor is None:
        return []
    if not isinstance(valor, list) or len(valor) > MAX_FIDS:
        raise ValueError(f'{nombre} debe ser una lista de enteros')
    out = []
    for v in valor:
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError(f'{nombre} debe ser una lista de enteros')
        out.append(v)
    return out


def _json_valor(v):
    if v is None:
        return None
    if isinstance(v, float):
        return None if (math.isnan(v) or math.isinf(v)) else v
    if hasattr(v, 'item'):                       # tipos de numpy
        return _json_valor(v.item())
    if isinstance(v, (datetime,)):
        return v.isoformat()
    if isinstance(v, str) and v.strip().lower() in ('none', 'nan'):
        return None
    return v


# ── Capas ────────────────────────────────────────────────────────────────────

@tabla_bp.route('/api/tabla/capas')
def listar_capas():
    rol = _rol()
    salida = []
    for capa_id in capas_tabla.capas_para(rol):
        try:
            gdf = capas_tabla.cargar(capa_id, rol, session.get('usuario'))
        except Exception:
            log.exception('cargar capa %s', capa_id)
            continue
        salida.append(capas_tabla.describir(capa_id, gdf, rol))
    return jsonify({'capas': salida, 'rol': rol or 'invitado', 'editable': rol == 'admin', 'src': capas_tabla.SRC})


@tabla_bp.route('/api/tabla/capas/<capa_id>')
def datos_capa(capa_id):
    try:
        gdf = _cargar(capa_id)
    except capas_tabla.CapaNoDisponible as e:
        return _error_capa(e)
    columnas = [c for c in gdf.columns if c != 'geometry']
    geoms = shapely.set_precision(gdf.geometry.to_numpy(), 1e-7, mode='pointwise')    # ~1 cm, sin reordenar
    features = []
    for fila, geom in zip(gdf[columnas].itertuples(index=False, name=None), geoms):
        props = {c: _json_valor(v) for c, v in zip(columnas, fila)}
        features.append({'type': 'Feature', 'id': props['fid'], 'properties': props,
                         'geometry': mapping(geom) if geom is not None else None})
    cuerpo = {'type': 'FeatureCollection', 'features': features,
              'capa': capas_tabla.describir(capa_id, gdf, _rol())}
    return Response(json.dumps(cuerpo, ensure_ascii=False, separators=(',', ':')),
                    mimetype='application/json; charset=utf-8')


# ── Selección (expresión o localización) ────────────────────────────────────

def _combinar(modo, actual, nuevos):
    if modo == 'nueva':
        return nuevos
    if modo == 'anadir':
        return actual | nuevos
    if modo == 'quitar':
        return actual - nuevos
    return actual & nuevos


def _por_localizacion(gdf, data):
    ref_id = data.get('capa_ref')
    try:
        ref = _cargar(ref_id)
    except capas_tabla.CapaNoDisponible as e:
        raise ValueError(f'Capa de comparación: {e}')
    ref_fids = _fids(data.get('fids_ref'), 'fids_ref')
    if ref_fids:
        ref = ref[ref['fid'].isin(ref_fids)]
    relacion = data.get('relacion')
    if relacion not in RELACIONES:
        raise ValueError('Relación no válida')
    if ref.empty or gdf.empty:
        return set()
    if relacion == 'distancia':
        try:
            d = float(data.get('distancia'))
        except (TypeError, ValueError):
            raise ValueError('Escribe la distancia en metros')
        if not (math.isfinite(d) and 0 <= d <= MAX_DISTANCIA_M):
            raise ValueError(f'La distancia debe estar entre 0 y {MAX_DISTANCIA_M} m')
        union = ref.to_crs(SRC_METRICO).geometry.unary_union
        dist = gdf.to_crs(SRC_METRICO).geometry.distance(union)
        return set(gdf.loc[dist <= d, 'fid'].astype(int))
    unidos = gpd.sjoin(gdf[['fid', 'geometry']], ref[['geometry']], how='inner', predicate=RELACIONES[relacion])
    return set(unidos['fid'].astype(int))


@tabla_bp.route('/api/tabla/seleccionar', methods=['POST'])
def seleccionar():
    """{capa, tipo: 'expresion'|'localizacion', expresion | capa_ref+relacion+distancia
    (+fids_ref), modo: nueva|anadir|quitar|dentro, actual: [fids]} → {fids, n}.
    El filtro avanzado de la tabla usa este mismo endpoint (modo nueva)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Datos no válidos'}), 400
    try:
        gdf = _cargar(data.get('capa'))
    except capas_tabla.CapaNoDisponible as e:
        return _error_capa(e)
    modo = data.get('modo', 'nueva')
    if modo not in MODOS:
        return jsonify({'error': 'Modo no válido'}), 400
    try:
        actual = set(_fids(data.get('actual'), 'actual'))
        if data.get('tipo') == 'expresion':
            mascara = evaluar(data.get('expresion'), gdf)
            nuevos = set(gdf.loc[mascara.values, 'fid'].astype(int))
        elif data.get('tipo') == 'localizacion':
            nuevos = _por_localizacion(gdf, data)
        else:
            return jsonify({'error': 'Tipo de selección no válido'}), 400
    except ErrorExpresion as e:
        return jsonify(e.como_dict()), 400
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    resultado = sorted(_combinar(modo, actual, nuevos))
    return jsonify({'fids': resultado, 'n': len(resultado), 'coinciden': len(nuevos)})


# ── Exportar ─────────────────────────────────────────────────────────────────

def _filtrar(gdf, filtro):
    """Filtro de la tabla: {modo: todos|sel|vis|exp, fids, bbox [x0,y0,x1,y1], expresion}."""
    if not isinstance(filtro, dict):
        raise ValueError('Filtro no válido')
    modo = filtro.get('modo', 'todos')
    if modo == 'todos':
        return gdf, 'todos los objetos'
    if modo == 'sel':
        fids = _fids(filtro.get('fids'))
        return gdf[gdf['fid'].isin(fids)], f'{len(fids)} objeto(s) seleccionado(s)'
    if modo == 'vis':
        bbox = filtro.get('bbox')
        if (not isinstance(bbox, list) or len(bbox) != 4
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in bbox)):
            raise ValueError('Recuadro del mapa no válido')
        x0, y0, x1, y1 = bbox
        return gdf[gdf.intersects(shapely.box(x0, y0, x1, y1))], 'objetos visibles en el mapa'
    if modo == 'exp':
        expresion = filtro.get('expresion')
        mascara = evaluar(expresion, gdf)
        return gdf[mascara.values], f'filtro: {expresion}'
    raise ValueError('Filtro no válido')


def tabla_gpkg(capa_id):
    """Nombre de la tabla en el GeoPackage: fijo para las capas del sistema y, para
    las de usuario, su nombre en ASCII con el id (único en cada exportación)."""
    if capa_id in TABLAS_GPKG:
        return TABLAS_GPKG[capa_id]
    return f'{exportar_tabla.nombre_ascii(capas_tabla.info(capa_id)["nombre"])}_{capa_id}'


def _capa_export(capa_id, gdf, nota, visible=True):
    info = capas_tabla.info(capa_id)
    meta = almacen_capas.meta(capa_id) if (capa_id in capas_tabla.EDITABLES_BASE or almacen_capas.es_usuario(capa_id)) else {}
    return {'tabla': tabla_gpkg(capa_id), 'nombre': info['nombre'], 'gdf': gdf, 'geom': info['geom'],
            'tipo_estilo': capa_id, 'visible': visible, 'src': capas_tabla.src_almacen(capa_id),
            'qml': meta.get('qml'), 'color': info['color'] if almacen_capas.es_usuario(capa_id) else None,
            'metadatos': capas_tabla.metadatos(capa_id, f'Exportado desde GeoRuta ({nota}).')}


@tabla_bp.route('/api/tabla/exportar', methods=['POST'])
def exportar():
    """{capa, formato, alcance: todo|filtrado|seleccion, filtro (para filtrado),
    fids (para seleccion), otras: [ids] (solo formato proyecto: capas a añadir completas),
    nombre_archivo (solo proyecto: el proyecto incrustado apunta a ese nombre)}"""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Datos no válidos'}), 400
    formato = data.get('formato')
    if formato not in exportar_tabla.FORMATOS:
        return jsonify({'error': 'Formato no válido'}), 400
    capa_id = data.get('capa')
    try:
        gdf = _cargar(capa_id)
        alcance = data.get('alcance', 'todo')
        if alcance == 'todo':
            nota = 'todos los objetos'
        elif alcance == 'filtrado':
            gdf, nota = _filtrar(gdf, data.get('filtro') or {})
        elif alcance == 'seleccion':
            fids = _fids(data.get('fids'))
            if not fids:
                return jsonify({'error': 'No hay objetos seleccionados'}), 400
            gdf, nota = gdf[gdf['fid'].isin(fids)], f'{len(fids)} objeto(s) seleccionado(s)'
        else:
            return jsonify({'error': 'Alcance no válido'}), 400
        otras = []
        archivo_proyecto = None
        if formato == 'proyecto':
            if data.get('nombre_archivo') not in (None, ''):
                archivo_proyecto = exportar_tabla.validar_nombre_archivo(data.get('nombre_archivo'))
            ids = data.get('otras') or []
            if not isinstance(ids, list) or len(ids) > len(capas_tabla.ids_capas()):
                return jsonify({'error': 'Lista de capas no válida'}), 400
            for otra in ids:
                if otra == capa_id:
                    continue
                try:
                    otras.append((otra, _cargar(otra)))
                except capas_tabla.CapaNoDisponible:
                    continue                  # una capa que el rol no ve no se exporta
    except capas_tabla.CapaNoDisponible as e:
        return _error_capa(e)
    except ErrorExpresion as e:
        return jsonify(e.como_dict()), 400
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    info = capas_tabla.info(capa_id)
    src = capas_tabla.src_almacen(capa_id)
    sello = datetime.now().strftime('%Y%m%d_%H%M')
    base = exportar_tabla.nombre_seguro(f'georuta_{tabla_gpkg(capa_id)}_{sello}')
    mimetype, ext = exportar_tabla.FORMATOS[formato]
    carpeta = tempfile.mkdtemp(prefix='tabla_exp_')

    @after_this_request
    def _limpiar(respuesta):
        shutil.rmtree(carpeta, ignore_errors=True)
        return respuesta

    avisos = []
    try:
        if formato == 'proyecto':
            # El nombre elegido (o el de siempre) es el que lleva el proyecto incrustado:
            # se escribe con un nombre interno y se descarga con ese
            archivo = archivo_proyecto or f'georuta_proyecto_{sello}{ext}'
            base = archivo[:-len(ext)]
            ruta = os.path.join(carpeta, 'proyecto' + ext)
            capas = [_capa_export(capa_id, gdf, nota)]
            capas += [_capa_export(o, g, 'todos los objetos') for o, g in otras]
            exportar_tabla.escribir_gpkg(ruta, capas, proyecto={
                'nombre': 'GeoRuta', 'titulo': 'GeoRuta · Puerto Lumbreras', 'archivo': archivo})
        elif formato == 'gpkg':
            ruta = os.path.join(carpeta, base + ext)
            exportar_tabla.escribir_gpkg(ruta, [_capa_export(capa_id, gdf, nota)])
        elif formato == 'geojson':
            ruta = os.path.join(carpeta, base + ext)
            exportar_tabla.escribir_geojson(ruta, gdf)
        elif formato == 'shp':
            ruta = os.path.join(carpeta, base + ext)
            sub = os.path.join(carpeta, 'shp')
            os.makedirs(sub)
            renombrados = exportar_tabla.escribir_shp_zip(ruta, gdf, tabla_gpkg(capa_id), sub, src)
            if renombrados:
                avisos.append('Campos recortados a 10 caracteres: ' + ', '.join(renombrados))
        elif formato == 'kml':
            ruta = os.path.join(carpeta, base + ext)
            exportar_tabla.escribir_kml(ruta, gdf, info['nombre'])
        else:
            ruta = os.path.join(carpeta, base + ext)
            exportar_tabla.escribir_csv(ruta, gdf)
    except Exception:
        log.exception('exportar %s %s', capa_id, formato)
        return jsonify({'error': 'No se pudo generar el archivo'}), 500

    log.info('Exportar %s (%s, %s, %d objetos) por %s', capa_id, formato, nota, len(gdf),
             session.get('usuario', 'anónimo'))
    respuesta = send_file(ruta, mimetype=mimetype, as_attachment=True, download_name=base + ext)
    respuesta.headers['X-GeoRuta-Objetos'] = str(len(gdf))
    if avisos:
        # Cabecera ASCII: el aviso va codificado como JSON con escapes \u
        respuesta.headers['X-GeoRuta-Avisos'] = json.dumps(avisos)
    return respuesta
