"""
auth_utils.py
Autenticación y gestión de usuarios vía MongoDB: conexión, hashing de
contraseñas, y decoradores de control de acceso por rol usados por el
resto de la aplicación (@_requiere_rol, @_requiere_admin).
Extraído de app.py como parte de la reorganización en blueprints (paso 3/9).

Nota sobre imports: los módulos que necesiten leer _col_usuarios directamente
(p.ej. auth_bp.py al listar usuarios) deben hacerlo como `auth_utils._col_usuarios`,
nunca `from auth_utils import _col_usuarios` — esta última congelaría el valor
None de antes de conectar, ya que _conectar_mongo() reasigna la variable con
`global` dentro de este módulo, no en el módulo que la importó.

Cuenta admin inicial (solo se crea si la colección de usuarios está vacía):
  ADMIN_INITIAL_USERNAME   por defecto 'admin'
  ADMIN_INITIAL_EMAIL      por defecto 'admin@georuta.local'
  ADMIN_INITIAL_PASSWORD   mínimo 8 caracteres; si falta o es corta se genera una
                           contraseña aleatoria que se muestra UNA vez en la consola
                           del servidor (nunca en logs/georuta.log).
Para crear más administradores sobre una base ya existente: crear_admin.py.
"""
import os
import secrets
import time
from datetime import datetime
from functools import wraps
from urllib.parse import urlparse

from flask import session, jsonify

import logging
log = logging.getLogger(__name__)

try:
    from pymongo import MongoClient
    from pymongo.errors import ConnectionFailure, DuplicateKeyError
    from bson import ObjectId
    import bcrypt
    _MONGO_DISPONIBLE = True
except ImportError:
    _MONGO_DISPONIBLE = False
    log.warning("pymongo o bcrypt no instalados: sistema de usuarios en modo legacy. "
                "Ejecuta: pip install pymongo bcrypt")


_mongo_client = None
_db_mongo     = None
_col_usuarios = None   # colección "usuarios"

_MIN_PASSWORD_ADMIN = 8
_PASSWORD_ANTIGUA_POR_DEFECTO = 'admin1234'   # solo para detectar instalaciones antiguas


def _sin_credenciales(texto, uri):
    """Enmascara la contraseña de la URI de Mongo si apareciera en un mensaje de error."""
    texto = str(texto)
    try:
        pw = urlparse(uri).password
    except ValueError:
        pw = None
    return texto.replace(pw, '***') if pw else texto


def _conectar_mongo(crear_defecto=True):
    """Conecta a MongoDB e inicializa la colección de usuarios.
    Crea índices únicos y, si la BD está vacía y crear_defecto es True, la cuenta
    admin inicial. Devuelve True si la conexión fue exitosa.

    La URI y el nombre de base de datos salen SIEMPRE de variables de
    entorno — nunca hardcodeados — para poder rotar credenciales o
    apuntar a otro servidor Mongo sin tocar el código fuente."""
    global _mongo_client, _db_mongo, _col_usuarios
    if not _MONGO_DISPONIBLE:
        return False

    mongo_uri = os.environ.get('MONGO_URI', 'mongodb://localhost:27017/')
    mongo_db  = os.environ.get('MONGO_DB_NAME', 'georuta')

    try:
        _mongo_client = MongoClient(mongo_uri, serverSelectionTimeoutMS=3000)
        _mongo_client.admin.command('ping')
        _db_mongo     = _mongo_client[mongo_db]
        _col_usuarios = _db_mongo['usuarios']

        # Índices únicos sobre email y username
        _col_usuarios.create_index('email',    unique=True)
        _col_usuarios.create_index('username', unique=True)

        if _col_usuarios.count_documents({}) == 0:
            if crear_defecto:
                _crear_usuario_defecto()
        else:
            _avisar_credenciales_por_defecto()

        log.info("MongoDB conectado: %d usuario(s)", _col_usuarios.count_documents({}))
        return True
    except Exception as e:
        log.warning("MongoDB no disponible: %s. El sistema de usuarios funcionará en modo legacy.",
                    _sin_credenciales(e, mongo_uri))
        _mongo_client = _db_mongo = _col_usuarios = None
        return False


def _crear_usuario_defecto():
    """Crea la cuenta admin inicial. No existe ninguna contraseña por defecto conocida:
    sale de ADMIN_INITIAL_PASSWORD o se genera al azar y se muestra una sola vez."""
    username = (os.environ.get('ADMIN_INITIAL_USERNAME') or 'admin').strip() or 'admin'
    email    = (os.environ.get('ADMIN_INITIAL_EMAIL') or 'admin@georuta.local').strip().lower()
    password = os.environ.get('ADMIN_INITIAL_PASSWORD') or ''

    generada = False
    if len(password) < _MIN_PASSWORD_ADMIN:
        if password:
            log.warning("ADMIN_INITIAL_PASSWORD es demasiado corta (mínimo %d caracteres): "
                        "se genera una contraseña aleatoria.", _MIN_PASSWORD_ADMIN)
        password = secrets.token_urlsafe(12)
        generada = True

    _col_usuarios.insert_one({
        'username':       username,
        'email':          email,
        'password_hash':  bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()),
        'rol':            'admin',
        'activo':         True,
        'fecha_registro': datetime.utcnow(),
        'ultimo_acceso':  None,
    })
    log.warning("Cuenta admin inicial creada: usuario '%s' (contraseña %s).",
                username, 'aleatoria' if generada else 'de ADMIN_INITIAL_PASSWORD')

    if generada:
        # print y no log: la contraseña no debe quedar en logs/georuta.log
        print("\n" + "=" * 64)
        print(f"  CUENTA ADMIN INICIAL   usuario: {username}   email: {email}")
        print(f"  Contraseña (se muestra una sola vez): {password}")
        print("=" * 64 + "\n")


