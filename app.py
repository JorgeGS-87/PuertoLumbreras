"""
app.py
Bootstrap de GeoRuta: configuración de Flask, extensiones, registro de
blueprints y arranque del servidor. Toda la lógica vive en los módulos:

  extensions.py   db, socketio            models.py       modelos SQLAlchemy
  state.py        capas en memoria        capas_init.py   carga al arrancar
  utils_geo.py / utils_zip.py             utilidades puras
  auth_utils.py   Mongo + decoradores     routing_core.py grafo y restricciones
  *_bp.py         blueprints por dominio  sockets.py      WebSockets
"""
import os
import shutil
import socket

from dotenv import load_dotenv
from flask import Flask, jsonify

load_dotenv()   # antes de leer cualquier variable de entorno

from logging_config import configurar_logging
configurar_logging()   # antes de importar el resto, para capturar sus logs de arranque
import logging
log = logging.getLogger('georuta')

from extensions import db, socketio
import models   # registra los modelos antes de db.create_all() (y migrar_esquema)
import sockets  # noqa: F401  — registra los handlers @socketio.on al importarse
from auth_utils import _conectar_mongo
from capas_init import cargar_capas_arranque

from auth_bp import auth_bp
from vias_bp import vias_bp
from puntos_bp import puntos_bp
from portales_bp import portales_bp
from rutas_bp import rutas_bp
from calendario_bp import calendario_bp
from historial_bp import historial_bp
from eventos_bp import eventos_bp
from eventos_compartidos_bp import eventos_compartidos_bp
from tabla_bp import tabla_bp
from tabla_admin_bp import tabla_admin_bp
from obstaculos_bp import obstaculos_bp
from sockets import sockets_bp
from ogc_bp import ogc_bp
from paginas_bp import paginas_bp


# ==================== Configuración ====================
app = Flask(__name__)

# DEBUG y SECRET_KEY nunca deben depender de valores generados en tiempo de
# ejecución en un despliegue real: invalidan sesiones en cada reinicio y, si
# quedan activados en red, exponen la consola interactiva de Werkzeug.
_DEBUG_MODE = os.environ.get('FLASK_DEBUG', 'false').strip().lower() in ('1', 'true', 'yes')

_secret = os.environ.get('FLASK_SECRET_KEY')
if not _secret:
    if _DEBUG_MODE:
        _secret = os.urandom(24).hex()
        log.warning("FLASK_SECRET_KEY no definida: usando clave efímera de DESARROLLO. "
                    "Las sesiones se invalidarán al reiniciar. No usar así en producción.")
    else:
        raise RuntimeError(
            "FLASK_SECRET_KEY no está definida. Define esta variable de entorno "
            "antes de arrancar el servidor (ver .env.example). "
            "Genera una con: python -c \"import secrets; print(secrets.token_hex(32))\""
        )

app.config['DEBUG']              = _DEBUG_MODE
app.config['JSON_AS_ASCII']      = False
app.config['UPLOAD_FOLDER']      = 'static/data'
app.config['MAX_CONTENT_LENGTH'] = 500 * 1024 * 1024
app.secret_key = _secret

# Cookies de sesión más seguras
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE']   = not _DEBUG_MODE  # solo HTTPS fuera de desarrollo

# SQLite (historial, sesiones de obstáculos, capa compartida)
app.config['SQLALCHEMY_DATABASE_URI']        = os.environ.get('SQLALCHEMY_DATABASE_URI', 'sqlite:///georuta.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

os.makedirs('static/data', exist_ok=True)
os.makedirs('templates', exist_ok=True)

# ==================== Extensiones y blueprints ====================
db.init_app(app)
socketio.init_app(app)

for _bp in (paginas_bp, auth_bp, vias_bp, puntos_bp, portales_bp, rutas_bp,
            calendario_bp, historial_bp, eventos_bp, obstaculos_bp,
            sockets_bp, ogc_bp, eventos_compartidos_bp, tabla_bp, tabla_admin_bp):
    app.register_blueprint(_bp)

# Crear tablas si no existen (idempotente, no destruye datos)
with app.app_context():
    db.create_all()
    models.migrar_esquema()      # columnas nuevas en tablas que ya existían (p. ej. modificado_por)


# ==================== Errores ====================
@app.errorhandler(404)
def not_found(e):
    return jsonify({'error': 'Recurso no encontrado'}), 404


@app.errorhandler(500)
def server_error(e):
    log.exception("Error 500 no controlado")
    return jsonify({'error': 'Error interno del servidor'}), 500


# Conectar MongoDB al importar el módulo
_conectar_mongo()


# ==================== Arranque ====================
if __name__ == '__main__':
    local_ip = 'localhost'
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(('8.8.8.8', 80))
        local_ip = s.getsockname()[0]
        s.close()
    except Exception:
        pass

    _host = os.environ.get('FLASK_HOST', '127.0.0.1')
    _port = int(os.environ.get('FLASK_PORT', 5000))

    log.info("Servidor GIS Puerto Lumbreras → http://%s:%s", _host, _port)
    if _host == '0.0.0.0':
        log.info("También accesible en la red local: http://%s:%s", local_ip, _port)
    if _DEBUG_MODE:
        log.warning("MODO DEBUG ACTIVO: no usar en producción ni exponer a red pública.")

    _src_portal = os.path.join(os.path.dirname(__file__), 'Num_portal.geojson')
    _dst_portal = os.path.join('static', 'data', 'Num_portal.geojson')
    if os.path.exists(_src_portal) and not os.path.exists(_dst_portal):
        shutil.copy2(_src_portal, _dst_portal)
        log.info("Num_portal.geojson copiado a static/data/")

    cargar_capas_arranque()
    from sincronizar_db import iniciar as iniciar_sync_db
    # Con el recargador de Flask, solo el proceso hijo debe lanzar el hilo
    if not _DEBUG_MODE or os.environ.get('WERKZEUG_RUN_MAIN') == 'true':
        iniciar_sync_db(float(os.environ.get('DB_SYNC_HORAS', '24')))

    socketio.run(app, host=_host, port=_port, debug=_DEBUG_MODE, use_reloader=_DEBUG_MODE)
