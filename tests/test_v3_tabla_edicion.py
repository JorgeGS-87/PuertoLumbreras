"""Fase 6b de /tabla: DB/capas (creada desde los zip si falta), edición del admin
con copia previa, deshacer (20) y volver al original, reconstrucción del grafo y
aviso por socket, importar (GPKG, SHP, GeoJSON, KML/KMZ, CSV, QML), procesos y
permisos. Cada test usa carpetas temporales para DB/capas y backups/capas."""
import io
import json
import os
import sqlite3
import zipfile

import fiona
import pytest

USUARIOS = {'invitado': 'Invitado', 'registrado': 'ana', 'admin': 'jefa'}


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv('GEORUTA_DIR_CAPAS', str(tmp_path / 'capas'))
    monkeypatch.setenv('GEORUTA_DIR_BACKUPS_CAPAS', str(tmp_path / 'backups'))
    os.environ['TRAFICO_PROVEEDOR'] = ''
    from app import app as aplicacion
    from extensions import db
    from models import EventoCompartido, ObstaculoCompartido, SesionObstaculos
    import state
    import procesos_capas
    antes = (state.vias_gdf, state.grafo_vias, state.vias_es_personalizada, dict(state.PuntosDinteres_dic))

    def limpiar():
        with aplicacion.app_context():
            for m in (EventoCompartido, ObstaculoCompartido, SesionObstaculos):
                m.query.delete()
            db.session.commit()
    limpiar()
    yield aplicacion
    limpiar()
    if procesos_capas._en_marcha.locked():
        procesos_capas._en_marcha.release()
    state.vias_gdf, state.grafo_vias, state.vias_es_personalizada = antes[:3]
    state.PuntosDinteres_dic.clear()
    state.PuntosDinteres_dic.update(antes[3])


def _cliente(app, rol=None):
    c = app.test_client()
    if rol:
        with c.session_transaction() as s:
            s.update(autenticado=True, rol=rol, invitado=rol == 'invitado', usuario=USUARIOS[rol])
    return c


def _capa(c, capa):
    return c.get(f'/api/tabla/capas/{capa}').get_json()


def _editar(c, capa, cambios, version=None):
    if version is None:
        version = _capa(c, capa)['capa']['version']
    return c.post(f'/api/tabla/capas/{capa}/editar', json={'version': version, 'cambios': cambios})


def _proceso(c, **p):
    return c.post('/api/tabla/procesos', json=p)


def _subir(c, url, archivo, contenido, **campos):
    datos = dict(campos, archivo=(io.BytesIO(contenido), archivo))
    return c.post(url, data=datos, content_type='multipart/form-data')


LINEA = {'type': 'LineString', 'coordinates': [[-1.8105, 37.5600], [-1.8095, 37.5608]]}


# ── DB/capas ─────────────────────────────────────────────────────────────────

def test_db_capas_se_crea_desde_los_zip_y_no_es_la_real(app, tmp_path):
    import almacen_capas
    assert almacen_capas.dir_capas() == str(tmp_path / 'capas')
    assert not (tmp_path / 'capas').exists()
    d = _capa(_cliente(app), 'vias')
    assert len(d['features']) == 2090 and 6867 in [f['id'] for f in d['features']]
    assert (tmp_path / 'capas' / 'vias.gpkg').exists()
    with fiona.open(tmp_path / 'capas' / 'vias.gpkg', layer='vias') as s:
        assert len(s) == 2090 and s.crs_wkt and 'ETRS89' in s.crs_wkt
    indice = json.loads((tmp_path / 'capas' / 'indice.json').read_text(encoding='utf-8'))
    assert indice['capas']['vias']['src'] == 'EPSG:4258' and indice['capas']['vias']['version'] == 1
    assert _capa(_cliente(app), 'pois')['features'][0]['id'] == 1
    assert (tmp_path / 'capas' / 'puntos_interes.gpkg').exists()


def test_el_grafo_sale_del_gpkg_si_existe(app):
    import almacen_capas
    from vias_bp import _cargar_vias_defecto
    almacen_capas.asegurar('vias')
    gdf, grafo = _cargar_vias_defecto()
    assert len(gdf) == 2090 and 'fid_' in gdf.columns and grafo.number_of_nodes() > 1000


