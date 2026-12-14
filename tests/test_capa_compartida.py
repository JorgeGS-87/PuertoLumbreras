"""Obstáculos y eventos (fase 3): permisos por rol en la API y en el socket de la
capa compartida, aislamiento entre lo privado (sesión de cada usuario) y la capa
compartida, autor y último cambio, migración de la columna nueva y origen del socket."""
import os
import sqlite3
import tempfile

import pytest

USUARIOS = {'invitado': 'Invitado', 'registrado': 'ana', 'admin': 'admin'}


@pytest.fixture()
def app():
    from app import app as aplicacion
    from extensions import db
    from models import ObstaculoCompartido, SesionObstaculos
    with aplicacion.app_context():
        ObstaculoCompartido.query.delete()
        SesionObstaculos.query.delete()
        db.session.commit()
    yield aplicacion
    with aplicacion.app_context():
        ObstaculoCompartido.query.delete()
        SesionObstaculos.query.delete()
        db.session.commit()


def _cliente(app, rol=None, usuario=None):
    c = app.test_client()
    if rol:
        with c.session_transaction() as s:
            s['autenticado'] = True
            s['rol'] = rol
            s['invitado'] = rol == 'invitado'
            s['usuario'] = usuario or USUARIOS[rol]
    return c


def _socket(app, rol=None, usuario=None):
    from extensions import socketio
    http = _cliente(app, rol, usuario)
    return socketio.test_client(app, flask_test_client=http), http


def _recibidos(ws, nombre):
    return [m['args'][0] for m in ws.get_received() if m['name'] == nombre]


def _filas(app):
    from models import ObstaculoCompartido
    with app.app_context():
        return ObstaculoCompartido.query.order_by(ObstaculoCompartido.id).all()


OBS = {'lat': 37.5600, 'lng': -1.8100, 'nivel': 2, 'obs_id': 'OBS-1', 'portal': 'Calle Mayor'}


# ── REST: lectura de la capa compartida ─────────────────────────────────────

@pytest.mark.parametrize('rol, codigo', [(None, 401), ('invitado', 401), ('registrado', 200), ('admin', 200)])
def test_leer_capa_compartida_por_rol(app, rol, codigo):
    assert _cliente(app, rol).get('/api/obstaculos-compartidos').status_code == codigo


# ── Socket: crear, mover y borrar según el rol ──────────────────────────────

@pytest.mark.parametrize('rol', [None, 'invitado'])
def test_invitado_no_puede_tocar_la_capa_compartida(app, rol):
    otro, _ = _socket(app, 'registrado', 'luis')
    ws, _ = _socket(app, rol)
    r = ws.emit('obs_compartido_crear', dict(OBS), callback=True)
    assert r['ok'] is False and 'registrados' in r['error']
    assert _filas(app) == []
    assert _recibidos(otro, 'obs_compartido_nuevo') == []

    # Un obstáculo que existe tampoco se puede mover ni borrar
    ana, _ = _socket(app, 'registrado')
    bd_id = ana.emit('obs_compartido_crear', dict(OBS), callback=True)['obstaculo']['id']
    for evento, datos in (('obs_compartido_mover', {'id': bd_id, 'lat': 37.561, 'lng': -1.811, 'nivel': 3}),
                          ('obs_compartido_eliminar', {'id': bd_id})):
        r = ws.emit(evento, datos, callback=True)
        assert r['ok'] is False
    fila = _filas(app)[0]
    assert (fila.lat, fila.nivel_val, fila.modificado_por) == (OBS['lat'], 2, None)
    for c in (otro, ana, ws):
        c.disconnect()


def test_invitado_no_recibe_los_cambios_de_la_capa(app):
    inv, _ = _socket(app, 'invitado')
    ana, _ = _socket(app, 'registrado')
    assert ana.emit('obs_compartido_crear', dict(OBS), callback=True)['ok']
    assert _recibidos(inv, 'obs_compartido_nuevo') == []
    inv.disconnect(); ana.disconnect()


