"""Fase 5: /acceso (next, tab) y administración de usuarios (/usuarios y /api/admin/usuarios*).

MongoDB se sustituye por una colección en memoria (mongo_falso.py): no se toca la base real."""
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

from mongo_falso import ColeccionFalsa


@pytest.fixture()
def app(monkeypatch):
    from app import app as aplicacion
    import auth_utils
    from extensions import db
    from models import HistorialRuta, SesionObstaculos
    col = ColeccionFalsa()
    monkeypatch.setattr(auth_utils, '_col_usuarios', col)
    monkeypatch.setattr(auth_utils, '_actividad', {})
    aplicacion.config['_col'] = col
    with aplicacion.app_context():
        HistorialRuta.query.delete(); SesionObstaculos.query.delete(); db.session.commit()
    yield aplicacion
    with aplicacion.app_context():
        HistorialRuta.query.delete(); SesionObstaculos.query.delete(); db.session.commit()


def _alta(app, username, rol='registrado', activo=True, password='secreto1', ultimo=None):
    import auth_utils
    res = app.config['_col'].insert_one({
        'username': username, 'email': f'{username}@prueba.es', 'password_hash': auth_utils._hash_password(password),
        'rol': rol, 'activo': activo, 'fecha_registro': datetime(2026, 11, 3, 9, 0), 'ultimo_acceso': ultimo})
    return str(res.inserted_id)


def _entrar(app, username, password='secreto1'):
    c = app.test_client()
    r = c.post('/api/auth/entrar', json={'email': f'{username}@prueba.es', 'password': password})
    assert r.status_code == 200, r.get_json()
    return c


@pytest.fixture()
def admin(app):
    """(cliente con sesión real de admin, id del admin)."""
    yo = _alta(app, 'jefa', 'admin')
    return _entrar(app, 'jefa'), yo


# ── El admin no puede quitarse el rol, desactivarse ni borrarse ─────────────

@pytest.mark.parametrize('variante', [str.lower, str.upper])
def test_admin_no_puede_borrarse(admin, variante):
    c, yo = admin
    r = c.delete(f'/api/admin/usuarios/{variante(yo)}')
    assert r.status_code == 400 and 'propia' in r.get_json()['error']


@pytest.mark.parametrize('variante', [str.lower, str.upper])
@pytest.mark.parametrize('cambio', [{'rol': 'registrado'}, {'rol': ''}, {'rol': None}, {'activo': False}])
def test_admin_no_puede_quitarse_rol_ni_desactivarse(admin, app, variante, cambio):
    c, yo = admin
    r = c.patch(f'/api/admin/usuarios/{variante(yo)}', json=cambio)
    assert r.status_code == 400
    doc = app.config['_col'].find_one({'_id': ObjectId(yo)})
    assert doc['rol'] == 'admin' and doc['activo'] is True


def test_admin_puede_cambiar_su_nombre_y_la_sesion_lo_toma(admin):
    c, yo = admin
    assert c.patch(f'/api/admin/usuarios/{yo}', json={'username': 'jefa2', 'rol': 'admin'}).status_code == 200
    assert c.get('/api/auth/me').get_json()['usuario'] == 'jefa2'


@pytest.mark.parametrize('metodo', ['patch', 'delete'])
@pytest.mark.parametrize('id_malo', ['no-es-un-id', '123', 'z' * 24])
def test_id_no_valido_da_400_y_no_500(admin, metodo, id_malo):
    c, _ = admin
    r = getattr(c, metodo)(f'/api/admin/usuarios/{id_malo}', json={'rol': 'admin'})
    assert r.status_code == 400


def test_usuario_inexistente_da_404(admin):
    c, _ = admin
    otro = str(ObjectId())
    assert c.delete(f'/api/admin/usuarios/{otro}').status_code == 404
    assert c.patch(f'/api/admin/usuarios/{otro}', json={'rol': 'admin'}).status_code == 404


# ── Permisos de la API ──────────────────────────────────────────────────────

@pytest.mark.parametrize('rol', [None, 'invitado', 'registrado'])
def test_api_admin_solo_admin(app, rol):
    victima = _alta(app, 'ana')
    if rol == 'registrado':
        _alta(app, 'luis')
        c = _entrar(app, 'luis')
    else:
        c = app.test_client()
        if rol == 'invitado':
            c.post('/api/auth/entrar', json={'invitado': True})
    assert c.get('/api/admin/usuarios').status_code == 403
    assert c.get('/api/admin/usuarios/online').status_code == 403
    assert c.post('/api/admin/usuarios', json={'username': 'x1x', 'email': 'x@x.es', 'password': '123456'}).status_code == 403
    assert c.patch(f'/api/admin/usuarios/{victima}', json={'rol': 'admin'}).status_code == 403
    assert c.delete(f'/api/admin/usuarios/{victima}').status_code == 403
    assert app.config['_col'].find_one({'_id': ObjectId(victima)})['rol'] == 'registrado'