@pytest.mark.parametrize('rol, estado', [(None, 401), ('invitado', 403), ('registrado', 403)])
def test_solo_el_admin_cambia_algo(app, rol, estado):
    c = _cliente(app, rol)
    assert _editar(c, 'vias', {'borrados': [1727]}, version=1).status_code == estado
    for url in ('/api/tabla/capas/vias/deshacer', '/api/tabla/capas/vias/original', '/api/tabla/capas/vias/calcular',
                '/api/tabla/procesos', '/api/tabla/importar', '/api/tabla/importar/analizar'):
        assert c.post(url, json={'version': 1}).status_code == estado, url
    assert c.delete('/api/tabla/capas/u1').status_code == estado
    assert c.patch('/api/tabla/capas/u1', json={'nombre': 'x'}).status_code == estado
    assert len(_capa(_cliente(app, 'admin'), 'vias')['features']) == 2090


def test_obstaculos_y_eventos_no_se_editan_en_la_tabla(app):
    c = _cliente(app, 'admin')
    for capa in ('obstaculos', 'eventos', 'mis_obstaculos'):
        r = c.post(f'/api/tabla/capas/{capa}/editar', json={'version': 1, 'cambios': {'borrados': [1]}})
        assert r.status_code == 400 and 'mapa' in r.get_json()['error']
        assert _capa(c, capa)['capa']['editable'] is False


# ── Edición de vías: grafo, socket, versión, deshacer, original ─────────────

def test_editar_vias_reconstruye_el_grafo_y_avisa_por_socket(app, tmp_path):
    import state
    from extensions import socketio
    admin = _cliente(app, 'admin')
    v0 = _capa(admin, 'vias')['capa']['version']
    luis = socketio.test_client(app, flask_test_client=_cliente(app, 'registrado'))
    luis.get_received()
    r = _editar(admin, 'vias', {
        'modificados': [{'fid': 1727, 'props': {'name': 'Calle de Prueba'}}],
        'nuevos': [{'props': {'highway': 'residential', 'name': 'Vía nueva', 'oneway': 'no'}, 'geometry': LINEA}],
        'borrados': [145]}, version=v0)
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d['version'] == v0 + 1 and d['deshacer'] == 1
    assert d['resumen'] == {'campos_nuevos': 0, 'modificados': 1, 'nuevos': 1, 'borrados': 1, 'campos_borrados': 0}
    assert any('Grafo' in a for a in d['avisos'])
    # Rutas: el grafo nuevo tiene la vía nueva y no la borrada
    assert 'Vía nueva' in set(state.vias_gdf['name']) and 145 not in set(state.vias_gdf['fid_'])
    # La tabla: fid nuevo = el mayor + 1 (6868); el borrado ya no está
    feats = {f['id']: f for f in _capa(admin, 'vias')['features']}
    assert feats[1727]['properties']['name'] == 'Calle de Prueba' and 145 not in feats
    assert feats[6868]['properties']['name'] == 'Vía nueva' and len(feats) == 2090
    # Copia previa en backups/capas/vias
    assert len(list((tmp_path / 'backups' / 'vias').glob('*.gpkg'))) == 1
    avisos = [m for m in luis.get_received() if m['name'] == 'tabla_capa_actualizada']
    assert avisos and avisos[0]['args'][0]['capa'] == 'vias' and avisos[0]['args'][0]['autor'] == 'jefa'
    luis.disconnect()


def test_version_vieja_da_conflicto_y_no_cambia_nada(app):
    admin = _cliente(app, 'admin')
    v0 = _capa(admin, 'vias')['capa']['version']
    assert _editar(admin, 'vias', {'modificados': [{'fid': 1727, 'props': {'name': 'A'}}]}, version=v0).status_code == 200
    r = _editar(admin, 'vias', {'modificados': [{'fid': 1727, 'props': {'name': 'B'}}]}, version=v0)
    assert r.status_code == 409 and 'jefa' in r.get_json()['error']
    feats = {f['id']: f for f in _capa(admin, 'vias')['features']}
    assert feats[1727]['properties']['name'] == 'A'


