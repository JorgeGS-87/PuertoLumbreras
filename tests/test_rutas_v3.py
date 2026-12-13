"""Formato nuevo de /api/calcular-ruta (v3): vehículo y emergencia por separado, a pie,
alternativas, incidencias (obstáculos y eventos por polígono) e indicaciones."""
import geopandas as gpd
import pytest
from shapely.geometry import LineString

O      = {'lat': 37.55838, 'lon': -1.81129}
D      = {'lat': 37.56300, 'lon': -1.81037}
LEJOS  = {'lat': 37.58000, 'lon': -1.73520}


def _ruta(client, **payload):
    r = client.post('/api/calcular-ruta', json=payload)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _coords(client):
    return _ruta(client, origen=O, destino=D)['ruta']['geometry']['coordinates']


# ── Vehículo y emergencia ────────────────────────────────────────────────────

@pytest.mark.parametrize('nuevo,antiguo', [
    ({'vehiculo': 'coche'},                       {}),
    ({'vehiculo': 'camion'},                      {'tipo_vehiculo': 'camion'}),
    ({'vehiculo': 'coche', 'emergencia': True},   {'emergencia': True}),
    ({'vehiculo': 'camion', 'emergencia': True, 'emerg_sentido': False},
     {'tipo_vehiculo': 'camion', 'emergencia': True, 'emerg_sentido': False}),
    ({'vehiculo': 'emergencia'},                  {'emergencia': True}),     # valor heredado
])
def test_vehiculo_y_emergencia_por_separado(client_rutas, nuevo, antiguo):
    a = _ruta(client_rutas, origen=O, destino=LEJOS, **nuevo)
    b = _ruta(client_rutas, origen=O, destino=LEJOS, **antiguo)
    assert a['ruta'] == b['ruta'] and a['mensaje'] == b['mensaje']
    assert a['vehiculo'] == b['tipo_vehiculo']
    assert a['emergencia'] == bool(antiguo.get('emergencia'))


def test_vehiculo_invalido(client_rutas):
    r = client_rutas.post('/api/calcular-ruta', json={'origen': O, 'destino': D, 'vehiculo': 'moto'})
    assert r.status_code == 400


def test_formato_antiguo_no_acepta_pie(client_rutas):
    r = client_rutas.post('/api/calcular-ruta', json={'origen': O, 'destino': D, 'tipo_vehiculo': 'pie'})
    assert r.status_code == 400


# ── A pie ────────────────────────────────────────────────────────────────────

def test_grafo_peatonal():
    from routing_core import crear_grafo_peatonal
    gdf = gpd.GeoDataFrame({
        'highway': ['residential', 'motorway', 'footway', 'trunk', 'construction'],
        'oneway':  ['yes', None, None, None, None],
        'name':    ['Calle A', 'A-7', None, 'Ctra.', None],
        'geometry': [LineString([(0, 0), (0.001, 0)]), LineString([(0, 1), (0.001, 1)]),
                     LineString([(0, 2), (0.001, 2)]), LineString([(0, 3), (0.001, 3)]),
                     LineString([(0, 4), (0.001, 4)])],
    }, crs='EPSG:4326')
    G = crear_grafo_peatonal(gdf)
    assert G.has_edge((0, 0), (0.001, 0)) and G.has_edge((0.001, 0), (0, 0))   # sin sentido único
    assert not G.has_node((0, 1)) and not G.has_node((0, 4))                  # ni autovía ni obras
    assert G.has_edge((0, 2), (0.001, 2))                                     # aceras sí
    d = G[(0, 0)][(0.001, 0)]
    assert d['tiempo_minutos'] == pytest.approx(d['distancia_km'] / 5 * 60)  # 5 km/h
    t = G[(0, 3)][(0.001, 3)]
    assert t['weight'] == pytest.approx(1.5 * t['tiempo_minutos'])           # trunk: coste x1,5