def _avisar_credenciales_por_defecto():
    """En instalaciones antiguas la cuenta admin se creó con la contraseña 'admin1234'.
    Avisa en cada arranque mientras siga así."""
    try:
        docs = _col_usuarios.find({'$or': [{'username': 'admin'},
                                           {'email': 'admin@georuta.local'}]})
        for doc in docs:
            if _verificar_password(_PASSWORD_ANTIGUA_POR_DEFECTO, doc.get('password_hash', b'')):
                log.critical(
                    "La cuenta '%s' sigue usando la contraseña por defecto de versiones anteriores. "
                    "Cámbiala desde Mi cuenta, o crea otro admin con crear_admin.py y elimina esta.",
                    doc.get('username'))
    except Exception:
        log.exception("No se pudo comprobar la contraseña de la cuenta admin")


def _hash_password(plaintext: str) -> bytes:
    return bcrypt.hashpw(plaintext.encode('utf-8'), bcrypt.gensalt())


def _verificar_password(plaintext: str, hashed: bytes) -> bool:
    try:
        return bcrypt.checkpw(plaintext.encode('utf-8'), hashed)
    except Exception:
        return False


def _mongo_ok() -> bool:
    return _col_usuarios is not None


# ── Actividad en memoria (punto «en línea» de la administración de usuarios) ──
# Última petición de cada cuenta, por id. Solo en memoria del proceso: no se
# escribe en MongoDB y se pierde al reiniciar (hasta la siguiente petición).
SEGUNDOS_EN_LINEA = 180
_actividad = {}


def marcar_actividad(user_id):
    if user_id:
        _actividad[str(user_id)] = time.time()


def olvidar_actividad(user_id):
    _actividad.pop(str(user_id), None)


def en_linea(user_id) -> bool:
    t = _actividad.get(str(user_id))
    return t is not None and time.time() - t < SEGUNDOS_EN_LINEA


# Cuentas que un admin ha cambiado (rol, estado, nombre…) o borrado: hora del cambio.
# Las sesiones de esa cuenta verificadas antes se vuelven a verificar en su siguiente
# petición, sin esperar al intervalo normal (auth_bp._sesion_al_dia).
_cambiadas = {}


def marcar_cambiada(user_id):
    _cambiadas[str(user_id)] = time.time()


def cambiada_desde(user_id) -> float:
    return _cambiadas.get(str(user_id), 0.0)


def _usuario_a_dict(doc) -> dict:
    """Documento MongoDB → dict serializable (sin _id ni password_hash)."""
    return {
        'id':             str(doc['_id']),
        'username':       doc.get('username', ''),
        'email':          doc.get('email', ''),
        'rol':            doc.get('rol', 'registrado'),
        'activo':         doc.get('activo', True),
        'fecha_registro': doc['fecha_registro'].isoformat() if isinstance(doc.get('fecha_registro'), datetime) else str(doc.get('fecha_registro', '')),
        'ultimo_acceso':  doc['ultimo_acceso'].isoformat()  if isinstance(doc.get('ultimo_acceso'),  datetime) else str(doc.get('ultimo_acceso',  '') or ''),
    }


def _requiere_admin(f):
    """Decorador: devuelve 403 si el usuario no es admin."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get('autenticado') or session.get('rol') != 'admin':
            return jsonify({'error': 'Acceso denegado — se requiere rol admin'}), 403
        if not _mongo_ok():
            return jsonify({'error': 'Base de datos no disponible'}), 503
        return f(*args, **kwargs)
    return wrapper


def _requiere_rol(*roles_permitidos):
    """Decorador: exige sesión autenticada con uno de los roles indicados.
    Uso: @_requiere_rol('registrado', 'admin')  → registrado o admin pueden pasar.
         @_requiere_rol('admin')                → solo admin.
    Nunca confía en lo que el cliente diga sobre sí mismo: todo sale de session,
    que a su vez solo se rellena tras verificar contraseña en /api/auth/entrar."""
    def decorador(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if not session.get('autenticado'):
                return jsonify({'error': 'No autenticado'}), 401
            rol = session.get('rol')
            if rol not in roles_permitidos:
                return jsonify({
                    'error': f'Acceso denegado — se requiere rol: {" o ".join(roles_permitidos)}'
                }), 403
            return f(*args, **kwargs)
        return wrapper
    return decorador