@pytest.mark.parametrize('cambios, texto', [
    ({'nuevos': [{'props': {}, 'geometry': {'type': 'Point', 'coordinates': [-1.81, 37.56]}}]}, 'no admite puntos'),
    ({'nuevos': [{'props': {}, 'geometry': {'type': 'LineString', 'coordinates': [[2.35, 48.85], [2.36, 48.86]]}}]}, 'fuera de España'),
    ({'nuevos': [{'props': {}, 'geometry': {'type': 'LineString', 'coordinates': [[-1.81, 37.56], [-1.81, 37.56]]}}]}, 'dos puntos'),
    ({'modificados': [{'fid': 999999, 'props': {'name': 'x'}}]}, 'ya no existe'),
    ({'modificados': [{'fid': 1727, 'props': {'no_existe': 'x'}}]}, 'no existe'),
    ({'modificados': [{'fid': 1727, 'props': {'Shape_Leng': 'mucho'}}]}, 'no es un número'),
    ({'campos_borrados': ['highway']}, 'rutas o el mapa'),
    ({'campos_nuevos': [{'nombre': 'fid', 'tipo': 'texto'}]}, 'reservado'),
    ({'campos_nuevos': [{'nombre': 'Name', 'tipo': 'texto'}]}, 'Ya hay un campo'),
    ({'campos_nuevos': [{'nombre': '1malo', 'tipo': 'texto'}]}, 'no válido'),
    ({}, 'No hay cambios'),
])
def test_cambios_no_validos_no_tocan_la_capa(app, tmp_path, cambios, texto):
    admin = _cliente(app, 'admin')
    v0 = _capa(admin, 'vias')['capa']['version']
    r = _editar(admin, 'vias', cambios, version=v0)
    assert r.status_code == 400 and texto in r.get_json()['error'], r.get_json()
    assert _capa(admin, 'vias')['capa']['version'] == v0
    assert not (tmp_path / 'backups' / 'vias').exists()


def test_campos_calculadora_y_tipos(app):
    admin = _cliente(app, 'admin')
    v = _capa(admin, 'pois')['capa']['version']
    r = admin.post('/api/tabla/capas/pois/calcular', json={
        'version': v, 'campo': 'x_utm', 'tipo': 'decimal', 'expresion': '$id * 1.5'})
    assert r.status_code == 200 and r.get_json()['n'] == 43
    d = _capa(admin, 'pois')
    assert {'nombre': 'x_utm', 'tipo': 'decimal'} in d['capa']['campos']
    assert d['features'][1]['properties']['x_utm'] == 3.0
    # Solo para los seleccionados, en un campo entero nuevo
    r = admin.post('/api/tabla/capas/pois/calcular', json={
        'version': d['capa']['version'], 'campo': 'orden', 'tipo': 'entero', 'expresion': '$id + 100', 'fids': [1, 2]})
    assert r.status_code == 200 and r.get_json()['n'] == 2
    props = {f['id']: f['properties'] for f in _capa(admin, 'pois')['features']}
    assert props[2]['orden'] == 102 and props[3]['orden'] is None
    # Error de expresión con posición
    r = admin.post('/api/tabla/capas/pois/calcular', json={
        'version': _capa(admin, 'pois')['capa']['version'], 'campo': 'orden', 'expresion': '"tipo" +'})
    assert r.status_code == 400 and 'posicion' in r.get_json()
    # Borrar un campo nuevo sí; uno protegido no
    v = _capa(admin, 'pois')['capa']['version']
    assert _editar(admin, 'pois', {'campos_borrados': ['orden']}, version=v).status_code == 200
    assert _editar(admin, 'pois', {'campos_borrados': ['tipo']}).status_code == 400


def test_editar_pois_actualiza_los_del_mapa(app):
    admin = _cliente(app, 'admin')
    r = _editar(admin, 'pois', {'modificados': [{'fid': 1, 'props': {'Nombre': 'POI EDITADO'}}],
                                'nuevos': [{'props': {'Nombre': 'Nuevo', 'tipo': 'Farmacias'},
                                            'geometry': {'type': 'Point', 'coordinates': [-1.81, 37.56]}}]})
    assert r.status_code == 200
    geo = admin.get('/api/obtener-puntos-interes').get_json()
    nombres = {f['properties'].get('Nombre') for f in geo['features']}
    assert 'POI EDITADO' in nombres and 'Nuevo' in nombres


