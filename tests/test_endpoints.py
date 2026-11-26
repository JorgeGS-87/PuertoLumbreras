import pytest

@pytest.fixture(scope='module')
def client():
    from app import app
    return app.test_client()

@pytest.mark.parametrize('ruta,metodo', [
    ('/api/cargar-vias', 'post'), ('/api/eliminar-vias', 'post'),
    ('/api/recortar-capa', 'post'), ('/api/admin/usuarios', 'get'),
])
def test_endpoints_admin_exigen_sesion(client, ruta, metodo):
    r = getattr(client, metodo)(ruta)
    assert r.status_code in (401, 403)

def test_wfs_typename_invalido_da_400(client):
    r = client.get('/wfs?SERVICE=WFS&REQUEST=GetFeature&TYPENAME=a%22%3E%3Cevil/%3E')
    assert r.status_code == 400

def test_wms_bbox_invalido_da_400_sin_traza(client):
    r = client.get('/wms?SERVICE=WMS&REQUEST=GetMap&LAYERS=vias&BBOX=abc&WIDTH=256&HEIGHT=256')
    assert r.status_code == 400
    assert b'Traceback' not in r.data

def test_calcular_ruta_rechaza_json_invalido(client):
    r = client.post('/api/calcular-ruta', data='no es json', content_type='application/json')
    assert r.status_code in (400, 401, 403, 404)