def test_a_pie_ignora_sentido_unico(client_rutas):
    import state
    G = state.grafo_vias
    # Un tramo de sentido único de calle residencial de al menos 40 m
    u, v = next((u, v) for u, v, d in G.edges(data=True)
                if not G.has_edge(v, u) and d['highway'] == 'residential' and d['distancia_km'] > 0.04)
    contra = {'origen': {'lat': v[1], 'lon': v[0]}, 'destino': {'lat': u[1], 'lon': u[0]}}
    pie = _ruta(client_rutas, vehiculo='pie', **contra)['ruta']['properties']
    coche = _ruta(client_rutas, vehiculo='coche', **contra)['ruta']['properties']
    assert pie['distancia_km'] < coche['distancia_km']


def test_a_pie_velocidad_y_sin_autovia(client_rutas):
    j = _ruta(client_rutas, origen=O, destino=LEJOS, vehiculo='pie', emergencia=True, coef_temporal=2.0)
    p = j['ruta']['properties']
    assert j['emergencia'] is False                       # a pie no hay emergencia
    assert not {'motorway', 'motorway_link'} & set(p['tipos_via'])
    # ~5 km/h (más lento en escaleras) y sin coeficiente de calendario
    assert p['tiempo_minutos'] >= p['distancia_km'] / 5 * 60
    assert p['tiempo_minutos'] < p['distancia_km'] / 5 * 60 * 1.1
    sin_coef = _ruta(client_rutas, origen=O, destino=LEJOS, vehiculo='pie')
    assert sin_coef['ruta'] == j['ruta']


# ── Alternativas ─────────────────────────────────────────────────────────────

def test_alternativas(client_rutas):
    from rutas_bp import ALT_MAX_DISTANCIA, ALT_MAX_TIEMPO, ALT_MAX_COMPARTIDO, _longitud_compartida
    rutas = _ruta(client_rutas, origen=O, destino=LEJOS, vehiculo='coche', alternativas=2)['rutas']
    assert 2 <= len(rutas) <= 3
    assert sum(r['mas_rapida'] for r in rutas) == 1
    props = [r['ruta']['properties'] for r in rutas]
    t_min = min(p['tiempo_minutos'] for p in props)
    for p in props:
        assert p['tiempo_minutos'] <= t_min * ALT_MAX_TIEMPO + 0.01
        assert p['distancia_km'] <= props[0]['distancia_km'] * ALT_MAX_DISTANCIA + 0.01
    nodos = [[tuple(c) for c in r['ruta']['geometry']['coordinates']] for r in rutas]
    for i in range(1, len(nodos)):
        for j in range(i):
            otra = {frozenset(a) for a in zip(nodos[j], nodos[j][1:])}
            assert _longitud_compartida(nodos[i], otra) <= ALT_MAX_COMPARTIDO


def test_sin_campos_nuevos_no_hay_rutas(client_rutas):
    assert 'rutas' not in _ruta(client_rutas, origen=O, destino=D)


# ── Incidencias ──────────────────────────────────────────────────────────────