def test_deshacer_y_volver_al_original(app, tmp_path):
    admin = _cliente(app, 'admin')
    assert _editar(admin, 'vias', {'modificados': [{'fid': 1727, 'props': {'name': 'Uno'}}]}).status_code == 200
    assert _editar(admin, 'vias', {'modificados': [{'fid': 1727, 'props': {'name': 'Dos'}}]}).status_code == 200
    nombre = lambda: {f['id']: f for f in _capa(admin, 'vias')['features']}[1727]['properties']['name']
    original = None
    r = admin.post('/api/tabla/capas/vias/deshacer', json={'version': _capa(admin, 'vias')['capa']['version']})
    assert r.status_code == 200 and r.get_json()['deshacer'] == 1 and nombre() == 'Uno'
    r = admin.post('/api/tabla/capas/vias/deshacer', json={'version': _capa(admin, 'vias')['capa']['version']})
    assert r.status_code == 200 and r.get_json()['deshacer'] == 0
    original = nombre()
    r = admin.post('/api/tabla/capas/vias/deshacer', json={'version': _capa(admin, 'vias')['capa']['version']})
    assert r.status_code == 409
    # Original: desde el zip (y se puede deshacer)
    assert _editar(admin, 'vias', {'borrados': [1727]}).status_code == 200
    r = admin.post('/api/tabla/capas/vias/original', json={'version': _capa(admin, 'vias')['capa']['version']})
    assert r.status_code == 200 and nombre() == original and len(_capa(admin, 'vias')['features']) == 2090
    r = admin.post('/api/tabla/capas/vias/deshacer', json={'version': _capa(admin, 'vias')['capa']['version']})
    assert r.status_code == 200 and 1727 not in {f['id'] for f in _capa(admin, 'vias')['features']}


def test_deshacer_guarda_como_maximo_20_copias(app, tmp_path):
    admin = _cliente(app, 'admin')
    r = _proceso(admin, proceso='nueva', nombre='Pruebas', geom='punto', campos=[{'nombre': 'n', 'tipo': 'entero'}])
    capa = r.get_json()['capa']
    for i in range(22):
        assert _editar(admin, capa, {'nuevos': [{'props': {'n': i}, 'geometry': {'type': 'Point', 'coordinates': [-1.81, 37.56 + i / 1000]}}]}).status_code == 200
    assert len(list((tmp_path / 'backups' / capa).glob('*.gpkg'))) == 20
    assert _capa(admin, capa)['capa']['deshacer'] == 20
    # Volver al original: la capa como se creó (vacía)
    assert admin.post(f'/api/tabla/capas/{capa}/original', json={'version': _capa(admin, capa)['capa']['version']}).status_code == 200
    assert _capa(admin, capa)['features'] == []


def test_vias_cargadas_a_mano_no_se_pisan(app):
    import state
    state.vias_es_personalizada = True
    grafo = state.grafo_vias
    r = _editar(_cliente(app, 'admin'), 'vias', {'modificados': [{'fid': 1727, 'props': {'name': 'X'}}]})
    assert r.status_code == 200 and 'Cargar vías' in r.get_json()['avisos'][0]
    assert state.grafo_vias is grafo


# ── Importar ─────────────────────────────────────────────────────────────────

GEOJSON = json.dumps({'type': 'FeatureCollection', 'features': [
    {'type': 'Feature', 'properties': {'nombre': 'A', 'fid': 7, 'aforo': 10, 'activo': True},
     'geometry': {'type': 'Point', 'coordinates': [-1.81, 37.56]}},
    {'type': 'Feature', 'properties': {'nombre': 'B', 'fid': 8, 'aforo': None, 'activo': False},
     'geometry': {'type': 'Point', 'coordinates': [-1.80, 37.57]}}]}).encode()


def test_importar_geojson_lo_ven_todos_y_solo_edita_el_admin(app):
    admin = _cliente(app, 'admin')
    a = _subir(admin, '/api/tabla/importar/analizar', 'puntos prueba.geojson', GEOJSON).get_json()
    assert a['nombre'] == 'puntos prueba' and a['capas'][0]['familias'] == {'punto': 2} and a['capas'][0]['src'] == 'EPSG:4326'
    r = _subir(admin, '/api/tabla/importar', 'puntos prueba.geojson', GEOJSON, nombre='Puntos de prueba')
    assert r.status_code == 201, r.get_json()
    d = r.get_json()
    assert d['capa'] == 'u1' and d['n'] == 2 and any('fid → fid_orig' in a for a in d['avisos'])
    for rol in (None, 'invitado', 'registrado'):
        lista = _cliente(app, rol).get('/api/tabla/capas').get_json()['capas']
        u1 = next(c for c in lista if c['id'] == 'u1')
        assert u1['editable'] is False and u1['origen'] == 'importada' and u1['autor'] == 'jefa'
    capa = _capa(admin, 'u1')
    assert capa['capa']['editable'] is True and capa['capa']['src'] == 'EPSG:4258'
    tipos = {c['nombre']: c['tipo'] for c in capa['capa']['campos']}
    assert tipos == {'fid': 'entero', 'nombre': 'texto', 'fid_orig': 'entero', 'aforo': 'entero', 'activo': 'entero'}
    assert [f['properties']['fid_orig'] for f in capa['features']] == [7, 8]