def test_registrado_crea_y_los_demas_lo_reciben(app):
    ana, _ = _socket(app, 'registrado')
    luis, _ = _socket(app, 'registrado', 'luis')
    jefa, _ = _socket(app, 'admin')
    r = ana.emit('obs_compartido_crear', dict(OBS), callback=True)
    assert r['ok'] is True
    o = r['obstaculo']
    assert (o['obs_id'], o['nivel'], o['portal'], o['autor'], o['modificado_por']) == ('OBS-1', 2, 'Calle Mayor', 'ana', None)
    assert o['creado_en'].endswith('Z')
    for c in (luis, jefa, ana):           # también quien lo creó (así lo pinta)
        assert _recibidos(c, 'obs_compartido_nuevo') == [o]
    for c in (ana, luis, jefa):
        c.disconnect()


@pytest.mark.parametrize('datos, error', [
    ({'lat': 40.4, 'lng': -3.7, 'nivel': 1}, 'Posición'),                   # fuera de la zona
    ({'lat': 37.56, 'lng': -1.81, 'nivel': 4}, 'nivel'),
    ({'lat': 'x', 'lng': -1.81, 'nivel': 1}, 'Posición'),
    ({'lat': 37.56, 'lng': -1.81, 'nivel': 1, 'obs_id': 'a b<c>'}, 'ID'),
    ('no es un objeto', 'Datos'),
])
def test_crear_valida_los_datos(app, datos, error):
    ana, _ = _socket(app, 'registrado')
    r = ana.emit('obs_compartido_crear', datos, callback=True)
    assert r['ok'] is False and error in r['error']
    assert _filas(app) == []
    ana.disconnect()


def test_otro_registrado_mueve_y_se_guarda_quien_y_cuando(app):
    ana, _ = _socket(app, 'registrado')
    luis, _ = _socket(app, 'registrado', 'luis')
    bd_id = ana.emit('obs_compartido_crear', dict(OBS), callback=True)['obstaculo']['id']
    luis.get_received(); ana.get_received()
    r = luis.emit('obs_compartido_mover', {'id': bd_id, 'lat': 37.5610, 'lng': -1.8110, 'nivel': 3, 'portal': 'Calle Cruz'},
                  callback=True)
    assert r['ok'] is True
    o = r['obstaculo']
    assert (o['autor'], o['modificado_por'], o['nivel'], o['portal']) == ('ana', 'luis', 3, 'Calle Cruz')
    assert o['modificado_en'].endswith('Z')
    assert _recibidos(ana, 'obs_compartido_actualizado') == [o]
    fila = _filas(app)[0]
    assert (fila.autor, fila.modificado_por, fila.lat, fila.nivel_val) == ('ana', 'luis', 37.5610, 3)

    # Un cambio no válido no se aplica a medias
    r = luis.emit('obs_compartido_mover', {'id': bd_id, 'lat': 37.5620, 'lng': 99, 'nivel': 1}, callback=True)
    assert r['ok'] is False
    fila = _filas(app)[0]
    assert (fila.lat, fila.nivel_val) == (37.5610, 3)
    ana.disconnect(); luis.disconnect()


def test_borrar_y_obstaculo_inexistente(app):
    ana, _ = _socket(app, 'registrado')
    jefa, _ = _socket(app, 'admin')
    bd_id = ana.emit('obs_compartido_crear', dict(OBS), callback=True)['obstaculo']['id']
    jefa.get_received()
    assert jefa.emit('obs_compartido_eliminar', {'id': bd_id}, callback=True) == {'ok': True, 'id': bd_id}
    assert _recibidos(ana, 'obs_compartido_eliminado') == [{'id': bd_id}]
    assert _filas(app) == []
    for evento, datos in (('obs_compartido_eliminar', {'id': bd_id}),
                          ('obs_compartido_mover', {'id': bd_id, 'lat': 37.56, 'lng': -1.81})):
        r = ana.emit(evento, datos, callback=True)
        assert r['ok'] is False and 'ya no existe' in r['error']
    ana.disconnect(); jefa.disconnect()


