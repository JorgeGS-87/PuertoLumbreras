"""
auth_bp.py
Blueprint de autenticación y administración de usuarios: login/registro
de usuarios reales vía MongoDB, modo invitado, gestión de cuenta propia,
y endpoints de administración (listar/crear/editar/eliminar usuarios).
Incluye también las páginas HTML /login y /admin/usuarios.
Extraído de app.py como parte de la reorganización en blueprints (paso 3/9).
"""

import re
import time
from flask import Blueprint, current_app, render_template, jsonify, request, session, redirect, url_for
from pymongo.errors import DuplicateKeyError
from bson import ObjectId
from bson.errors import InvalidId
from extensions import db
from models import HistorialRuta, SesionObstaculos

from datetime import datetime

import auth_utils

import logging
log = logging.getLogger(__name__)

auth_bp = Blueprint('auth_bp', __name__)

_RE_EMAIL    = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
_RE_USERNAME = re.compile(r'^[\w.\-]{3,32}$')


def _oid(texto):
    """Id de usuario normalizado (ObjectId) o None si no es válido. Comparar
    ObjectId y no texto evita saltarse "no a ti mismo" con el id en mayúsculas."""
    try:
        return ObjectId(str(texto))
    except (InvalidId, TypeError):
        return None


def _soy_yo(oid):
    return oid is not None and oid == _oid(session.get('user_id'))


def _borrar_datos_de(username):
    """Historial y sesión de obstáculos (SQLite, por nombre) de una cuenta borrada:
    si no, una cuenta nueva con el mismo nombre los heredaría."""
    try:
        n_hist = HistorialRuta.query.filter_by(usuario=username).delete()
        n_ses = SesionObstaculos.query.filter_by(usuario=username).delete()
        db.session.commit()
        return n_hist, n_ses
    except Exception:
        db.session.rollback()
        log.exception('borrar datos de la cuenta eliminada')
        return 0, 0


def _migrar_datos(anterior, nuevo):
    """Historial y sesión de obstáculos están indexados por nombre: al renombrar, se mueven."""
    try:
        SesionObstaculos.query.filter_by(usuario=nuevo).delete()   # restos de un usuario borrado
        HistorialRuta.query.filter_by(usuario=anterior).update({'usuario': nuevo})
        SesionObstaculos.query.filter_by(usuario=anterior).update({'usuario': nuevo})
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception('migración de historial al renombrar')


SEGUNDOS_VERIFICAR_SESION = 30


@auth_bp.before_app_request
def _sesion_al_dia():
    """Cada petición de una cuenta (no invitado):
    - la marca activa (punto «en línea» de la administración de usuarios);
    - como mucho cada 30 s contrasta la sesión con MongoDB: si el admin borró o
      desactivó la cuenta, la sesión se cierra; si le cambió el rol, el nombre o
      el correo, la sesión los toma (antes se conservaban hasta salir)."""
    uid = session.get('user_id')
    if not uid or session.get('invitado'):
        return
    auth_utils.marcar_actividad(uid)
    ahora = time.time()
    verificada = session.get('verificada', 0)
    reciente = ahora - verificada < SEGUNDOS_VERIFICAR_SESION and verificada >= auth_utils.cambiada_desde(uid)
    if reciente or not auth_utils._mongo_ok():
        return
    oid = _oid(uid)
    try:
        doc = auth_utils._col_usuarios.find_one({'_id': oid}, {'password_hash': 0}) if oid else None
    except Exception:
        log.exception('verificar sesión')
        return
    if not doc or not doc.get('activo', True):
        auth_utils.olvidar_actividad(uid)
        session.clear()
        return
    session['verificada'] = ahora
    rol = doc.get('rol', 'registrado')
    if session.get('rol') != rol:
        session['rol'] = rol
    if doc.get('username') and session.get('usuario') != doc['username']:
        session['usuario'] = doc['username']
    if doc.get('email') and session.get('email') != doc['email']:
        session['email'] = doc['email']