def test_importar_csv_con_punto_y_coma_y_coma_decimal(app):
    admin = _cliente(app, 'admin')
    csv = 'nombre;X;Y;nota\nUno;-1,81;37,56;10\nDos;-1,80;37,57;\nMal;;;3\n'.encode('utf-8')
    a = _subir(admin, '/api/tabla/importar/analizar', 'tabla.csv', csv).get_json()
    assert a['x'] == 'X' and a['y'] == 'Y' and a['src_sugerido'] == 'EPSG:4326'
    r = _subir(admin, '/api/tabla/importar', 'tabla.csv', csv)
    assert r.status_code == 400 and 'sistema de referencia' in r.get_json()['error']
    r = _subir(admin, '/api/tabla/importar', 'tabla.csv', csv, x='X', y='Y', src='EPSG:4326')
    assert r.status_code == 201 and r.get_json()['n'] == 2
    assert any('1 fila' in a for a in r.get_json()['avisos'])
    f = _capa(admin, r.get_json()['capa'])['features']
    assert f[0]['properties'] == {'fid': 1, 'nombre': 'Uno', 'nota': 10} and f[1]['properties']['nota'] is None


def test_importar_utm_sin_prj_pide_src_y_reproyecta(app, tmp_path):
    import geopandas as gpd
    from shapely.geometry import Point
    carpeta = tmp_path / 'shp'
    carpeta.mkdir()
    gpd.GeoDataFrame({'n': [1]}, geometry=[Point(604000, 4157000)], crs='EPSG:25830').to_file(carpeta / 'utm.shp')
    os.remove(carpeta / 'utm.prj')
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, 'w') as z:
        for f in carpeta.iterdir():
            z.write(f, f.name)
    admin = _cliente(app, 'admin')
    a = _subir(admin, '/api/tabla/importar/analizar', 'utm.zip', zbuf.getvalue()).get_json()
    assert a['capas'][0]['src'] is None
    r = _subir(admin, '/api/tabla/importar', 'utm.zip', zbuf.getvalue())
    assert r.status_code == 400 and 'sistema de referencia' in r.get_json()['error']
    r = _subir(admin, '/api/tabla/importar', 'utm.zip', zbuf.getvalue(), src='EPSG:25830')
    assert r.status_code == 201, r.get_json()
    lon, lat = _capa(admin, r.get_json()['capa'])['features'][0]['geometry']['coordinates']
    assert -1.9 < lon < -1.7 and 37.5 < lat < 37.6
    # Con un SRC equivocado las coordenadas no caen en España
    r = _subir(admin, '/api/tabla/importar', 'utm.zip', zbuf.getvalue(), src='EPSG:4326')
    assert r.status_code == 400 and 'España' in r.get_json()['error']


