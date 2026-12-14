"""Paneles de la v3 (fase 4): historial con nombres de calle y vehículo + emergencia
sin cambiar el formato de v1, permisos por rol de lo que usan Capas y Momento
(cargar vías, calendario, POIs) y contenido de Ayuda en /v3."""
import geopandas as gpd
import pytest
from shapely.geometry import Point

USUARIOS = {'invitado': 'Invitado', 'registrado': 'ana', 'admin': 'admin'}


@pytest.fixture()
def app():
    from app import app as aplicacion
    from extensions import db
    from models import HistorialRuta
    with aplicacion.app_context():
        HistorialRuta.query.delete()
        db.session.commit()
    yield aplicacion
    with aplicacion.app_context():
        HistorialRuta.query.delete()
        db.session.commit()


@pytest.fixture()
def portales(monkeypatch):
    """Dos portales de prueba en lugar de la capa real."""
    import state
    gdf = gpd.GeoDataFrame({
        'tipo_vial': ['CALLE', 'AVENIDA'], 'nombre_via': ['MAYOR', 'DE JUAN CARLOS I'],
        'numero': ['10.0', None],
        'geometry': [Point(-1.81000, 37.56000), Point(-1.80500, 37.55500)],
    }, crs='EPSG:4326')
    monkeypatch.setattr(state, 'portales_gdf', gdf)
    return gdf


def _cliente(app, rol=None, usuario=None):
    c = app.test_client()
    if rol:
        with c.session_transaction() as s:
            s['autenticado'] = True
            s['rol'] = rol
            s['invitado'] = rol == 'invitado'
            s['usuario'] = usuario or USUARIOS[rol]
    return c


def _entrada(origen_label, o, d, vehiculo='coche', georuta=None):
    geo = {'type': 'Feature', 'geometry': {'type': 'LineString', 'coordinates': [[o[1], o[0]], [d[1], d[0]]]},
           'properties': {'tiempo_minutos': 2.5}}
    if georuta:
        geo['properties']['georuta'] = georuta
    return {'origen_label': origen_label, 'destino_label': f'{d[0]:.5f}, {d[1]:.5f}', 'tiempo_min': 2.5,
            'distancia_km': 1.2, 'vehiculo': vehiculo, 'origen_coords': list(o), 'destino_coords': list(d),
            'geojson_ruta': geo}


# ── Historial ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize('rol', [None, 'invitado'])
def test_historial_solo_con_cuenta(app, rol):
    c = _cliente(app, rol)
    assert c.get('/api/historial').status_code == 401
    assert c.post('/api/historial/guardar', json=_entrada('a', (37.56, -1.81), (37.555, -1.805))).status_code == 401


def test_historial_nombres_de_calle_para_coordenadas(app, portales):
    c = _cliente(app, 'registrado')
    # Etiqueta antigua de v1 (coordenadas) → nombre de la calle más cercana
    assert c.post('/api/historial/guardar', json=_entrada('37.56001, -1.81001', (37.56001, -1.81001), (37.55500, -1.80500))).status_code == 200
    r = c.get('/api/historial').get_json()['rutas'][0]
    assert r['origen_nombre'] == 'Calle Mayor, 10'
    assert r['destino_nombre'] == 'Avenida De Juan Carlos I'
    assert r['origen_label'] == '37.56001, -1.81001'          # la BD no se reescribe


def test_historial_conserva_etiquetas_con_nombre_y_lejanas(app, portales):
    c = _cliente(app, 'registrado')
    c.post('/api/historial/guardar', json=_entrada('Centro de Salud', (37.56, -1.81), (37.70, -1.70)))
    r = c.get('/api/historial').get_json()['rutas'][0]
    assert r['origen_nombre'] == 'Centro de Salud'             # ya tenía nombre
    assert r['destino_nombre'] == '37.70000, -1.70000'         # sin portal a menos de 60 m


def test_historial_sin_portales_cargados(app, monkeypatch):
    import state
    monkeypatch.setattr(state, 'portales_gdf', None)
    c = _cliente(app, 'registrado')
    c.post('/api/historial/guardar', json=_entrada('37.56, -1.81', (37.56, -1.81), (37.555, -1.805)))
    assert c.get('/api/historial').get_json()['rutas'][0]['origen_nombre'] == '37.56, -1.81'


def test_historial_vehiculo_y_emergencia_sin_cambiar_formato_v1(app):
    c = _cliente(app, 'registrado')
    georuta = {'vehiculo': 'camion', 'emergencia': True, 'opciones': {'vel': True, 'giros': False, 'sentido': True}}
    c.post('/api/historial/guardar', json=_entrada('A', (37.56, -1.81), (37.555, -1.805), 'emergencia', georuta))
    r = c.get('/api/historial').get_json()['rutas'][0]
    assert r['vehiculo'] == 'emergencia'                       # lo que entiende v1
    assert r['geojson_ruta']['properties']['georuta'] == georuta   # camión + emergencia, para la v3
    # Las claves de v1 siguen todas
    for k in ('id', 'fecha', 'origen_label', 'destino_label', 'tiempo_min', 'distancia_km', 'vehiculo',
              'origen_coords', 'destino_coords', 'geojson_ruta'):
        assert k in r


