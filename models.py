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
    autor         = db.Column(db.String(64),  nullable=False)   # quien lo creó
    creado_en     = db.Column(db.DateTime,    default=datetime.utcnow)
    modificado_en = db.Column(db.DateTime,    default=datetime.utcnow, onupdate=datetime.utcnow)
    modificado_por = db.Column(db.String(64), nullable=True)    # último cambio (None: sin cambios desde que se creó)


class EventoCompartido(db.Model):
    """Evento (zona con horario) guardado en el servidor: lo crea el admin, lo ven
    todos y cuenta en las rutas de todos (v3). La v1 sigue con sus eventos locales.
    vertices_json: [[lat, lon], ...] en EPSG:4258. inicio: hora local de
    Europe/Madrid 'AAAA-MM-DDTHH:MM' (como el resto de horarios de la v3)."""
    __tablename__ = 'eventos_compartidos'

    id             = db.Column(db.Integer,     primary_key=True)
    nombre         = db.Column(db.String(120), nullable=False)
    vertices_json  = db.Column(db.Text,        nullable=False)
    inicio         = db.Column(db.String(16),  nullable=False)
    duracion_h     = db.Column(db.Float,       nullable=False)
    nivel          = db.Column(db.Integer,     nullable=False, default=1)
    autor          = db.Column(db.String(64),  nullable=False)
    creado_en      = db.Column(db.DateTime,    default=datetime.utcnow)
    modificado_en  = db.Column(db.DateTime,    nullable=True)
    modificado_por = db.Column(db.String(64),  nullable=True)


def migrar_esquema():
    """Añade a una base de datos ya existente las columnas nuevas que
    db.create_all() no crea (solo crea tablas que faltan). Idempotente: se
    puede llamar en cada arranque. Las columnas nuevas admiten NULL, así que
    el código anterior (v1) sigue funcionando sin cambios."""
    from sqlalchemy import inspect, text
    columnas_nuevas = {
        'obstaculos_compartidos': {'modificado_por': 'VARCHAR(64)'},
    }
    insp = inspect(db.engine)
    tablas = set(insp.get_table_names())
    for tabla, columnas in columnas_nuevas.items():
        if tabla not in tablas:
            continue
        existentes = {c['name'] for c in insp.get_columns(tabla)}
        for nombre, tipo in columnas.items():
            if nombre not in existentes:
                with db.engine.begin() as con:
                    con.execute(text(f'ALTER TABLE {tabla} ADD COLUMN {nombre} {tipo}'))