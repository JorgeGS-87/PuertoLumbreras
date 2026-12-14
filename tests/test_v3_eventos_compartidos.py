"""Eventos guardados en el servidor (fase 6a): los crea, cambia y borra el admin;
los lee cualquiera (también el invitado y sin sesión); validación; autor y último
cambio; aviso por socket a todos los clientes; la v1 no cambia."""
import pytest

USUARIOS = {'invitado': 'Invitado', 'registrado': 'ana', 'admin': 'admin'}
ZONA = [[37.560, -1.812], [37.560, -1.808], [37.563, -1.808], [37.563, -1.812]]
EV = {'nombre': 'Mercado semanal', 'vertices': ZONA, 'inicio': '2026-12-14T09:00', 'duracion': 4, 'nivel': 2}


@pytest.fixture()
def app():
    from app import app as aplicacion
    from extensions import db
    from models import EventoCompartido
    with aplicacion.app_context():
        EventoCompartido.query.delete()
        db.session.commit()
    yield aplicacion
    with aplicacion.app_context():
        EventoCompartido.query.delete()
        db.session.commit()


def _cliente(app, rol=None):
    c = app.test_client()
    if rol:
        with c.session_transaction() as s:
            s.update(autenticado=True, rol=rol, invitado=rol == 'invitado', usuario=USUARIOS[rol])
    return c


def test_admin_crea_y_todos_lo_ven(app):
    r = _cliente(app, 'admin').post('/api/eventos-compartidos', json=EV)
    assert r.status_code == 201
    ev = r.get_json()['evento']
    assert ev['nombre'] == 'Mercado semanal' and ev['autor'] == 'admin' and ev['nivel'] == 2
    assert ev['fin'] == '2026-12-14T13:00' and ev['obstruccion'] == 0.67 and ev['modificado_por'] is None
    for rol in (None, 'invitado', 'registrado', 'admin'):
        lista = _cliente(app, rol).get('/api/eventos-compartidos').get_json()['eventos']
        assert [e['id'] for e in lista] == [ev['id']]


@pytest.mark.parametrize('rol, estado', [(None, 401), ('invitado', 403), ('registrado', 403)])
def test_solo_admin_cambia_eventos(app, rol, estado):
    ev = _cliente(app, 'admin').post('/api/eventos-compartidos', json=EV).get_json()['evento']
    c = _cliente(app, rol)
    assert c.post('/api/eventos-compartidos', json=EV).status_code == estado
    assert c.patch(f'/api/eventos-compartidos/{ev["id"]}', json={'nombre': 'x'}).status_code == estado
    assert c.delete(f'/api/eventos-compartidos/{ev["id"]}').status_code == estado
    assert c.delete('/api/eventos-compartidos?todos=1').status_code == estado
    assert len(_cliente(app).get('/api/eventos-compartidos').get_json()['eventos']) == 1


@pytest.mark.parametrize('cambio', [
    {'nombre': ''}, {'nombre': 'x' * 121}, {'vertices': ZONA[:2]}, {'vertices': [[37.5, -1.8]] * 501},
    {'vertices': [[40.4, -3.7], [40.4, -3.6], [40.5, -3.6]]}, {'vertices': [['a', 'b']] * 3},
    {'inicio': '14/12/2026 09:00'}, {'inicio': '2026-13-40T09:00'}, {'duracion': 0}, {'duracion': 721},
    {'duracion': 'mucho'}, {'nivel': 4}, {'nivel': 1.5}, {'nivel': True},
])
def test_validacion(app, cambio):
    c = _cliente(app, 'admin')
    assert c.post('/api/eventos-compartidos', json=dict(EV, **cambio)).status_code == 400
    assert c.get('/api/eventos-compartidos').get_json()['eventos'] == []


def test_lote_todo_o_nada(app):
    c = _cliente(app, 'admin')
    malo = dict(EV, nivel=9)
    assert c.post('/api/eventos-compartidos', json={'eventos': [EV, malo]}).status_code == 400
    assert c.get('/api/eventos-compartidos').get_json()['eventos'] == []
    r = c.post('/api/eventos-compartidos', json={'eventos': [EV, dict(EV, nombre='Feria')]})
    assert r.status_code == 201 and [e['nombre'] for e in r.get_json()['eventos']] == ['Mercado semanal', 'Feria']
    assert c.post('/api/eventos-compartidos', json={'eventos': [EV] * 201}).status_code == 400
    assert c.post('/api/eventos-compartidos', json=['no', 'objeto']).status_code == 400