def test_obstaculo_atravesado_y_evitado(client_rutas):
    c = _coords(client_rutas)
    m, q = c[len(c) // 2], c[3]
    j = _ruta(client_rutas, origen=O, destino=D, vehiculo='coche', detalles=True, obstaculos=[
        {'id': 'leve', 'lat': q[1], 'lon': q[0], 'nivel': 1},
        {'id': 'corte', 'lat': m[1], 'lon': m[0], 'nivel': 3}])
    inc = j['rutas'][0]['incidencias']
    atravesados = {o['id']: o for o in inc['obstaculos']}
    evitados = {o['id'] for o in inc['evitados']}
    assert 'corte' in evitados and 'corte' not in atravesados
    if 'leve' in atravesados:
        assert atravesados['leve']['extra_s'] > 0
    else:
        assert 'leve' in evitados
    pen = inc['penalizacion']
    assert pen['total_s'] == pytest.approx(pen['obstaculos_s'] + pen['eventos_s'] + pen['calendario_s'] + pen['anchura_s'], abs=0.2)


def _poligono(c, r=0.0004):
    return [[c[1] - r, c[0] - r], [c[1] - r, c[0] + r], [c[1] + r, c[0] + r], [c[1] + r, c[0] - r]]


def test_evento_activo_penaliza_y_fuera_de_horario_no(client_rutas):
    c = _coords(client_rutas)
    ev = [{'id': 'm1', 'nombre': 'Mercadillo', 'vertices': _poligono(c[len(c) // 2]), 'nivel': 2,
           'inicio': '2026-12-14T09:00', 'fin': '2026-12-14T12:00'}]
    dentro = _ruta(client_rutas, origen=O, destino=D, vehiculo='coche', detalles=True,
                   salida='2026-12-14T10:00', eventos=ev)['rutas'][0]['incidencias']
    assert [e['id'] for e in dentro['eventos']] == ['m1'] and dentro['eventos'][0]['extra_s'] > 0
    assert dentro['penalizacion']['eventos_s'] == pytest.approx(dentro['eventos'][0]['extra_s'], abs=0.2)

    fuera = _ruta(client_rutas, origen=O, destino=D, vehiculo='coche', detalles=True,
                  salida='2026-12-14T12:00', eventos=ev)            # fin excluido
    assert fuera['rutas'][0]['incidencias']['eventos'] == []
    assert fuera['ruta'] == _ruta(client_rutas, origen=O, destino=D, vehiculo='coche')['ruta']


def test_evento_cortado_se_evita(client_rutas):
    c = _coords(client_rutas)
    ev = [{'id': 'corte', 'nombre': 'Procesión', 'vertices': _poligono(c[len(c) // 2]), 'nivel': 3}]
    inc = _ruta(client_rutas, origen=O, destino=D, vehiculo='coche', detalles=True, eventos=ev)['rutas'][0]['incidencias']
    assert inc['eventos'] == [] and [e['id'] for e in inc['evitados']] == ['corte']


def test_camion_separa_penalizacion_de_anchura(client_rutas):
    j = _ruta(client_rutas, origen=O, destino=LEJOS, vehiculo='camion', detalles=True)
    antiguo = _ruta(client_rutas, origen=O, destino=LEJOS, tipo_vehiculo='camion')
    assert j['ruta'] == antiguo['ruta']                               # el total no cambia
    assert j['rutas'][0]['incidencias']['penalizacion']['anchura_s'] > 0


def test_limite_de_eventos(client_rutas):
    r = client_rutas.post('/api/calcular-ruta', json={'origen': O, 'destino': D, 'vehiculo': 'coche',
                                                      'eventos': [{}] * 201})
    assert r.status_code == 400


def test_salida_invalida_no_rompe(client_rutas):
    assert _ruta(client_rutas, origen=O, destino=D, vehiculo='coche', salida='mañana')['ruta']


# ── Indicaciones ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize('vehiculo', ['coche', 'pie'])
def test_indicaciones(client_rutas, vehiculo):
    j = _ruta(client_rutas, origen=O, destino=LEJOS, vehiculo=vehiculo, detalles=True)
    r = j['rutas'][0]
    pasos = r['indicaciones']
    assert pasos[0]['texto'].startswith('Sal hacia el ')
    assert pasos[-1]['texto'] == 'Llegas a tu destino'
    total_m = sum(p['distancia_m'] for p in pasos)
    assert total_m == pytest.approx(r['ruta']['properties']['distancia_km'] * 1000, rel=0.02)
    vias = [p['texto'].split(' por ', 1)[1] for p in pasos[:-1]]
    assert all(a != b for a, b in zip(vias, vias[1:]))           # sin pasos repetidos seguidos
    assert any(v.startswith(('Calle', 'Avenida')) for v in vias)
    assert r['via_principal']