# ── Alta, edición y borrado ─────────────────────────────────────────────────

def test_alta_con_estado_y_devuelve_id(admin, app):
    c, _ = admin
    r = c.post('/api/admin/usuarios', json={'username': 'nuevo', 'email': 'Nuevo@Prueba.es', 'password': '123456', 'rol': 'admin', 'activo': False})
    assert r.status_code == 200
    doc = app.config['_col'].find_one({'_id': ObjectId(r.get_json()['id'])})
    assert doc['email'] == 'nuevo@prueba.es' and doc['rol'] == 'admin' and doc['activo'] is False
    assert c.post('/api/admin/usuarios', json={'username': 'nuevo', 'email': 'otro@prueba.es', 'password': '123456'}).status_code == 409
    assert c.post('/api/admin/usuarios', json={'username': 'n2', 'email': 'n2@prueba.es', 'password': '123'}).status_code == 400
    assert c.post('/api/admin/usuarios', json={'username': 'n3', 'email': 'n3@prueba.es', 'password': '123456', 'activo': 'no'}).status_code == 400
    assert c.post('/api/admin/usuarios', json=['no', 'es', 'un', 'objeto']).status_code == 400


def test_listado_sin_hash_con_online_y_yo(admin, app):
    c, yo = admin
    _alta(app, 'ana')
    d = c.get('/api/admin/usuarios').get_json()
    assert d['yo'] == yo
    assert all('password_hash' not in u for u in d['usuarios'])
    por_nombre = {u['username']: u for u in d['usuarios']}
    assert por_nombre['jefa']['online'] is True and por_nombre['ana']['online'] is False


def test_borrar_cuenta_borra_su_historial_y_sesion(admin, app):
    from extensions import db
    from models import HistorialRuta, SesionObstaculos
    c, _ = admin
    ana = _alta(app, 'ana')
    with app.app_context():
        db.session.add(HistorialRuta(usuario='ana', origen_label='a', destino_label='b'))
        db.session.add(HistorialRuta(usuario='jefa', origen_label='a', destino_label='b'))
        db.session.add(SesionObstaculos(usuario='ana', datos_json='[]'))
        db.session.commit()
    r = c.delete(f'/api/admin/usuarios/{ana}')
    assert r.status_code == 200 and r.get_json()['historial_borrado'] == 1 and r.get_json()['sesion_borrada'] == 1
    with app.app_context():
        assert HistorialRuta.query.filter_by(usuario='ana').count() == 0
        assert SesionObstaculos.query.filter_by(usuario='ana').count() == 0
        assert HistorialRuta.query.filter_by(usuario='jefa').count() == 1      # lo de otros, intacto
    # Una cuenta nueva con el mismo nombre no hereda nada
    _alta(app, 'ana', password='otra-clave')
    assert _entrar(app, 'ana', 'otra-clave').get('/api/historial').get_json()['rutas'] == []


def test_renombrar_desde_admin_mueve_historial(admin, app):
    from extensions import db
    from models import HistorialRuta
    c, _ = admin
    ana = _alta(app, 'ana')
    with app.app_context():
        db.session.add(HistorialRuta(usuario='ana', origen_label='a', destino_label='b'))
        db.session.commit()
    assert c.patch(f'/api/admin/usuarios/{ana}', json={'username': 'ana_m'}).status_code == 200
    with app.app_context():
        assert HistorialRuta.query.filter_by(usuario='ana_m').count() == 1
        assert HistorialRuta.query.filter_by(usuario='ana').count() == 0


def test_editar_duplicado_da_409(admin, app):
    c, _ = admin
    ana = _alta(app, 'ana')
    _alta(app, 'luis')
    assert c.patch(f'/api/admin/usuarios/{ana}', json={'email': 'luis@prueba.es'}).status_code == 409


# ── La sesión sigue los cambios del admin ───────────────────────────────────

def _caducar_verificacion(c):
    with c.session_transaction() as s:
        s['verificada'] = 0


def test_quitar_rol_admin_a_otro_surte_efecto_sin_salir(admin, app):
    c, _ = admin
    otra = _alta(app, 'otra', 'admin')
    c2 = _entrar(app, 'otra')
    assert c2.get('/api/admin/usuarios').status_code == 200
    assert c.patch(f'/api/admin/usuarios/{otra}', json={'rol': 'registrado'}).status_code == 200
    assert c2.get('/api/admin/usuarios').status_code == 403            # al momento, sin salir
    assert c2.get('/api/auth/me').get_json()['rol'] == 'registrado'