# ==================== Páginas ====================

@auth_bp.route('/login')
def login_page():
    return render_template('login.html')


@auth_bp.route('/admin/usuarios')
def admin_usuarios_page():
    """Panel de administración de usuarios — solo admin."""
    if not session.get('autenticado') or session.get('rol') != 'admin':
        return redirect(url_for('.login_page'))
    return render_template('admin_usuarios.html')


# ── Auth con MongoDB ─────────────────────────────────────────────────────────

@auth_bp.route('/api/auth/entrar', methods=['POST'])
def api_entrar():
    """Login real contra MongoDB. Si MongoDB no está disponible, solo se permite
    el modo invitado — nunca se concede un rol autenticado sin verificar credenciales."""
    data     = request.get_json(force=True, silent=True) or {}
    invitado = data.get('invitado', False)

    if invitado:
        session.clear()
        session['autenticado'] = True
        session['usuario']     = 'Invitado'
        session['invitado']    = True
        session['rol']         = 'invitado'
        return jsonify({'ok': True, 'rol': 'invitado', 'usuario': 'Invitado'})

    email    = (data.get('email') or '').strip().lower()
    password = data.get('password', '')

    if not email or not password:
        return jsonify({'ok': False, 'error': 'Email y contraseña son obligatorios'}), 400

    if not auth_utils._mongo_ok():
        return jsonify({
            'ok': False,
            'error': 'Servicio de autenticación no disponible. Inténtalo más tarde o entra como invitado.'
        }), 503

    doc = auth_utils._col_usuarios.find_one({'email': email})
    if not doc:
        return jsonify({'ok': False, 'error': 'Email o contraseña incorrectos'}), 401
    if not doc.get('activo', True):
        return jsonify({'ok': False, 'error': 'Cuenta desactivada. Contacta con el administrador.'}), 403
    if not auth_utils._verificar_password(password, doc['password_hash']):
        return jsonify({'ok': False, 'error': 'Email o contraseña incorrectos'}), 401

    auth_utils._col_usuarios.update_one({'_id': doc['_id']}, {'$set': {'ultimo_acceso': datetime.utcnow()}})

    rol      = doc.get('rol', 'registrado')
    username = doc.get('username', email)
    session.clear()
    session['autenticado'] = True
    session['usuario']     = username
    session['email']       = email
    session['invitado']    = False
    session['rol']         = rol
    session['user_id']     = str(doc['_id'])
    session['verificada']  = time.time()
    auth_utils.marcar_actividad(doc['_id'])
    return jsonify({'ok': True, 'rol': rol, 'usuario': username})


@auth_bp.route('/api/auth/registrar', methods=['POST'])
def api_registrar():
    """Registro de nuevo usuario. Requiere MongoDB activo."""
    if not auth_utils._mongo_ok():
        return jsonify({'ok': False, 'error': 'Base de datos no disponible'}), 503

    data     = request.get_json(force=True, silent=True) or {}
    username = data.get('username', '').strip()
    email    = data.get('email', '').strip().lower()
    password = data.get('password', '')

    if not username or not email or not password:
        return jsonify({'ok': False, 'error': 'Todos los campos son obligatorios'}), 400
    if len(password) < 6:
        return jsonify({'ok': False, 'error': 'La contraseña debe tener al menos 6 caracteres'}), 400
    if '@' not in email:
        return jsonify({'ok': False, 'error': 'Email no válido'}), 400

    try:
        auth_utils._col_usuarios.insert_one({
            'username':       username,
            'email':          email,
            'password_hash':  auth_utils._hash_password(password),
            'rol':            'registrado',
            'activo':         True,
            'fecha_registro': datetime.utcnow(),
            'ultimo_acceso':  None,
        })
        return jsonify({'ok': True, 'mensaje': 'Usuario registrado correctamente'})
    except DuplicateKeyError:
        return jsonify({'ok': False, 'error': 'El email o nombre de usuario ya está en uso'}), 409
    except Exception:
        log.exception('registrar usuario')
        return jsonify({'ok': False, 'error': 'Error interno'}), 500


