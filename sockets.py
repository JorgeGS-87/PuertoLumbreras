"""
sockets.py
Handlers Socket.IO de la capa compartida de obstáculos en tiempo real, más
el endpoint REST que entrega el estado inicial al abrir la capa.
Cada handler devuelve una confirmación {'ok': True, ...} o {'ok': False,
'error': ...} que recibe el cliente que la pide con callback (v3); v1 emite
sin callback y la ignora. Los cambios se difunden a la sala de los
registrados y admin (SALA_COMPARTIDA), incluido quien los hizo.
No es un blueprint: los handlers se registran al importar este módulo
(app.py hace `import sockets`).
Extraído de app.py como parte de la reorganización en blueprints (paso 7/9).
"""
import math
import re

from datetime import datetime

from flask import Blueprint, jsonify, session
from flask_socketio import join_room

from extensions import db, socketio
from models import ObstaculoCompartido

import logging
log = logging.getLogger(__name__)

sockets_bp = Blueprint('sockets_bp', __name__)

# Solo los registrados y admin entran en esta sala al conectar; los cambios de la
# capa compartida se difunden solo a ella (un invitado no los recibe, igual que
# no puede leerla por REST). El rol se toma de la sesión al conectar: tras
# entrar o salir de la cuenta el cliente reconecta (v1 y v3 lo hacen).
SALA_COMPARTIDA = 'capa_compartida'

_LAT_MIN, _LAT_MAX = 37.35, 38.75
_LNG_MIN, _LNG_MAX = -2.35, -0.65
_RE_OBS_ID = re.compile(r'^[\w\-]{1,64}$')

def _ws_autorizado():
    return bool(session.get('autenticado')) and session.get('rol') in ('registrado', 'admin')

def _coord(valor, minimo, maximo):
    try:
        v = float(valor)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and minimo <= v <= maximo else None

def _nivel(valor):
    try:
        n = int(valor)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= 3 else None

def _id_bd(valor):
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None

def _rechazo(evento, motivo, error='Datos no válidos'):
    log.warning("WS %s rechazado (%s): %s", evento, session.get("usuario", "anon"), motivo)
    return {'ok': False, 'error': error}


_NO_AUTORIZADO = {'ok': False, 'error': 'Solo los usuarios registrados pueden editar la capa compartida'}
_NO_EXISTE = {'ok': False, 'error': 'El obstáculo ya no existe en la capa compartida'}


def _fecha_iso(valor):
    return valor.isoformat(timespec='seconds') + 'Z' if valor else None


# Tabla nivel-delta (1-3) → obstruccion (0-1), igual que NIVELES_OBS en route-manager.js
_NIVEL_A_OBS = {1: 0.33, 2: 0.67, 3: 0.99}


def _obs_a_dict(obs):
    nivel = max(1, min(3, obs.nivel_val or 1))
    return {
        'id':          obs.id,
        'obs_id':      obs.obs_id,
        'lat':         obs.lat,
        'lng':         obs.lng,
        'nivel':       nivel,
        'obstruccion': _NIVEL_A_OBS[nivel],
        'portal':      obs.portal or '',
        'autor':       obs.autor,
        'creado_en':   _fecha_iso(obs.creado_en),
        'modificado_por': obs.modificado_por,
        'modificado_en':  _fecha_iso(obs.modificado_en) if obs.modificado_por else None,
    }


def _no_autorizado():
    return not session.get('autenticado') or session.get('rol') == 'invitado'


@sockets_bp.route('/api/obstaculos-compartidos')
def api_obs_compartidos_get():
    if _no_autorizado():
        return jsonify({'error': 'No autorizado'}), 401
    todos = ObstaculoCompartido.query.order_by(ObstaculoCompartido.creado_en).all()
    return jsonify({'obstaculos': [_obs_a_dict(o) for o in todos]})


@socketio.on('connect')
def ws_on_connect():
    if _ws_autorizado():
        join_room(SALA_COMPARTIDA)
    log.debug("WS cliente conectado: %s", session.get("usuario", "anon"))


@socketio.on('disconnect')
def ws_on_disconnect():
    log.debug("WS cliente desconectado: %s", session.get("usuario", "anon"))


