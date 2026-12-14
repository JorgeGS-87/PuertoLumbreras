"""
eventos_compartidos_bp.py
Eventos (zonas con horario) guardados en el servidor para la v3 (fase 6a).
Los crea, cambia y borra el admin; los leen todos (también el invitado) y
cuentan en las rutas de todos: cada cliente v3 los envía con su petición de
ruta, igual que antes enviaba los suyos. La v1 no los usa: sigue con sus
eventos en la memoria del navegador.

Cada cambio se avisa por socket a todos los clientes conectados
(evento_nuevo / evento_actualizado / evento_eliminado / eventos_vaciados).
Coordenadas [lat, lon] en EPSG:4258; horario en hora local de Europe/Madrid
('AAAA-MM-DDTHH:MM'), como el resto de la v3.
"""
import json
import math
import re
from datetime import datetime, timedelta

from flask import Blueprint, jsonify, request, session

from auth_utils import _requiere_rol
from extensions import db, socketio
from models import EventoCompartido

import logging
log = logging.getLogger(__name__)

eventos_compartidos_bp = Blueprint('eventos_compartidos_bp', __name__)

# Misma zona que la capa compartida de obstáculos (sockets.py)
_LAT_MIN, _LAT_MAX = 37.35, 38.75
_LNG_MIN, _LNG_MAX = -2.35, -0.65
MAX_VERTICES = 500            # = MAX_VERTICES_EVENTO de rutas_bp.py
MAX_LOTE = 200                # eventos por importación
MAX_HORAS = 720
_RE_FECHA = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$')
_NIVEL_A_OBS = {1: 0.33, 2: 0.67, 3: 0.99}   # = NIVELES_EVENTO de v1 y OBSTR de v3


def _fecha_iso(valor):
    return valor.isoformat(timespec='seconds') + 'Z' if valor else None


def evento_a_dict(ev):
    inicio = datetime.strptime(ev.inicio, '%Y-%m-%dT%H:%M')
    fin = inicio + timedelta(hours=ev.duracion_h)
    nivel = max(1, min(3, ev.nivel or 1))
    return {
        'id':             ev.id,
        'nombre':         ev.nombre,
        'vertices':       json.loads(ev.vertices_json),
        'inicio':         ev.inicio,
        'fin':            fin.strftime('%Y-%m-%dT%H:%M'),
        'duracion':       ev.duracion_h,
        'nivel':          nivel,
        'obstruccion':    _NIVEL_A_OBS[nivel],
        'autor':          ev.autor,
        'creado_en':      _fecha_iso(ev.creado_en),
        'modificado_por': ev.modificado_por,
        'modificado_en':  _fecha_iso(ev.modificado_en) if ev.modificado_por else None,
    }


# ── Validación ───────────────────────────────────────────────────────────────

class _Invalido(ValueError):
    pass


def _nombre(valor):
    texto = str(valor if valor is not None else '').strip()
    if not texto or len(texto) > 120:
        raise _Invalido('El nombre es obligatorio (máximo 120 caracteres)')
    return texto


def _vertices(valor):
    if not isinstance(valor, list) or not (3 <= len(valor) <= MAX_VERTICES):
        raise _Invalido(f'La zona necesita entre 3 y {MAX_VERTICES} vértices')
    puntos = []
    for p in valor:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise _Invalido('Vértice no válido')
        try:
            lat, lon = float(p[0]), float(p[1])
        except (TypeError, ValueError):
            raise _Invalido('Vértice no válido')
        if not (math.isfinite(lat) and math.isfinite(lon)
                and _LAT_MIN <= lat <= _LAT_MAX and _LNG_MIN <= lon <= _LNG_MAX):
            raise _Invalido('La zona queda fuera del área del proyecto')
        puntos.append([round(lat, 7), round(lon, 7)])
    return puntos


def _inicio(valor):
    texto = str(valor or '')
    if not _RE_FECHA.match(texto):
        raise _Invalido('Fecha u hora no válidas')
    try:
        datetime.strptime(texto, '%Y-%m-%dT%H:%M')
    except ValueError:
        raise _Invalido('Fecha u hora no válidas')
    return texto


def _duracion(valor):
    try:
        h = float(valor)
    except (TypeError, ValueError):
        raise _Invalido('Duración no válida')
    if not (math.isfinite(h) and 0 < h <= MAX_HORAS):
        raise _Invalido(f'La duración debe estar entre 0 y {MAX_HORAS} horas')
    return round(h, 2)


def _nivel(valor):
    if isinstance(valor, int) and not isinstance(valor, bool) and valor in (1, 2, 3):
        return valor
    if isinstance(valor, str) and valor.strip() in ('1', '2', '3'):
        return int(valor)
    raise _Invalido('Nivel no válido')


_VALIDADORES = {'nombre': _nombre, 'vertices': _vertices, 'inicio': _inicio,
                'duracion': _duracion, 'nivel': _nivel}