@auth_bp.route('/api/auth/cambiar-password', methods=['POST'])
def api_cambiar_password():
    """Cambia la contraseña del usuario autenticado."""
    if not session.get('autenticado') or session.get('invitado'):
        return jsonify({'ok': False, 'error': 'No autenticado'}), 401
    if not auth_utils._mongo_ok():
        return jsonify({'ok': False, 'error': 'Base de datos no disponible'}), 503

    data         = request.get_json(force=True, silent=True) or {}
    password_old = data.get('password_actual', data.get('password_old', ''))
    password_new = data.get('password_nueva',  data.get('password_new', ''))

    if len(password_new) < 6:
        return jsonify({'ok': False, 'error': 'La nueva contraseña debe tener al menos 6 caracteres'}), 400

    doc = auth_utils._col_usuarios.find_one({'_id': ObjectId(session['user_id'])})
    if not doc or not auth_utils._verificar_password(password_old, doc['password_hash']):
        return jsonify({'ok': False, 'error': 'Contraseña actual incorrecta'}), 401

    auth_utils._col_usuarios.update_one(
        {'_id': doc['_id']},
        {'$set': {'password_hash': auth_utils._hash_password(password_new)}}
    )
    return jsonify({'ok': True, 'mensaje': 'Contraseña actualizada'})


@auth_bp.route('/api/auth/actualizar', methods=['PATCH'])
def api_actualizar():
    """El usuario autenticado cambia su propio username y/o email."""
    if not session.get('autenticado') or session.get('invitado') or not session.get('user_id'):
        return jsonify({'ok': False, 'error': 'No autenticado'}), 401
    if not auth_utils._mongo_ok():
        return jsonify({'ok': False, 'error': 'Base de datos no disponible'}), 503

    data = request.get_json(force=True, silent=True) or {}
    nombre_anterior = session.get('usuario')
    cambios = {}

    if data.get('username'):
        username = str(data['username']).strip()
        if username != nombre_anterior:
            if not _RE_USERNAME.match(username):
                return jsonify({'ok': False, 'error': 'Usuario: 3-32 caracteres (letras, números, _ . -)'}), 400
            cambios['username'] = username

    if data.get('email'):
        email = str(data['email']).strip().lower()
        if email != session.get('email'):
            if not _RE_EMAIL.match(email):
                return jsonify({'ok': False, 'error': 'Email no válido'}), 400
            cambios['email'] = email

    if not cambios:
        return jsonify({'ok': False, 'error': 'Sin cambios'}), 400

    try:
        res = auth_utils._col_usuarios.update_one(
            {'_id': ObjectId(session['user_id'])}, {'$set': cambios})
    except DuplicateKeyError:
        return jsonify({'ok': False, 'error': 'El email o nombre de usuario ya está en uso'}), 409
    except Exception:
        current_app.logger.exception('api_actualizar')
        return jsonify({'ok': False, 'error': 'Error interno'}), 500
    if res.matched_count == 0:
        return jsonify({'ok': False, 'error': 'Usuario no encontrado'}), 404

    if 'username' in cambios:
        session['usuario'] = cambios['username']
        # historial y sesión de obstáculos están indexados por nombre: migrarlos
        try:
            SesionObstaculos.query.filter_by(usuario=cambios['username']).delete()  # restos de un usuario borrado
            HistorialRuta.query.filter_by(usuario=nombre_anterior).update({'usuario': cambios['username']})
            SesionObstaculos.query.filter_by(usuario=nombre_anterior).update({'usuario': cambios['username']})
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception('migración de historial al renombrar')
    if 'email' in cambios:
        session['email'] = cambios['email']

    return jsonify({'ok': True, 'usuario': session['usuario'], 'email': session.get('email', '')})