def test_importar_gpkg_kml_kmz_y_shp_exportados(app, tmp_path):
    """Lo que exporta /tabla se puede volver a importar (varias capas → hay que elegir)."""
    admin = _cliente(app, 'admin')
    _capa(admin, 'eventos')
    proyecto = admin.post('/api/tabla/exportar', json={'capa': 'pois', 'formato': 'proyecto', 'alcance': 'todo',
                                                        'otras': ['vias']}).data
    a = _subir(admin, '/api/tabla/importar/analizar', 'p.gpkg', proyecto).get_json()
    assert {c['nombre'] for c in a['capas']} >= {'puntos_interes', 'vias'}
    r = _subir(admin, '/api/tabla/importar', 'p.gpkg', proyecto)
    assert r.status_code == 400 and 'varias capas' in r.get_json()['error']
    r = _subir(admin, '/api/tabla/importar', 'p.gpkg', proyecto, capa='vias', nombre='Copia de vías')
    assert r.status_code == 201 and r.get_json()['n'] == 2090
    kml = admin.post('/api/tabla/exportar', json={'capa': 'pois', 'formato': 'kml', 'alcance': 'todo'}).data
    r = _subir(admin, '/api/tabla/importar', 'pois.kml', kml)
    assert r.status_code == 201 and r.get_json()['n'] == 43
    campos = [c['nombre'] for c in _capa(admin, r.get_json()['capa'])['capa']['campos']]
    assert 'Name' in campos and 'tessellate' not in campos
    kmz = io.BytesIO()
    with zipfile.ZipFile(kmz, 'w') as z:
        z.writestr('doc.kml', kml)
    assert _subir(admin, '/api/tabla/importar', 'pois.kmz', kmz.getvalue()).status_code == 201
    shp = admin.post('/api/tabla/exportar', json={'capa': 'pois', 'formato': 'shp', 'alcance': 'todo'}).data
    r = _subir(admin, '/api/tabla/importar', 'pois.zip', shp)
    assert r.status_code == 201 and r.get_json()['n'] == 43


def test_importar_geometrias_mezcladas_y_no_validas(app):
    admin = _cliente(app, 'admin')
    mezcla = json.dumps({'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'properties': {}, 'geometry': {'type': 'Point', 'coordinates': [-1.81, 37.56]}},
        {'type': 'Feature', 'properties': {}, 'geometry': {'type': 'Polygon', 'coordinates': [
            [[-1.81, 37.56], [-1.80, 37.57], [-1.80, 37.56], [-1.81, 37.57], [-1.81, 37.56]]]}},   # pajarita
        {'type': 'Feature', 'properties': {}, 'geometry': None}]}).encode()
    r = _subir(admin, '/api/tabla/importar', 'm.geojson', mezcla)
    assert r.status_code == 400 and 'mezcla' in r.get_json()['error']
    r = _subir(admin, '/api/tabla/importar', 'm.geojson', mezcla, familia='poligono')
    assert r.status_code == 201
    avisos = ' '.join(r.get_json()['avisos'])
    assert 'reparada' in avisos and 'sin geometría' in avisos and 'otro tipo' in avisos
    assert _subir(admin, '/api/tabla/importar', 'x.exe', b'MZ').get_json()['error'].startswith('Formato no admitido')
    assert _subir(admin, '/api/tabla/importar', 'x.gpkg', b'no es un gpkg').status_code == 400


QML = """<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="3.34.12-Prizren"><renderer-v2 type="categorizedSymbol" attr="tipo">
<categories><category value="Farmacias" symbol="0" label="F"/><category value="" symbol="1" label="Otros"/></categories>
<symbols>
<symbol type="marker" name="0"><layer class="SimpleMarker"><Option type="Map"><Option name="color" type="QString" value="0,128,0,255,rgb:0,0.5,0,1"/></Option></layer></symbol>
<symbol type="marker" name="1"><layer class="SimpleMarker"><prop k="color" v="200,200,200,255"/></layer></symbol>
</symbols></renderer-v2></qgis>"""


def test_importar_qml_aplica_el_estilo_y_se_exporta(app, tmp_path):
    admin = _cliente(app, 'admin')
    r = _subir(admin, '/api/tabla/importar', 'estilo.qml', QML.encode(), destino='pois')
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['estilo'] == {'tipo': 'categorias', 'campo': 'tipo', 'colores': {'Farmacias': '#008000'}, 'otro': '#c8c8c8'}
    assert _capa(admin, 'pois')['capa']['estilo_web']['tipo'] == 'categorias'
    gpkg = admin.post('/api/tabla/exportar', json={'capa': 'pois', 'formato': 'gpkg', 'alcance': 'todo'}).data
    ruta = tmp_path / 'e.gpkg'
    ruta.write_bytes(gpkg)
    con = sqlite3.connect(ruta)
    assert con.execute('SELECT styleQML FROM layer_styles').fetchone()[0] == QML
    con.close()
    assert admin.delete('/api/tabla/capas/pois/estilo').status_code == 200
    assert _capa(admin, 'pois')['capa']['estilo_web'] is None
    for malo in (b'<qgis><nada/></qgis>', b'no es xml', b'<!DOCTYPE x [<!ENTITY a "b">]><qgis/>'):
        assert _subir(admin, '/api/tabla/importar', 'e.qml', malo, destino='pois').status_code == 400
    assert _subir(admin, '/api/tabla/importar', 'e.qml', QML.encode(), destino='eventos').status_code == 400