def test_editar_guarda_ultimo_cambio(app):
    admin = _cliente(app, 'admin')
    ev = admin.post('/api/eventos-compartidos', json=EV).get_json()['evento']
    r = admin.patch(f'/api/eventos-compartidos/{ev["id"]}', json={'nombre': 'Mercado', 'duracion': 6, 'nivel': '3'})
    d = r.get_json()['evento']
    assert r.status_code == 200 and d['nombre'] == 'Mercado' and d['fin'] == '2026-12-14T15:00' and d['nivel'] == 3
    assert d['autor'] == 'admin' and d['modificado_por'] == 'admin' and d['modificado_en']
    assert d['vertices'] == ZONA
    assert admin.patch(f'/api/eventos-compartidos/{ev["id"]}', json={}).status_code == 400
    assert admin.patch(f'/api/eventos-compartidos/{ev["id"]}', json={'duracion': -1}).status_code == 400
    assert admin.patch('/api/eventos-compartidos/9999', json={'nombre': 'x'}).status_code == 404


def test_borrar_uno_y_todos(app):
    admin = _cliente(app, 'admin')
    ids = [admin.post('/api/eventos-compartidos', json=dict(EV, nombre=f'E{i}')).get_json()['evento']['id'] for i in range(3)]
    assert admin.delete(f'/api/eventos-compartidos/{ids[0]}').get_json() == {'ok': True, 'id': ids[0]}
    assert admin.delete(f'/api/eventos-compartidos/{ids[0]}').status_code == 404
    assert admin.delete('/api/eventos-compartidos').status_code == 400          # falta ?todos=1
    assert admin.delete('/api/eventos-compartidos?todos=1').get_json() == {'ok': True, 'total': 2}
    assert admin.get('/api/eventos-compartidos').get_json()['eventos'] == []


def test_socket_avisa_a_todos_tambien_al_invitado(app):
    from extensions import socketio
    invitado = socketio.test_client(app, flask_test_client=_cliente(app, 'invitado'))
    ana = socketio.test_client(app, flask_test_client=_cliente(app, 'registrado'))
    for ws in (invitado, ana):
        ws.get_received()
    admin = _cliente(app, 'admin')
    ev = admin.post('/api/eventos-compartidos', json=EV).get_json()['evento']
    admin.patch(f'/api/eventos-compartidos/{ev["id"]}', json={'nombre': 'Otro'})
    admin.delete(f'/api/eventos-compartidos/{ev["id"]}')
    admin.post('/api/eventos-compartidos', json=EV)
    admin.delete('/api/eventos-compartidos?todos=1')
    for ws in (invitado, ana):
        nombres = [m['name'] for m in ws.get_received()]
        assert nombres == ['evento_nuevo', 'evento_actualizado', 'evento_eliminado', 'evento_nuevo', 'eventos_vaciados']
        ws.disconnect()


def test_eventos_guardados_valen_para_la_ruta(app):
    """El cliente v3 manda los eventos del servidor con su petición de ruta: el formato
    que devuelve la API es el que acepta /api/calcular-ruta (vértices [lat, lon])."""
    ev = _cliente(app, 'admin').post('/api/eventos-compartidos', json=EV).get_json()['evento']
    from rutas_bp import _eventos_validos
    from datetime import datetime
    validos = _eventos_validos([{'id': f'e{ev["id"]}', 'nombre': ev['nombre'], 'vertices': ev['vertices'],
                                 'obstruccion': ev['obstruccion'], 'inicio': ev['inicio'], 'fin': ev['fin']}],
                               datetime(2026, 12, 14, 10, 0))
    assert len(validos) == 1


def test_v1_sigue_igual(app):
    """La v1 no lee los eventos del servidor: su plantilla no carga la API nueva."""
    html = app.test_client().get('/').get_data(as_text=True)
    assert 'eventos-compartidos' not in html