@auth_bp.route('/api/auth/me')
def api_me():
    if not session.get('autenticado'):
        return jsonify({'autenticado': False}), 401
    return jsonify({
        'autenticado':  True,
        'usuario':      session.get('usuario', 'Invitado'),
        'email':        session.get('email', ''),
        'invitado':     session.get('invitado', True),
        'rol':          session.get('rol', 'invitado'),
        'mongo_activo': auth_utils._mongo_ok(),
    })


@auth_bp.route('/api/auth/salir', methods=['POST'])
def api_salir():
    if session.get('user_id'):
        auth_utils.olvidar_actividad(session['user_id'])
    session.clear()
    return jsonify({'ok': True})


# ── API Administración de usuarios (solo admin) ───────────────────────────────

@auth_bp.route('/api/admin/usuarios')
@auth_utils._requiere_admin
def admin_listar_usuarios():
    """Lista todos los usuarios sin exponer password_hash."""
    docs = list(auth_utils._col_usuarios.find({}, {'password_hash': 0}))
    usuarios = []
    for d in docs:
        u = auth_utils._usuario_a_dict(d)
        u['online'] = auth_utils.en_linea(d['_id'])
        usuarios.append(u)
    return jsonify({'usuarios': usuarios, 'yo': session.get('user_id')})


@auth_bp.route('/api/admin/usuarios/online')
@auth_utils._requiere_admin
def admin_usuarios_online():
    """Lista usuarios con su estado en línea: alguna petición en los últimos
    SEGUNDOS_EN_LINEA (actividad en memoria; al cerrar sesión deja de estarlo)."""
    docs = list(auth_utils._col_usuarios.find({}, {'password_hash': 0}))
    resultado = []
    for d in docs:
        ua = d.get('ultimo_acceso')
        online = auth_utils.en_linea(d['_id'])
        resultado.append({
            'id':            str(d['_id']),
            'username':      d.get('username', ''),
            'rol':           d.get('rol', 'registrado'),
            'online':        online,
            'activo':        d.get('activo', True),
            'ultimo_acceso': ua.isoformat() if isinstance(ua, datetime) else None,
        })
    return jsonify({'usuarios': resultado})


@auth_bp.route('/api/admin/usuarios', methods=['POST'])
@auth_utils._requiere_admin
def admin_crear_usuario():
    """El admin crea un usuario nuevo con rol a elegir (y, opcional, activo: false)."""
    data     = request.get_json(force=True, silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'ok': False, 'error': 'Datos no válidos'}), 400
    username = str(data.get('username') or '').strip()
    email    = str(data.get('email') or '').strip().lower()
    password = str(data.get('password') or '')
    rol      = data.get('rol', 'registrado')
    activo   = data.get('activo', True)

    if rol not in ('registrado', 'admin'):
        return jsonify({'ok': False, 'error': 'Rol no válido'}), 400
    if not isinstance(activo, bool):
        return jsonify({'ok': False, 'error': 'Estado no válido'}), 400
    if not username or not email or not password:
        return jsonify({'ok': False, 'error': 'Todos los campos son obligatorios'}), 400
    if len(password) < 6:
        return jsonify({'ok': False, 'error': 'La contraseña debe tener al menos 6 caracteres'}), 400

    try:
        res = auth_utils._col_usuarios.insert_one({
            'username':       username,
            'email':          email,
            'password_hash':  auth_utils._hash_password(password),
            'rol':            rol,
            'activo':         activo,
            'fecha_registro': datetime.utcnow(),
            'ultimo_acceso':  None,
        })
        return jsonify({'ok': True, 'mensaje': f'Usuario {username} creado', 'id': str(res.inserted_id)})
    except DuplicateKeyError:
        return jsonify({'ok': False, 'error': 'El email o nombre de usuario ya está en uso'}), 409
    except Exception:
        log.exception('admin: crear usuario')
        return jsonify({'error': 'Error interno'}), 500


