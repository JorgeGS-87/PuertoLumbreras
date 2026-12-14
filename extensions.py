"""
extensions.py
Instancias de extensiones Flask compartidas entre app.py y los módulos
que se vayan extrayendo (models.py, futuros blueprints...).
Vive aparte para evitar imports circulares: tanto app.py como models.py
importan `db` desde aquí, en vez de que uno dependa del otro.
"""
import os
from urllib.parse import urlsplit

from flask_sqlalchemy import SQLAlchemy
from flask_socketio import SocketIO


def _origenes_extra():
    """Orígenes adicionales admitidos en el socket (variable SOCKETIO_ORIGENES,
    separados por comas, p. ej. https://georuta.ejemplo.es)."""
    return {o.strip().rstrip('/').lower()
            for o in os.environ.get('SOCKETIO_ORIGENES', '').split(',') if o.strip()}


def origen_socket_permitido(origen, environ=None):
    """Socket.IO solo acepta conexiones de navegador desde la propia web
    (mismo host que la petición, también detrás del túnel, que conserva el Host
    o lo indica en X-Forwarded-Host) o desde SOCKETIO_ORIGENES. Así otra web no
    puede abrir un socket con la cookie de sesión de un usuario. Sin cabecera
    Origin (clientes que no son navegador) engineio no aplica la comprobación."""
    if not origen:
        return True
    origen = origen.strip().rstrip('/').lower()
    if origen in _origenes_extra():
        return True
    environ = environ or {}
    hosts = {environ.get('HTTP_HOST', '').strip().lower()}
    reenviado = environ.get('HTTP_X_FORWARDED_HOST', '')
    if reenviado:
        hosts.add(reenviado.split(',')[0].strip().lower())
    hosts.discard('')
    return urlsplit(origen).netloc in hosts


db = SQLAlchemy()
socketio = SocketIO(cors_allowed_origins=origen_socket_permitido, async_mode='threading')