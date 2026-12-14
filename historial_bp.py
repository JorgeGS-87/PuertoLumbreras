"""
historial_bp.py
Blueprint del historial de rutas por usuario y de la persistencia de la
sesión privada de obstáculos.
Extraído de app.py como parte de la reorganización en blueprints (paso 7/9).
"""
import json
import re
from datetime import datetime

import numpy as np
from flask import Blueprint, jsonify, request, session

import state
from extensions import db
from models import HistorialRuta, SesionObstaculos

historial_bp = Blueprint('historial_bp', __name__)


def _no_autorizado():
    return not session.get('autenticado') or session.get('rol') == 'invitado'


# ── Nombres de calle para etiquetas antiguas ("37.56123, -1.81234") ─────────
# La v1 guarda las coordenadas como etiqueta. Al leer el historial se añade
# origen_nombre / destino_nombre con el portal más cercano (no se reescribe la BD).
_RE_COORDS = re.compile(r'^\s*-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?\s*$')
_RADIO_NOMBRE_M = 60
_portales_np = {'gdf': None, 'lat': None, 'lon': None}


def _arrays_portales():
    gdf = state.portales_gdf
    if gdf is None or len(gdf) == 0:
        return None
    if _portales_np['gdf'] is not gdf:             # capa recargada: rehacer los arrays
        _portales_np.update(gdf=gdf, lat=gdf.geometry.y.to_numpy(), lon=gdf.geometry.x.to_numpy())
    return _portales_np['lat'], _portales_np['lon']


def _valido(v):
    return v is not None and str(v).strip() not in ('', 'None', 'nan')


def _titulo(texto):
    """'CALLE MAYOR' → 'Calle Mayor' (como el buscador de la v3)."""
    return re.sub(r'(^|[\s(/-])(\w)', lambda m: m.group(1) + m.group(2).upper(), texto.lower())


def nombre_calle_cercana(lat, lon, radio_m=_RADIO_NOMBRE_M):
    """'Calle Mayor, 10' del portal más cercano a (lat, lon), o None si no hay
    portales cargados o el más cercano está a más de radio_m metros."""
    arrays = _arrays_portales()
    if arrays is None or lat is None or lon is None:
        return None
    plat, plon = arrays
    dy = (plat - lat) * 111320.0
    dx = (plon - lon) * 111320.0 * np.cos(np.radians(lat))
    d2 = dx * dx + dy * dy
    i = int(np.argmin(d2))
    if d2[i] > radio_m * radio_m:
        return None
    fila = state.portales_gdf.iloc[i]
    via = ' '.join(str(fila.get(c)) for c in ('tipo_vial', 'nombre_via') if _valido(fila.get(c)))
    if not via:
        return None
    numero = re.sub(r'\.0$', '', str(fila.get('numero'))) if _valido(fila.get('numero')) else ''
    return _titulo(via) + (f', {numero}' if numero else '')


def _nombre_para(etiqueta, lat, lon):
    """Nombre legible: la etiqueta si ya lo es; si son coordenadas, la calle más cercana."""
    if etiqueta and not _RE_COORDS.match(etiqueta):
        return etiqueta
    return nombre_calle_cercana(lat, lon) or etiqueta or None


# ==================== HISTORIAL DE RUTAS ====================

@historial_bp.route('/api/historial')
def api_historial_obtener():
    """Devuelve las últimas 50 rutas del usuario en sesión."""
    if _no_autorizado():
        return jsonify({'error': 'No autorizado'}), 401

    rutas = (HistorialRuta.query
             .filter_by(usuario=session['usuario'])
             .order_by(HistorialRuta.fecha.desc())
             .limit(50)
             .all())

    return jsonify({'rutas': [
        {
            'id':             r.id,
            'fecha':          r.fecha.isoformat() if r.fecha else None,
            'origen_label':   r.origen_label,
            'destino_label':  r.destino_label,
            'tiempo_min':     r.tiempo_min,
            'distancia_km':   r.distancia_km,
            'vehiculo':       r.vehiculo,
            'origen_coords':  [r.origen_lat, r.origen_lng] if r.origen_lat else None,
            'destino_coords': [r.destino_lat, r.destino_lng] if r.destino_lat else None,
            'geojson_ruta':   json.loads(r.geojson_ruta) if r.geojson_ruta else None,
            # Campos añadidos para la v3 (la v1 no los usa)
            'origen_nombre':  _nombre_para(r.origen_label, r.origen_lat, r.origen_lng),
            'destino_nombre': _nombre_para(r.destino_label, r.destino_lat, r.destino_lng),
        }
        for r in rutas
    ]})