@socketio.on('obs_compartido_crear')
def ws_obs_crear(data):
    if not _ws_autorizado():
        return _NO_AUTORIZADO
    if not isinstance(data, dict):
        return _rechazo('crear', 'datos no son un objeto')
    lat   = _coord(data.get('lat'), _LAT_MIN, _LAT_MAX)
    lng   = _coord(data.get('lng'), _LNG_MIN, _LNG_MAX)
    nivel = _nivel(data.get('nivel', 1))
    if lat is None or lng is None or nivel is None:
        return _rechazo('crear', 'lat/lng/nivel inválidos', 'Posición o nivel no válidos')

    obs_id = str(data.get('obs_id') or '').strip()
    if obs_id and not _RE_OBS_ID.match(obs_id):
        return _rechazo('crear', 'obs_id inválido', 'El ID solo puede tener letras, números, - y _ (máximo 64)')

    obs = ObstaculoCompartido(
        obs_id    = obs_id or None,
        lat       = lat,
        lng       = lng,
        nivel_val = nivel,
        portal    = str(data.get('portal') or '').strip()[:256],
        autor     = session.get('usuario'),
    )
    try:
        db.session.add(obs)
        db.session.commit()
    except Exception:
        db.session.rollback()
        return _rechazo('crear', 'error de BD', 'No se pudo guardar el obstáculo')
    datos = _obs_a_dict(obs)
    socketio.emit('obs_compartido_nuevo', datos, to=SALA_COMPARTIDA)
    log.info("WS obs_compartido_crear: #%s por %s", obs.id, session.get("usuario"))
    return {'ok': True, 'obstaculo': datos}


@socketio.on('obs_compartido_eliminar')
def ws_obs_eliminar(data):
    if not _ws_autorizado():
        return _NO_AUTORIZADO
    if not isinstance(data, dict):
        return _rechazo('eliminar', 'datos no son un objeto')
    bd_id = _id_bd(data.get('id'))
    obs = db.session.get(ObstaculoCompartido, bd_id) if bd_id is not None else None
    if not obs:
        return _NO_EXISTE
    try:
        db.session.delete(obs)
        db.session.commit()
    except Exception:
        db.session.rollback()
        return _rechazo('eliminar', 'error de BD', 'No se pudo eliminar el obstáculo')
    socketio.emit('obs_compartido_eliminado', {'id': bd_id}, to=SALA_COMPARTIDA)
    log.info("WS obs_compartido_eliminar: #%s por %s", bd_id, session.get("usuario"))
    return {'ok': True, 'id': bd_id}


@socketio.on('obs_compartido_mover')
def ws_obs_mover(data):
    if not _ws_autorizado():
        return _NO_AUTORIZADO
    if not isinstance(data, dict):
        return _rechazo('mover', 'datos no son un objeto')
    bd_id = _id_bd(data.get('id'))
    obs = db.session.get(ObstaculoCompartido, bd_id) if bd_id is not None else None
    if not obs:
        return _NO_EXISTE

    # Validar TODO antes de tocar el objeto: o se aplica entero o nada
    cambios = {}
    if 'lat' in data:
        cambios['lat'] = _coord(data['lat'], _LAT_MIN, _LAT_MAX)
    if 'lng' in data:
        cambios['lng'] = _coord(data['lng'], _LNG_MIN, _LNG_MAX)
    if 'nivel' in data:
        cambios['nivel_val'] = _nivel(data['nivel'])
    if any(v is None for v in cambios.values()):
        return _rechazo('mover', 'valores inválidos', 'Posición o nivel no válidos')
    if 'portal' in data:
        cambios['portal'] = str(data['portal'] or '').strip()[:256]

    for campo, valor in cambios.items():
        setattr(obs, campo, valor)
    # autor = quien lo creó; el último cambio se guarda aparte
    obs.modificado_por = session.get('usuario')
    obs.modificado_en  = datetime.utcnow()
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return _rechazo('mover', 'error de BD', 'No se pudo guardar el cambio')
    datos = _obs_a_dict(obs)
    socketio.emit('obs_compartido_actualizado', datos, to=SALA_COMPARTIDA)
    log.info("WS obs_compartido_mover: #%s por %s", obs.id, session.get("usuario"))
    return {'ok': True, 'obstaculo': datos}