def test_historial_aislado_por_usuario(app):
    _cliente(app, 'registrado', 'ana').post('/api/historial/guardar', json=_entrada('A', (37.56, -1.81), (37.555, -1.805)))
    assert _cliente(app, 'registrado', 'luis').get('/api/historial').get_json()['rutas'] == []
    assert len(_cliente(app, 'admin').get('/api/historial').get_json()['rutas']) == 0


def test_nombre_calle_cercana_formato(portales):
    from historial_bp import nombre_calle_cercana
    assert nombre_calle_cercana(37.56, -1.81) == 'Calle Mayor, 10'
    assert nombre_calle_cercana(37.70, -1.70) is None


# ── Permisos de lo que usan Capas y Momento ─────────────────────────────────

@pytest.mark.parametrize('rol, codigo', [(None, 401), ('invitado', 403), ('registrado', 403)])
def test_calendario_solo_admin(app, rol, codigo):
    assert _cliente(app, rol).post('/api/calendario', json={'dias': {}}).status_code == codigo


@pytest.mark.parametrize('rol, codigo', [(None, 401), ('invitado', 403), ('registrado', 403)])
def test_cargar_vias_solo_admin(app, rol, codigo):
    assert _cliente(app, rol).post('/api/cargar-vias', data={}).status_code == codigo


@pytest.mark.parametrize('rol, codigo', [(None, 401), ('invitado', 403)])
def test_colocar_poi_no_invitado(app, rol, codigo):
    c = _cliente(app, rol)
    assert c.post('/api/añadir-poi', json={'lat': 37.56, 'lon': -1.81, 'nombre': 'x', 'tipo': 'Otro'}).status_code == codigo
    assert c.post('/api/eliminar-poi', json={'idx': 0}).status_code == codigo


def test_colocar_poi_registrado(app):
    import state
    from puntos_bp import _MANUAL_LAYER
    antes = state.PuntosDinteres_dic.get(_MANUAL_LAYER)
    c = _cliente(app, 'registrado')
    try:
        r = c.post('/api/añadir-poi', json={'lat': 37.56, 'lon': -1.81, 'nombre': 'Prueba v3', 'tipo': 'Otro', 'poi_id': 'PRUEBA-V3'})
        assert r.status_code == 200
        assert c.post('/api/eliminar-poi', json={'poi_id': 'PRUEBA-V3'}).status_code == 200
    finally:
        if antes is None:
            state.PuntosDinteres_dic.pop(_MANUAL_LAYER, None)
        else:
            state.PuntosDinteres_dic[_MANUAL_LAYER] = antes


# ── /v3: paneles y créditos ─────────────────────────────────────────────────

def test_v3_paneles_y_creditos(app, monkeypatch):
    monkeypatch.delenv('TRAFICO_PROVEEDOR', raising=False)
    html = _cliente(app).get('/v3').get_data(as_text=True)
    assert 'Proyecto PID2023-149468NB-I00 financiado por MICIU/AEI/10.13039/501100011033 y por FEDER, UE' in html
    for logo in ('upm_oscuro.png', 'etsitgc_oscuro.png', 'twiner_oscuro.png', 'miciu_ue_aei_oscuro.png'):
        assert f'img/oficiales/v3/{logo}' in html
    for texto in ('OpenStreetMap', 'CartoCiudad', 'PNOA', 'Esri', 'Mapa base IGN', 'OpenTopoMap', 'jorge.gsanz@alumnos.upm.es'):
        assert texto in html
    assert 'TomTom' not in html                                # sin tráfico real configurado
    for js in ('js/temporal/time.js', 'v3-momento-reglas.js', 'v3-capas.js', 'v3-momento.js', 'v3-historial.js', 'v3-ayuda.js'):
        assert js in html
    assert 'data-pendiente="Créditos' not in html and 'data-pendiente="Cargar vías' not in html


def test_v3_atribucion_tomtom_solo_si_esta_activo(app, monkeypatch):
    monkeypatch.setenv('TRAFICO_PROVEEDOR', 'tomtom')
    monkeypatch.setenv('TOMTOM_API_KEY', 'clave-de-prueba')
    assert '© TomTom' in _cliente(app).get('/v3').get_data(as_text=True)
    monkeypatch.setenv('TOMTOM_API_KEY', '')
    assert 'TomTom' not in _cliente(app).get('/v3').get_data(as_text=True)


@pytest.mark.parametrize('ruta', ['/static/data/GeoRuta_Anexo_A_Manual_Usuario.pptx',
                                  '/static/img/oficiales/v3/miciu_ue_aei_oscuro.png'])
def test_documentos_y_logos_se_sirven(app, ruta):
    r = _cliente(app).get(ruta)
    assert r.status_code == 200
    r.close()