def test_v1_sin_callback_sigue_funcionando(app):
    """v1 emite sin callback: el servidor guarda y difunde igual que antes."""
    ana, _ = _socket(app, 'registrado')
    ana.emit('obs_compartido_crear', dict(OBS))
    assert len(_filas(app)) == 1
    assert len(_recibidos(ana, 'obs_compartido_nuevo')) == 1
    ana.disconnect()


# ── Privado (sesión de cada usuario) frente a compartido ────────────────────

PRIVADOS = [{'lat': 37.5590, 'lng': -1.8090, 'obstruccion': 0.99, 'obsId': 'MIO', 'portal': 'Calle Lorca'}]


@pytest.mark.parametrize('rol', [None, 'invitado'])
def test_invitado_no_guarda_sesion_privada(app, rol):
    c = _cliente(app, rol)
    assert c.post('/api/sesion/guardar-obstaculos', json={'obstaculos': PRIVADOS}).status_code == 401
    assert c.get('/api/sesion/recuperar-obstaculos').get_json() == {'pendiente': False}


def test_privados_aislados_por_usuario_y_fuera_de_la_capa(app):
    ana = _cliente(app, 'registrado')
    luis = _cliente(app, 'registrado', 'luis')
    assert ana.post('/api/sesion/guardar-obstaculos', json={'obstaculos': PRIVADOS}).get_json()['total'] == 1
    assert luis.get('/api/sesion/recuperar-obstaculos').get_json() == {'pendiente': False}
    d = ana.get('/api/sesion/recuperar-obstaculos').get_json()
    assert d['pendiente'] is True and d['obstaculos'] == PRIVADOS
    # Lo privado nunca llega a la capa compartida…
    assert ana.get('/api/obstaculos-compartidos').get_json() == {'obstaculos': []}
    # …ni lo compartido a la sesión privada
    ws, _ = _socket(app, 'registrado', 'luis')
    assert ws.emit('obs_compartido_crear', dict(OBS), callback=True)['ok']
    assert luis.get('/api/sesion/recuperar-obstaculos').get_json() == {'pendiente': False}
    assert ana.get('/api/sesion/recuperar-obstaculos').get_json()['obstaculos'] == PRIVADOS
    ws.disconnect()


# ── Eventos: importar y exportar solo admin ─────────────────────────────────

EVENTO = {'nombre': 'Mercado', 'vertices': [[-1.811, 37.559], [-1.809, 37.559], [-1.809, 37.561]],
          'fecha_inicio': '2026-12-14T10:00', 'fecha_fin': '2026-12-14T12:00', 'afluencia': 67, 'duracion': 2}


@pytest.mark.parametrize('rol, codigo', [(None, 401), ('invitado', 403), ('registrado', 403)])
def test_eventos_importar_exportar_solo_admin(app, rol, codigo):
    c = _cliente(app, rol)
    assert c.post('/api/exportar-eventos', json={'eventos': [EVENTO]}).status_code == codigo
    assert c.post('/api/importar-eventos', data={}).status_code == codigo


def test_admin_exporta_eventos(app):
    r = _cliente(app, 'admin').post('/api/exportar-eventos', json={'eventos': [EVENTO], 'formato': 'gpkg'})
    assert r.status_code == 200 and r.data[:15] == b'SQLite format 3'


@pytest.mark.parametrize('rol, codigo', [(None, 401), ('invitado', 403)])
def test_obstaculos_importar_exportar_no_invitado(app, rol, codigo):
    c = _cliente(app, rol)
    assert c.post('/api/exportar-obstaculos', json={'obstaculos': [{'lat': 37.56, 'lon': -1.81}]}).status_code == codigo
    assert c.post('/api/exportar-obstaculos-csv', json={'obstaculos': []}).status_code == codigo