# ── Procesos ─────────────────────────────────────────────────────────────────

def test_procesos_crean_capas_nuevas(app):
    admin = _cliente(app, 'admin')
    r = _proceso(admin, proceso='buffer', capa='pois', fids=[1, 2, 3], distancia=50)
    assert r.status_code == 201, r.get_json()
    buf = r.get_json()
    assert buf['n'] == 3 and buf['nombre'] == 'Buffer 50 m · Puntos de interés (selección)'
    capa_buf = _capa(admin, buf['capa'])
    assert capa_buf['capa']['geom'] == 'poligono' and capa_buf['capa']['origen'] == 'proceso'
    assert 'fid_origen' in [c['nombre'] for c in capa_buf['capa']['campos']]
    r = _proceso(admin, proceso='buffer', capa='pois', distancia=200, disolver=True, nombre_resultado='Zona POIs')
    zona = r.get_json()
    assert zona['nombre'] == 'Zona POIs' and zona['n'] == 1
    # Recortar, intersección y diferencia de las vías con esa zona
    rec = _proceso(admin, proceso='recortar', capa='vias', capa2=zona['capa']).get_json()
    inter = _proceso(admin, proceso='interseccion', capa='vias', capa2=zona['capa']).get_json()
    dif = _proceso(admin, proceso='diferencia', capa='vias', capa2=zona['capa']).get_json()
    assert 0 < rec['n'] < 2090 and inter['n'] >= rec['n'] and dif['n'] > 0
    campos = [c['nombre'] for c in _capa(admin, inter['capa'])['capa']['campos']]
    assert {'fid_a', 'fid_b', 'highway', 'n_objetos'} <= set(campos)
    # La capa de superposición tiene que ser de polígonos
    r = _proceso(admin, proceso='recortar', capa='vias', capa2='pois')
    assert r.status_code == 400 and 'polígonos' in r.get_json()['error']
    # Disolver por campo y combinar
    dis = _proceso(admin, proceso='disolver', capa='pois', campo='tipo').get_json()
    assert dis['n'] == 6
    com = _proceso(admin, proceso='combinar', capas=['pois', dis['capa']]).get_json()
    assert com['n'] == 49
    assert 'capa_origen' in [c['nombre'] for c in _capa(admin, com['capa'])['capa']['campos']]
    assert _proceso(admin, proceso='combinar', capas=['pois', 'vias']).status_code == 400
    # Límites
    assert _proceso(admin, proceso='buffer', capa='pois', distancia=6000).status_code == 400
    assert _proceso(admin, proceso='buffer', capa='pois', distancia=-5).status_code == 400
    assert _proceso(admin, proceso='otra').status_code == 400


def test_reproyectar_guarda_en_otro_src_y_la_api_sigue_en_4258(app, tmp_path):
    admin = _cliente(app, 'admin')
    r = _proceso(admin, proceso='reproyectar', capa='pois', src='EPSG:25830')
    assert r.status_code == 201
    capa = r.get_json()['capa']
    d = _capa(admin, capa)
    assert d['capa']['src'] == 'EPSG:25830' and d['capa']['src_mapa'] == 'EPSG:4258'
    lon, lat = d['features'][0]['geometry']['coordinates']
    assert -2 < lon < -1.5 and 37 < lat < 38
    gpkg = admin.post('/api/tabla/exportar', json={'capa': capa, 'formato': 'gpkg', 'alcance': 'todo'}).data
    ruta = tmp_path / 'r.gpkg'
    ruta.write_bytes(gpkg)
    with fiona.open(ruta) as s:
        x, y = next(iter(s))['geometry']['coordinates']
        assert 'UTM zone 30N' in s.crs_wkt and x > 100000 and y > 4000000
    assert _proceso(admin, proceso='reproyectar', capa='pois', src='EPSG:2062').status_code == 400