@pytest.mark.parametrize('accion', ['desactivar', 'borrar'])
def test_cuenta_desactivada_o_borrada_pierde_la_sesion_al_momento(admin, app, accion):
    """Sin esperar al intervalo de verificación: el cambio del admin la fuerza."""
    c, _ = admin
    ana = _alta(app, 'ana')
    c2 = _entrar(app, 'ana')
    assert c2.get('/api/historial').status_code == 200
    if accion == 'desactivar':
        assert c.patch(f'/api/admin/usuarios/{ana}', json={'activo': False}).status_code == 200
    else:
        assert c.delete(f'/api/admin/usuarios/{ana}').status_code == 200
    assert c2.get('/api/historial').status_code == 401


def test_sin_cambios_no_se_consulta_mongo_en_cada_peticion(admin, app, monkeypatch):
    c, _ = admin
    _alta(app, 'ana')
    c2 = _entrar(app, 'ana')
    col = app.config['_col']
    llamadas = []
    original = col.find_one
    monkeypatch.setattr(col, 'find_one', lambda *a, **k: llamadas.append(a) or original(*a, **k))
    for _ in range(5):
        c2.get('/api/auth/me')
    assert llamadas == []                      # verificada hace < 30 s y sin cambios del admin


@pytest.mark.parametrize('accion', ['desactivar', 'borrar'])
def test_cuenta_desactivada_o_borrada_pierde_la_sesion(admin, app, accion):
    c, _ = admin
    ana = _alta(app, 'ana')
    c2 = _entrar(app, 'ana')
    assert c2.get('/api/historial').status_code == 200
    if accion == 'desactivar':
        assert c.patch(f'/api/admin/usuarios/{ana}', json={'activo': False}).status_code == 200
    else:
        assert c.delete(f'/api/admin/usuarios/{ana}').status_code == 200
    _caducar_verificacion(c2)
    assert c2.get('/api/historial').status_code == 401
    assert c2.get('/api/auth/me').status_code == 401


# ── «En línea»: actividad real ──────────────────────────────────────────────

def test_en_linea_por_actividad_y_al_salir_deja_de_estarlo(admin, app, monkeypatch):
    import auth_utils
    c, _ = admin
    ana = _alta(app, 'ana', ultimo=datetime.utcnow() - timedelta(minutes=1))   # antes contaba como en línea
    online = lambda: {u['username']: u['online'] for u in c.get('/api/admin/usuarios/online').get_json()['usuarios']}
    assert online()['ana'] is False
    c2 = _entrar(app, 'ana')
    assert online()['ana'] is True
    entradas = c.get('/api/admin/usuarios/online').get_json()['usuarios']
    assert any(u['id'] == ana for u in entradas)
    # sin actividad en SEGUNDOS_EN_LINEA → fuera
    monkeypatch.setitem(auth_utils._actividad, ana, auth_utils._actividad[ana] - auth_utils.SEGUNDOS_EN_LINEA - 1)
    assert online()['ana'] is False
    c2.get('/api/auth/me')                     # cualquier petición la vuelve a marcar
    assert online()['ana'] is True
    c2.post('/api/auth/salir')
    assert online()['ana'] is False


# ── Páginas ─────────────────────────────────────────────────────────────────

def test_pagina_usuarios_admin(admin):
    c, _ = admin
    html = c.get('/usuarios').get_data(as_text=True)
    for x in ('id="v3-usr-stats"', 'id="v3-usr-buscar"', 'id="v3-usr-rol"', 'id="v3-usr-estado"', 'id="v3-usr-panel"',
              'id="v3-usr-dlg-borrar"', 'v3-usuarios.js', 'Volver al mapa', 'Cuentas'):
        assert x in html


def test_pagina_acceso_muro_y_formulario(app):
    html = app.test_client().get('/acceso?tab=crear').get_data(as_text=True)
    assert 'class="v3-acceso-muro"' in html and 'rgba' not in html.split('v3-acceso-muro')[0][-200:]
    for logo in ('upm_oscuro.png', 'etsitgc_oscuro.png', 'twiner_oscuro.png', 'miciu_ue_aei_oscuro.png'):
        assert logo in html
    assert 'Entrar como invitado' in html and 'data-tab="crear"' in html
    assert 'class="v3-cabecera"' not in html                      # pantalla completa, como la maqueta


@pytest.mark.parametrize('destino,esperado', [
    ('/tabla?capa=vias', '/tabla?capa=vias'),
    ('/\t/evil.example', '/v3'),
    ('/\n/evil.example', '/v3'),
    ('/ /evil.example', '/v3'),
    ('/acceso?next=//evil.example', '/v3'),
    ('/' + 'a' * 600, '/v3'),
])
def test_acceso_next_solo_rutas_internas(app, destino, esperado):
    html = app.test_client().get('/acceso', query_string={'next': destino}).get_data(as_text=True)
    assert f'"next": "{esperado}"' in html