def _evento_nuevo(datos):
    if not isinstance(datos, dict):
        raise _Invalido('Datos no válidos')
    v = {campo: f(datos.get(campo)) for campo, f in _VALIDADORES.items()}
    return EventoCompartido(nombre=v['nombre'], vertices_json=json.dumps(v['vertices']),
                            inicio=v['inicio'], duracion_h=v['duracion'], nivel=v['nivel'],
                            autor=session.get('usuario'))


def _emitir(nombre, datos):
    try:
        socketio.emit(nombre, datos)
    except Exception:                       # sin socket no se pierde el cambio
        log.exception('aviso por socket %s', nombre)


# ── API ──────────────────────────────────────────────────────────────────────

@eventos_compartidos_bp.route('/api/eventos-compartidos')
def listar_eventos():
    """Todos los eventos guardados (los ve cualquiera, también el invitado)."""
    eventos = EventoCompartido.query.order_by(EventoCompartido.id).all()
    return jsonify({'eventos': [evento_a_dict(e) for e in eventos]})


@eventos_compartidos_bp.route('/api/eventos-compartidos', methods=['POST'])
@_requiere_rol('admin')
def crear_eventos():
    """Un evento ({nombre, vertices, inicio, duracion, nivel}) o un lote
    ({eventos: [...]}, importación). O se guardan todos o ninguno."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Datos no válidos'}), 400
    lote = 'eventos' in data
    lista = data.get('eventos') if lote else [data]
    if not isinstance(lista, list) or not lista or len(lista) > MAX_LOTE:
        return jsonify({'error': f'Envía entre 1 y {MAX_LOTE} eventos'}), 400
    try:
        nuevos = [_evento_nuevo(d) for d in lista]
    except _Invalido as e:
        return jsonify({'error': str(e)}), 400
    try:
        db.session.add_all(nuevos)
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception('guardar eventos')
        return jsonify({'error': 'No se pudo guardar el evento'}), 500
    datos = [evento_a_dict(e) for e in nuevos]
    for d in datos:
        _emitir('evento_nuevo', d)
    log.info('Eventos creados: %d por %s', len(datos), session.get('usuario'))
    return jsonify({'eventos': datos} if lote else {'evento': datos[0]}), 201


@eventos_compartidos_bp.route('/api/eventos-compartidos/<int:ev_id>', methods=['PATCH'])
@_requiere_rol('admin')
def editar_evento(ev_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Datos no válidos'}), 400
    ev = db.session.get(EventoCompartido, ev_id)
    if not ev:
        return jsonify({'error': 'El evento ya no existe'}), 404
    try:
        cambios = {c: f(data[c]) for c, f in _VALIDADORES.items() if c in data}
    except _Invalido as e:
        return jsonify({'error': str(e)}), 400
    if not cambios:
        return jsonify({'error': 'Nada que cambiar'}), 400
    for campo, valor in cambios.items():
        if campo == 'vertices':
            ev.vertices_json = json.dumps(valor)
        elif campo == 'duracion':
            ev.duracion_h = valor
        else:
            setattr(ev, campo, valor)
    ev.modificado_por = session.get('usuario')
    ev.modificado_en = datetime.utcnow()
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception('editar evento')
        return jsonify({'error': 'No se pudo guardar el cambio'}), 500
    datos = evento_a_dict(ev)
    _emitir('evento_actualizado', datos)
    return jsonify({'evento': datos})


@eventos_compartidos_bp.route('/api/eventos-compartidos/<int:ev_id>', methods=['DELETE'])
@_requiere_rol('admin')
def borrar_evento(ev_id):
    ev = db.session.get(EventoCompartido, ev_id)
    if not ev:
        return jsonify({'error': 'El evento ya no existe'}), 404
    try:
        db.session.delete(ev)
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception('borrar evento')
        return jsonify({'error': 'No se pudo borrar el evento'}), 500
    _emitir('evento_eliminado', {'id': ev_id})
    log.info('Evento #%s borrado por %s', ev_id, session.get('usuario'))
    return jsonify({'ok': True, 'id': ev_id})


@eventos_compartidos_bp.route('/api/eventos-compartidos', methods=['DELETE'])
@_requiere_rol('admin')
def borrar_todos():
    """Borra todos los eventos; exige ?todos=1 para no hacerlo por descuido."""
    if request.args.get('todos') != '1':
        return jsonify({'error': 'Falta confirmar con ?todos=1'}), 400
    try:
        n = EventoCompartido.query.delete()
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception('borrar todos los eventos')
        return jsonify({'error': 'No se pudieron borrar los eventos'}), 500
    _emitir('eventos_vaciados', {'total': n})
    log.info('Eventos vaciados (%d) por %s', n, session.get('usuario'))
    return jsonify({'ok': True, 'total': n})
