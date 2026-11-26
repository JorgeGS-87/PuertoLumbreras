"""
extensions.py
Instancias de extensiones Flask compartidas entre app.py y los módulos
que se vayan extrayendo (models.py, futuros blueprints...).
Vive aparte para evitar imports circulares: tanto app.py como models.py
importan `db` desde aquí, en vez de que uno dependa del otro.
"""
from flask_sqlalchemy import SQLAlchemy
from flask_socketio import SocketIO

db = SQLAlchemy()
socketio = SocketIO(cors_allowed_origins='*', async_mode='threading')