# ── Migración: columna modificado_por en una base de datos anterior ─────────

def test_migracion_anade_modificado_por_sin_perder_datos():
    from flask import Flask
    from sqlalchemy import inspect
    from extensions import db
    from models import ObstaculoCompartido, migrar_esquema

    carpeta = tempfile.mkdtemp()
    ruta = os.path.join(carpeta, 'antigua.db')
    con = sqlite3.connect(ruta)       # esquema de antes de la fase 3
    con.execute('CREATE TABLE obstaculos_compartidos (id INTEGER PRIMARY KEY, obs_id VARCHAR(64), lat FLOAT NOT NULL, '
                'lng FLOAT NOT NULL, nivel_val INTEGER NOT NULL, portal VARCHAR(256), autor VARCHAR(64) NOT NULL, '
                'creado_en DATETIME, modificado_en DATETIME)')
    con.execute("INSERT INTO obstaculos_compartidos (obs_id, lat, lng, nivel_val, portal, autor) "
                "VALUES ('VIEJO', 37.56, -1.81, 2, '', 'ana')")
    con.commit(); con.close()

    otra = Flask('migracion')
    otra.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + ruta.replace('\\', '/')
    db.init_app(otra)
    with otra.app_context():
        migrar_esquema()
        migrar_esquema()              # idempotente
        columnas = {c['name'] for c in inspect(db.engine).get_columns('obstaculos_compartidos')}
        assert 'modificado_por' in columnas
        fila = ObstaculoCompartido.query.one()
        assert (fila.obs_id, fila.autor, fila.modificado_por) == ('VIEJO', 'ana', None)
        db.engine.dispose()


# ── Origen del socket ───────────────────────────────────────────────────────

def test_origen_socket(monkeypatch):
    from extensions import origen_socket_permitido as ok
    env = {'HTTP_HOST': 'localhost:5000'}
    monkeypatch.delenv('SOCKETIO_ORIGENES', raising=False)
    assert ok('http://localhost:5000', env)
    assert ok(None, env)                                          # sin Origin: no es un navegador
    assert not ok('http://localhost:5001', env)
    assert not ok('https://malo.example', env)
    tunel = {'HTTP_HOST': 'abc.trycloudflare.com'}
    assert ok('https://abc.trycloudflare.com', tunel)            # el túnel conserva el Host
    assert not ok('https://otro.trycloudflare.com', tunel)
    # X-Forwarded-Host solo se cree si la conexión viene de la propia máquina (cloudflared)
    for ip in ('127.0.0.1', '::1', '::ffff:127.0.0.1'):
        assert ok('https://abc.trycloudflare.com', {'HTTP_HOST': 'localhost:5000', 'REMOTE_ADDR': ip,
                                                    'HTTP_X_FORWARDED_HOST': 'abc.trycloudflare.com'})
    for ip in ('192.168.1.20', '10.0.0.5', ''):
        assert not ok('https://abc.trycloudflare.com', {'HTTP_HOST': 'localhost:5000', 'REMOTE_ADDR': ip,
                                                        'HTTP_X_FORWARDED_HOST': 'abc.trycloudflare.com'})
    assert not ok('https://otro.trycloudflare.com', {'HTTP_HOST': 'abc.trycloudflare.com', 'REMOTE_ADDR': '127.0.0.1',
                                                     'HTTP_X_FORWARDED_HOST': 'abc.trycloudflare.com'})
    monkeypatch.setenv('SOCKETIO_ORIGENES', 'https://georuta.ejemplo.es/, https://otra.ejemplo.es')
    assert ok('https://georuta.ejemplo.es', env) and ok('https://otra.ejemplo.es', env)


@pytest.mark.parametrize('origen, codigo', [('http://localhost', 200), ('https://malo.example', 400)])
def test_socket_rechaza_otros_origenes(app, origen, codigo):
    r = app.test_client().get('/socket.io/?EIO=4&transport=polling', headers={'Origin': origen})
    assert r.status_code == codigo