@auth_bp.route('/api/admin/usuarios/<user_id>', methods=['PATCH'])
@auth_utils._requiere_admin
def admin_editar_usuario(user_id):
    """Edita rol, estado activo, username, email o resetea contraseña."""
    data = request.get_json(force=True, silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'ok': False, 'error': 'Datos no válidos'}), 400
    oid = _oid(user_id)
    if oid is None:
        return jsonify({'ok': False, 'error': 'Identificador no válido'}), 400

    yo = _soy_yo(oid)
    if yo:
        if 'rol' in data and data['rol'] != 'admin':
            return jsonify({'ok': False, 'error': 'No puedes quitarte el rol de administrador a ti mismo'}), 400
        if data.get('activo') is False:
            return jsonify({'ok': False, 'error': 'No puedes desactivar tu propia cuenta'}), 400

    cambios = {}
    if 'rol' in data and data['rol'] in ('registrado', 'admin'):
        cambios['rol'] = data['rol']
    if 'activo' in data and isinstance(data['activo'], bool):
        cambios['activo'] = data['activo']
    if isinstance(data.get('username'), str) and data['username'].strip():
        cambios['username'] = data['username'].strip()
    if isinstance(data.get('email'), str) and '@' in data['email']:
        cambios['email'] = data['email'].strip().lower()
    if isinstance(data.get('password_nueva'), str) and len(data['password_nueva']) >= 6:
        cambios['password_hash'] = auth_utils._hash_password(data['password_nueva'])

    if not cambios:
        return jsonify({'ok': False, 'error': 'Sin cambios válidos'}), 400

    try:
        anterior = auth_utils._col_usuarios.find_one({'_id': oid}, {'password_hash': 0})
        if not anterior:
            return jsonify({'ok': False, 'error': 'Usuario no encontrado'}), 404
        result = auth_utils._col_usuarios.update_one({'_id': oid}, {'$set': cambios})
        if result.matched_count == 0:
            return jsonify({'ok': False, 'error': 'Usuario no encontrado'}), 404
        auth_utils.marcar_cambiada(oid)          # sus sesiones abiertas toman el cambio ya
        nombre_ant = anterior.get('username', '')
        if 'username' in cambios and cambios['username'] != nombre_ant:
            _migrar_datos(nombre_ant, cambios['username'])
        if yo:
            if 'username' in cambios:
                session['usuario'] = cambios['username']
            if 'email' in cambios:
                session['email'] = cambios['email']
        return jsonify({'ok': True, 'mensaje': 'Usuario actualizado'})
    except DuplicateKeyError:
        return jsonify({'ok': False, 'error': 'El email o nombre de usuario ya está en uso'}), 409
    except Exception:
        log.exception('admin: editar usuario')
        return jsonify({'error': 'Error interno'}), 500


@auth_bp.route('/api/admin/usuarios/<user_id>', methods=['DELETE'])
@auth_utils._requiere_admin
def admin_eliminar_usuario(user_id):
    """Elimina un usuario con su historial y su sesión de obstáculos.
    El admin no puede eliminarse a sí mismo."""
    oid = _oid(user_id)
    if oid is None:
        return jsonify({'ok': False, 'error': 'Identificador no válido'}), 400
    if _soy_yo(oid):
        return jsonify({'ok': False, 'error': 'No puedes eliminar tu propia cuenta'}), 400

    doc = auth_utils._col_usuarios.find_one({'_id': oid}, {'password_hash': 0})
    if not doc:
        return jsonify({'ok': False, 'error': 'Usuario no encontrado'}), 404
    result = auth_utils._col_usuarios.delete_one({'_id': oid})
    if result.deleted_count == 0:
        return jsonify({'ok': False, 'error': 'Usuario no encontrado'}), 404
    auth_utils.olvidar_actividad(oid)
    auth_utils.marcar_cambiada(oid)              # sus sesiones abiertas se cierran ya
    n_hist, n_ses = _borrar_datos_de(doc.get('username', ''))
    return jsonify({'ok': True, 'mensaje': 'Usuario eliminado', 'historial_borrado': n_hist, 'sesion_borrada': n_ses})