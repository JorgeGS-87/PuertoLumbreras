"""
models.py
Modelos SQLAlchemy de GeoRuta: historial de rutas, sesión de obstáculos
privada por usuario, y obstáculos de la capa compartida en tiempo real.
Extraído de app.py como parte de la reorganización en blueprints (paso 2/9).
"""
from datetime import datetime
from extensions import db


class HistorialRuta(db.Model):
    """Una ruta calculada por un usuario registrado."""
    __tablename__ = 'historial_rutas'

    id            = db.Column(db.Integer,    primary_key=True)
    usuario       = db.Column(db.String(64), nullable=False, index=True)
    fecha         = db.Column(db.DateTime,   default=datetime.utcnow)
    origen_label  = db.Column(db.String(256))
    destino_label = db.Column(db.String(256))
    tiempo_min    = db.Column(db.Float)
    distancia_km  = db.Column(db.Float)
    vehiculo      = db.Column(db.String(32))
    origen_lat    = db.Column(db.Float)
    origen_lng    = db.Column(db.Float)
    destino_lat   = db.Column(db.Float)
    destino_lng   = db.Column(db.Float)
    geojson_ruta  = db.Column(db.Text)   # GeoJSON serializado como string


class SesionObstaculos(db.Model):
    """Último estado de obstáculos guardado por un usuario."""
    __tablename__ = 'sesion_obstaculos'

    id           = db.Column(db.Integer,    primary_key=True)
    usuario      = db.Column(db.String(64), nullable=False, unique=True, index=True)
    guardado_en  = db.Column(db.DateTime,   default=datetime.utcnow, onupdate=datetime.utcnow)
    datos_json   = db.Column(db.Text,       nullable=False)
    confirmado   = db.Column(db.Boolean,    default=False)


class ObstaculoCompartido(db.Model):
    """Obstáculo de la capa compartida, editable por todos los registrados/admin en tiempo real."""
    __tablename__ = 'obstaculos_compartidos'

    id            = db.Column(db.Integer,     primary_key=True)
    obs_id        = db.Column(db.String(64),  nullable=True)
    lat           = db.Column(db.Float,       nullable=False)
    lng           = db.Column(db.Float,       nullable=False)
    nivel_val     = db.Column(db.Integer,     nullable=False, default=1)
    portal        = db.Column(db.String(256), nullable=True,  default='')
    autor         = db.Column(db.String(64),  nullable=False)
    creado_en     = db.Column(db.DateTime,    default=datetime.utcnow)
    modificado_en = db.Column(db.DateTime,    default=datetime.utcnow, onupdate=datetime.utcnow)