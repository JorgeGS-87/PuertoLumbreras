"""
sockets.py
Handlers Socket.IO de la capa compartida de obstáculos en tiempo real, más
el endpoint REST que entrega el estado inicial al abrir la capa.
No es un blueprint: los handlers se registran al importar este módulo
(app.py hace `import sockets`).
Extraído de app.py como parte de la reorganización en blueprints (paso 7/9).
"""
import math
import re

from datetime import datetime

from flask import Blueprint, jsonify, session

from extensions import db, socketio
from models import ObstaculoCompartido

import logging
log = logging.getLogger(__name__)

sockets_bp = Blueprint('sockets_bp', __name__)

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

def _rechazo(evento, motivo):
    log.warning("WS %s rechazado (%s): %s", evento, session.get("usuario", "anon"), motivo)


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
    log.debug("WS cliente conectado: %s", session.get("usuario", "anon"))


@socketio.on('disconnect')
def ws_on_disconnect():
    log.debug("WS cliente desconectado: %s", session.get("usuario", "anon"))


@socketio.on('obs_compartido_crear')
def ws_obs_crear(data):
    if not _ws_autorizado() or not isinstance(data, dict):
        return
    lat   = _coord(data.get('lat'), _LAT_MIN, _LAT_MAX)
    lng   = _coord(data.get('lng'), _LNG_MIN, _LNG_MAX)
    nivel = _nivel(data.get('nivel', 1))
    if lat is None or lng is None or nivel is None:
        return _rechazo('crear', 'lat/lng/nivel inválidos')

    obs_id = str(data.get('obs_id') or '').strip()
    if obs_id and not _RE_OBS_ID.match(obs_id):
        return _rechazo('crear', 'obs_id inválido')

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
        return _rechazo('crear', 'error de BD')
    socketio.emit('obs_compartido_nuevo', _obs_a_dict(obs))
    log.info("WS obs_compartido_crear: #%s por %s", obs.id, session.get("usuario"))


@socketio.on('obs_compartido_eliminar')
def ws_obs_eliminar(data):
    if not _ws_autorizado() or not isinstance(data, dict):
        return
    bd_id = _id_bd(data.get('id'))
    obs = db.session.get(ObstaculoCompartido, bd_id) if bd_id is not None else None
    if not obs:
        return
    try:
        db.session.delete(obs)
        db.session.commit()
    except Exception:
        db.session.rollback()
        return _rechazo('eliminar', 'error de BD')
    socketio.emit('obs_compartido_eliminado', {'id': bd_id})
    log.info("WS obs_compartido_eliminar: #%s por %s", bd_id, session.get("usuario"))


@socketio.on('obs_compartido_mover')
def ws_obs_mover(data):
    if not _ws_autorizado() or not isinstance(data, dict):
        return
    bd_id = _id_bd(data.get('id'))
    obs = db.session.get(ObstaculoCompartido, bd_id) if bd_id is not None else None
    if not obs:
        return

    # Validar TODO antes de tocar el objeto: o se aplica entero o nada
    cambios = {}
    if 'lat' in data:
        cambios['lat'] = _coord(data['lat'], _LAT_MIN, _LAT_MAX)
    if 'lng' in data:
        cambios['lng'] = _coord(data['lng'], _LNG_MIN, _LNG_MAX)
    if 'nivel' in data:
        cambios['nivel_val'] = _nivel(data['nivel'])
    if any(v is None for v in cambios.values()):
        return _rechazo('mover', 'valores inválidos')
    if 'portal' in data:
        cambios['portal'] = str(data['portal'] or '').strip()[:256]

    for campo, valor in cambios.items():
        setattr(obs, campo, valor)
    obs.autor         = session.get('usuario')
    obs.modificado_en = datetime.utcnow()
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return _rechazo('mover', 'error de BD')
    socketio.emit('obs_compartido_actualizado', _obs_a_dict(obs))
    log.info("WS obs_compartido_mover: #%s por %s", obs.id, session.get("usuario"))