def test_resultado_de_capa_solo_registrados_lo_ve_solo_registrados(app):
    from extensions import db
    from models import ObstaculoCompartido
    with app.app_context():
        db.session.add(ObstaculoCompartido(obs_id='O', lat=37.56, lng=-1.81, nivel_val=2, autor='luis'))
        db.session.commit()
    r = _proceso(_cliente(app, 'admin'), proceso='buffer', capa='obstaculos', distancia=30)
    capa = r.get_json()['capa']
    assert capa in [c['id'] for c in _cliente(app, 'registrado').get('/api/tabla/capas').get_json()['capas']]
    assert capa not in [c['id'] for c in _cliente(app, 'invitado').get('/api/tabla/capas').get_json()['capas']]
    assert _cliente(app, 'invitado').get(f'/api/tabla/capas/{capa}').status_code == 403


def test_un_proceso_a_la_vez(app):
    import procesos_capas
    procesos_capas._en_marcha.acquire()
    procesos_capas._actual.update(proceso='buffer', usuario='otra')
    try:
        r = _proceso(_cliente(app, 'admin'), proceso='buffer', capa='pois', distancia=10)
        assert r.status_code == 409 and 'en marcha' in r.get_json()['error']
    finally:
        procesos_capas._actual.update(proceso=None, usuario=None)
        procesos_capas._en_marcha.release()


def test_nueva_capa_renombrar_y_eliminar(app, tmp_path):
    admin = _cliente(app, 'admin')
    r = _proceso(admin, proceso='nueva', nombre='Paradas', geom='punto',
                 campos=[{'nombre': 'linea', 'tipo': 'texto'}, {'nombre': 'plazas', 'tipo': 'entero'}])
    assert r.status_code == 201
    capa = r.get_json()['capa']
    d = _capa(admin, capa)
    assert d['features'] == [] and [c['nombre'] for c in d['capa']['campos']] == ['fid', 'linea', 'plazas']
    assert _editar(admin, capa, {'nuevos': [{'props': {'linea': 'L1', 'plazas': '12'},
                                             'geometry': {'type': 'Point', 'coordinates': [-1.81, 37.56]}}]}).status_code == 200
    assert _capa(admin, capa)['features'][0]['properties'] == {'fid': 1, 'linea': 'L1', 'plazas': 12}
    assert admin.patch(f'/api/tabla/capas/{capa}', json={'nombre': 'Paradas de bus'}).status_code == 200
    assert _capa(admin, capa)['capa']['nombre'] == 'Paradas de bus'
    assert admin.delete('/api/tabla/capas/vias').status_code == 400
    assert admin.delete(f'/api/tabla/capas/{capa}').status_code == 200
    assert _cliente(app, 'admin').get(f'/api/tabla/capas/{capa}').status_code == 404
    assert list((tmp_path / 'backups' / 'eliminadas').glob(f'{capa}_*.gpkg'))
    assert _proceso(admin, proceso='nueva', nombre='Mala', geom='punto', campos=[{'nombre': 'fid', 'tipo': 'texto'}]).status_code == 400


# ── Exportar: nombre del archivo del proyecto ────────────────────────────────

def test_proyecto_con_nombre_de_archivo(app, tmp_path):
    admin = _cliente(app, 'admin')
    r = admin.post('/api/tabla/exportar', json={'capa': 'pois', 'formato': 'proyecto', 'alcance': 'todo',
                                                'nombre_archivo': 'Mi proyecto Lumbreras'})
    assert r.status_code == 200
    assert "filename*=UTF-8''Mi%20proyecto%20Lumbreras.gpkg" in r.headers['Content-Disposition'] or \
        'Mi proyecto Lumbreras.gpkg' in r.headers['Content-Disposition']
    ruta = tmp_path / 'p.gpkg'
    ruta.write_bytes(r.data)
    con = sqlite3.connect(ruta)
    import binascii
    qgz = binascii.unhexlify(con.execute("SELECT content FROM qgis_projects").fetchone()[0])
    con.close()
    qgs = zipfile.ZipFile(io.BytesIO(qgz)).read('GeoRuta.qgs').decode('utf-8')
    assert './Mi proyecto Lumbreras.gpkg|layername=puntos_interes' in qgs
    for malo, texto in (('a/b', 'caracteres'), ('CON', 'reservado'), ('fin.', 'punto'), ('  ', 'nombre')):
        r = admin.post('/api/tabla/exportar', json={'capa': 'pois', 'formato': 'proyecto', 'alcance': 'todo',
                                                    'nombre_archivo': malo})
        assert r.status_code == 400 and texto in r.get_json()['error'], malo