@historial_bp.route('/api/historial/guardar', methods=['POST'])
def api_historial_guardar():
    """Guarda una ruta en el historial del usuario."""
    if _no_autorizado():
        return jsonify({'error': 'No autorizado'}), 401

    data = request.get_json(force=True, silent=True) or {}

    o_coords = data.get('origen_coords')  or [None, None]
    d_coords = data.get('destino_coords') or [None, None]
    geojson  = data.get('geojson_ruta')
    geojson_str = json.dumps(geojson, ensure_ascii=False) if geojson else None

    ruta = HistorialRuta(
        usuario       = session['usuario'],
        origen_label  = (data.get('origen_label')  or '')[:256],
        destino_label = (data.get('destino_label') or '')[:256],
        tiempo_min    = data.get('tiempo_min'),
        distancia_km  = data.get('distancia_km'),
        vehiculo      = (data.get('vehiculo') or 'coche')[:32],
        origen_lat    = o_coords[0] if len(o_coords) > 0 else None,
        origen_lng    = o_coords[1] if len(o_coords) > 1 else None,
        destino_lat   = d_coords[0] if len(d_coords) > 0 else None,
        destino_lng   = d_coords[1] if len(d_coords) > 1 else None,
        geojson_ruta  = geojson_str,
    )
    db.session.add(ruta)
    db.session.commit()
    return jsonify({'ok': True, 'id': ruta.id})


@historial_bp.route('/api/historial/<int:ruta_id>', methods=['DELETE'])
def api_historial_eliminar(ruta_id):
    """Elimina una ruta del historial si pertenece al usuario en sesión."""
    if _no_autorizado():
        return jsonify({'error': 'No autorizado'}), 401

    ruta = HistorialRuta.query.filter_by(id=ruta_id, usuario=session['usuario']).first()
    if not ruta:
        return jsonify({'error': 'No encontrado'}), 404

    db.session.delete(ruta)
    db.session.commit()
    return jsonify({'ok': True})


# ==================== PERSISTENCIA DE OBSTÁCULOS ====================

@historial_bp.route('/api/sesion/guardar-obstaculos', methods=['POST'])
def api_sesion_guardar():
    """Guarda (o actualiza) la sesión de obstáculos del usuario."""
    if _no_autorizado():
        return jsonify({'error': 'No autorizado'}), 401

    try:
        raw  = request.get_data(as_text=True)
        data = json.loads(raw) if raw else {}
    except Exception:
        data = {}

    obstaculos_lista = data.get('obstaculos', [])
    if not isinstance(obstaculos_lista, list):
        return jsonify({'error': 'Formato inválido'}), 400

    usuario   = session['usuario']
    registro  = SesionObstaculos.query.filter_by(usuario=usuario).first()
    datos_str = json.dumps(obstaculos_lista, ensure_ascii=False)

    if registro:
        registro.datos_json  = datos_str
        registro.guardado_en = datetime.utcnow()
        registro.confirmado  = False
    else:
        db.session.add(SesionObstaculos(usuario=usuario, datos_json=datos_str, confirmado=False))

    db.session.commit()
    return jsonify({'ok': True, 'total': len(obstaculos_lista)})


@historial_bp.route('/api/sesion/recuperar-obstaculos')
def api_sesion_recuperar():
    """Devuelve la sesión guardada si está pendiente de confirmar."""
    if _no_autorizado():
        return jsonify({'pendiente': False}), 200

    registro = SesionObstaculos.query.filter_by(usuario=session['usuario']).first()
    if not registro or registro.confirmado:
        return jsonify({'pendiente': False})

    try:
        obstaculos_lista = json.loads(registro.datos_json)
    except Exception:
        obstaculos_lista = []

    return jsonify({
        'pendiente':   True,
        'obstaculos':  obstaculos_lista,
        'guardado_en': registro.guardado_en.isoformat() if registro.guardado_en else None,
    })


@historial_bp.route('/api/sesion/confirmar-recuperado', methods=['POST'])
def api_sesion_confirmar():
    """Marca la sesión guardada como confirmada."""
    if _no_autorizado():
        return jsonify({'error': 'No autorizado'}), 401

    registro = SesionObstaculos.query.filter_by(usuario=session['usuario']).first()
    if registro:
        registro.confirmado = True
        db.session.commit()

    return jsonify({'ok': True})