"""API de /tabla (fase 6a): capas por rol, datos en EPSG:4258 con fid estable,
selección por expresión y por localización (un único endpoint, también para el
filtro), exportación en los 6 formatos con alcance Todo / Filtrado / Selección, y
el GeoPackage abierto con las librerías de QGIS (si QGIS está instalado)."""
import binascii
import io
import json
import os
import re
import sqlite3
import subprocess
import zipfile

import fiona
import pytest

USUARIOS = {'invitado': 'Invitado', 'registrado': 'ana', 'admin': 'admin'}
COMPROBAR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'qgis', 'comprobar_gpkg.py')


def _python_qgis():
    """Lanzador del Python de QGIS: GEORUTA_QGIS_PYTHON, las carpetas habituales de
    Windows (QGIS x.y o OSGeo4W) o el PATH. None si no hay QGIS (otro equipo, CI)."""
    import glob
    import shutil
    propio = os.environ.get('GEORUTA_QGIS_PYTHON')
    if propio:
        return propio if os.path.exists(propio) else None
    candidatos = []
    for raiz in (os.environ.get('ProgramFiles', r'C:\Program Files'), r'C:\OSGeo4W', r'C:\OSGeo4W64'):
        candidatos += sorted(glob.glob(os.path.join(raiz, 'QGIS *', 'bin', 'python-qgis*.bat')), reverse=True)
        candidatos += glob.glob(os.path.join(raiz, 'bin', 'python-qgis*.bat'))
    for nombre in ('python-qgis-ltr', 'python-qgis'):
        encontrado = shutil.which(nombre)
        if encontrado:
            candidatos.append(encontrado)
    return candidatos[0] if candidatos else None


PYTHON_QGIS = _python_qgis()


@pytest.fixture()
def app():
    from app import app as aplicacion
    from extensions import db
    from models import EventoCompartido, ObstaculoCompartido, SesionObstaculos
    def limpiar():
        with aplicacion.app_context():
            for m in (EventoCompartido, ObstaculoCompartido, SesionObstaculos):
                m.query.delete()
            db.session.commit()
    limpiar()
    yield aplicacion
    limpiar()


def _cliente(app, rol=None, usuario=None):
    c = app.test_client()
    if rol:
        with c.session_transaction() as s:
            s.update(autenticado=True, rol=rol, invitado=rol == 'invitado', usuario=usuario or USUARIOS[rol])
    return c


def _datos(app):
    """Un obstáculo compartido, obstáculos privados de ana y un evento."""
    from extensions import db
    from models import ObstaculoCompartido, SesionObstaculos
    with app.app_context():
        db.session.add(ObstaculoCompartido(obs_id='OBS-1', lat=37.5605, lng=-1.8095, nivel_val=3,
                                           portal='Calle Mayor', autor='luis'))
        db.session.add(SesionObstaculos(usuario='ana', datos_json=json.dumps(
            [{'lat': 37.559, 'lng': -1.809, 'obstruccion': 0.67, 'obsId': 'MIO', 'portal': 'Calle Lorca'}])))
        db.session.commit()
    _cliente(app, 'admin').post('/api/eventos-compartidos', json={
        'nombre': 'Mercado', 'inicio': '2026-12-14T09:00', 'duracion': 4, 'nivel': 2,
        'vertices': [[37.560, -1.812], [37.560, -1.808], [37.563, -1.808], [37.563, -1.812]]})


# ── Capas y permisos ─────────────────────────────────────────────────────────

@pytest.mark.parametrize('rol, esperadas', [
    (None, ['vias', 'pois', 'eventos']),
    ('invitado', ['vias', 'pois', 'eventos']),
    ('registrado', ['vias', 'pois', 'obstaculos', 'mis_obstaculos', 'eventos']),
    ('admin', ['vias', 'pois', 'obstaculos', 'mis_obstaculos', 'eventos']),
])
def test_capas_segun_rol(app, rol, esperadas):
    d = _cliente(app, rol).get('/api/tabla/capas').get_json()
    assert [c['id'] for c in d['capas']] == esperadas
    # Solo el admin edita, y solo vías, POIs y capas de usuario (fase 6b)
    assert all(c['src'] == 'EPSG:4258' and c['editable'] is (rol == 'admin' and c['id'] in ('vias', 'pois'))
               for c in d['capas'])
    assert d['editable'] is (rol == 'admin')


@pytest.mark.parametrize('rol', [None, 'invitado'])
def test_invitado_no_lee_obstaculos(app, rol):
    c = _cliente(app, rol)
    for capa in ('obstaculos', 'mis_obstaculos'):
        assert c.get(f'/api/tabla/capas/{capa}').status_code == 403
        assert c.post('/api/tabla/seleccionar', json={'capa': capa, 'tipo': 'expresion', 'expresion': 'TRUE'}).status_code == 403
        assert c.post('/api/tabla/exportar', json={'capa': capa, 'formato': 'csv'}).status_code == 403


@pytest.mark.parametrize('capa', ['nada', '../vias', 'VIAS', 'vias;', ''])
def test_capa_desconocida(app, capa):
    assert _cliente(app, 'admin').get(f'/api/tabla/capas/{capa}').status_code in (404, 308)
    r = _cliente(app, 'admin').post('/api/tabla/seleccionar', json={'capa': capa, 'tipo': 'expresion', 'expresion': 'TRUE'})
    assert r.status_code == 404


def test_vias_en_4258_con_fid_estable(app):
    d = _cliente(app).get('/api/tabla/capas/vias').get_json()
    assert len(d['features']) == 2090
    ids = [f['id'] for f in d['features']]
    assert len(set(ids)) == 2090 and all(f['id'] == f['properties']['fid'] for f in d['features'])
    assert 6867 in ids                                    # la vía sin fid_ recibe el siguiente libre
    lon, lat = d['features'][0]['geometry']['coordinates'][0][0]      # MultiLineString en el gpkg
    assert -1.95 < lon < -1.65 and 37.4 < lat < 37.7
    assert 'EPSG:4326' in d['capa']['src_archivo'] and d['capa']['src_mapa'] == 'EPSG:4258'
    assert ids == [f['id'] for f in _cliente(app).get('/api/tabla/capas/vias').get_json()['features']]


def test_pois_reproyectados_de_3857_a_4258(app):
    d = _cliente(app).get('/api/tabla/capas/pois').get_json()
    assert [f['id'] for f in d['features']] == list(range(1, 44))
    for f in d['features']:
        lon, lat = f['geometry']['coordinates']
        assert -2.0 < lon < -1.5 and 37.3 < lat < 37.8       # en grados, no en metros (3857)
    assert 'EPSG:3857' in d['capa']['src_archivo']
    tipos = {c['nombre']: c['tipo'] for c in d['capa']['campos']}
    assert tipos['fid'] == 'entero' and tipos['tipo'] == 'texto'


def test_obstaculos_eventos_y_mis_obstaculos_separados(app):
    _datos(app)
    ana, luis = _cliente(app, 'registrado'), _cliente(app, 'registrado', 'luis')
    comp = ana.get('/api/tabla/capas/obstaculos').get_json()['features']
    assert len(comp) == 1 and comp[0]['properties']['nivel'] == 'Bloqueado' and comp[0]['properties']['autor'] == 'luis'
    mios = ana.get('/api/tabla/capas/mis_obstaculos').get_json()['features']
    assert len(mios) == 1 and mios[0]['properties']['obs_id'] == 'MIO' and mios[0]['properties']['nivel'] == 'Peligro'
    assert luis.get('/api/tabla/capas/mis_obstaculos').get_json()['features'] == []
    ev = _cliente(app).get('/api/tabla/capas/eventos').get_json()['features']
    assert ev[0]['geometry']['type'] == 'Polygon' and ev[0]['properties']['fin'] == '2026-12-14T13:00'
    assert ev[0]['geometry']['coordinates'][0][0] == [-1.812, 37.56]          # [lon, lat]


# ── Selección ────────────────────────────────────────────────────────────────

def _sel(c, **kw):
    return c.post('/api/tabla/seleccionar', json=kw)


def test_seleccion_por_expresion_y_modos(app):
    c = _cliente(app)
    res = _sel(c, capa='vias', tipo='expresion', expresion="highway = 'residential'").get_json()
    assert res['n'] == 379 and res['coinciden'] == 379
    prim = set(_sel(c, capa='vias', tipo='expresion', expresion="highway = 'primary'").get_json()['fids'])
    r = _sel(c, capa='vias', tipo='expresion', expresion="highway = 'residential'", modo='anadir', actual=sorted(prim))
    assert r.get_json()['n'] == 379 + len(prim)
    r = _sel(c, capa='vias', tipo='expresion', expresion="highway = 'primary'", modo='quitar', actual=r.get_json()['fids'])
    assert r.get_json()['n'] == 379
    r = _sel(c, capa='vias', tipo='expresion', expresion="name IS NOT NULL", modo='dentro', actual=r.get_json()['fids'])
    assert 0 < r.get_json()['n'] < 379


@pytest.mark.parametrize('cuerpo', [
    {'tipo': 'expresion', 'expresion': "highway = "},
    {'tipo': 'expresion', 'expresion': "__import__('os')"},
    {'tipo': 'expresion', 'expresion': 'x' * 501},
    {'tipo': 'otra'},
    {'tipo': 'expresion', 'expresion': 'TRUE', 'modo': 'todo'},
    {'tipo': 'expresion', 'expresion': 'TRUE', 'actual': ['1']},
    {'tipo': 'localizacion', 'capa_ref': 'pois', 'relacion': 'cerca'},
    {'tipo': 'localizacion', 'capa_ref': 'pois', 'relacion': 'distancia', 'distancia': 6000},
    {'tipo': 'localizacion', 'capa_ref': 'pois', 'relacion': 'distancia', 'distancia': 'mucho'},
    {'tipo': 'localizacion', 'capa_ref': 'nada', 'relacion': 'intersecan'},
])
def test_seleccion_invalida_da_400(app, cuerpo):
    r = _sel(_cliente(app), capa='vias', **cuerpo)
    assert r.status_code == 400 and r.get_json()['error']


def test_error_de_expresion_trae_posicion(app):
    r = _sel(_cliente(app), capa='vias', tipo='expresion', expresion="highway = 'a' AND ; 1")
    assert r.status_code == 400 and r.get_json() == {'error': 'Carácter no permitido «;»', 'posicion': 18}


def test_seleccion_por_localizacion(app):
    _datos(app)
    c = _cliente(app, 'registrado')
    cerca = _sel(c, capa='vias', tipo='localizacion', capa_ref='obstaculos', relacion='distancia', distancia=40).get_json()   # la vía más cercana está a 34 m
    lejos = _sel(c, capa='vias', tipo='localizacion', capa_ref='obstaculos', relacion='distancia', distancia=300).get_json()
    assert 0 < cerca['n'] < lejos['n']
    dentro = _sel(c, capa='vias', tipo='localizacion', capa_ref='eventos', relacion='intersecan').get_json()
    assert dentro['n'] > 0
    assert _sel(c, capa='eventos', tipo='localizacion', capa_ref='vias', relacion='intersecan').get_json()['n'] == 1
    # Solo los objetos seleccionados de la capa de comparación
    sin_ref = _sel(c, capa='vias', tipo='localizacion', capa_ref='pois', relacion='distancia', distancia=50,
                   fids_ref=[]).get_json()['n']
    uno = _sel(c, capa='vias', tipo='localizacion', capa_ref='pois', relacion='distancia', distancia=50,
               fids_ref=[1]).get_json()['n']
    assert uno < sin_ref
    # Un invitado no puede comparar con una capa que no ve
    r = _sel(_cliente(app, 'invitado'), capa='vias', tipo='localizacion', capa_ref='obstaculos', relacion='intersecan')
    assert r.status_code == 400 and 'registrados' in r.get_json()['error']


# ── Exportar ─────────────────────────────────────────────────────────────────

def _exportar(c, **kw):
    return c.post('/api/tabla/exportar', json=kw)


def _gpkg(tmp_path, r, nombre=None):
    ruta = tmp_path / (nombre or r.headers['Content-Disposition'].split('filename=')[-1].strip('"'))
    ruta.write_bytes(r.data)
    return str(ruta)


def test_exportar_gpkg_con_estilo_y_metadatos(app, tmp_path):
    r = _exportar(_cliente(app), capa='vias', formato='gpkg', alcance='filtrado',
                  filtro={'modo': 'exp', 'expresion': "highway IN ('primary', 'secondary')"})
    assert r.status_code == 200 and r.headers['X-GeoRuta-Objetos'] == '155'
    ruta = _gpkg(tmp_path, r)
    with fiona.open(ruta, layer='vias') as capa:
        assert len(capa) == 155 and capa.crs_wkt and 'ETRS89' in capa.crs_wkt
        assert {f['properties']['highway'] for f in capa} == {'primary', 'secondary'}
    con = sqlite3.connect(ruta)
    qml, defecto = con.execute("SELECT styleQML, useAsDefault FROM layer_styles WHERE f_table_name='vias'").fetchone()
    from estilos_qgis import simbologia
    assert defecto == 1 and 'categorizedSymbol' in qml and 'attr="highway"' in qml
    assert qml.count('<category ') == len(simbologia()['vias'])            # todas las de symbology.js
    assert 'value="182,105,99,255"' in qml                                  # motorway #B66963
    meta = con.execute("SELECT m.metadata FROM gpkg_metadata m JOIN gpkg_metadata_reference r "
                       "ON r.md_file_id = m.id WHERE r.table_name='vias'").fetchone()[0]
    assert '<title>Vías de Puerto Lumbreras</title>' in meta and '<license>ODbL</license>' in meta
    assert "highway IN" in meta                                             # el filtro queda anotado
    assert con.execute("SELECT data_type FROM gpkg_contents WHERE table_name='layer_styles'").fetchone() == ('attributes',)
    assert con.execute("SELECT count(*) FROM gpkg_extensions WHERE extension_name='gpkg_metadata'").fetchone() == (2,)


def test_exportar_proyecto_qgis(app, tmp_path):
    _datos(app)
    r = _exportar(_cliente(app, 'registrado'), capa='pois', formato='proyecto', alcance='todo',
                  otras=['vias', 'obstaculos', 'mis_obstaculos', 'eventos', 'nada'])
    assert r.status_code == 200
    ruta = _gpkg(tmp_path, r)
    nombre = os.path.basename(ruta)
    assert re.fullmatch(r'georuta_proyecto_\d{8}_\d{4}\.gpkg', nombre)
    assert set(fiona.listlayers(ruta)) >= {'puntos_interes', 'vias', 'obstaculos_compartidos', 'mis_obstaculos', 'eventos'}
    con = sqlite3.connect(ruta)
    assert con.execute('SELECT count(*) FROM layer_styles').fetchone() == (5,)
    contenido = con.execute("SELECT content FROM qgis_projects WHERE name='GeoRuta'").fetchone()[0]
    qgz = zipfile.ZipFile(io.BytesIO(binascii.unhexlify(contenido)))
    qgs = qgz.read('GeoRuta.qgs').decode('utf-8')
    assert f'./{nombre}|layername=puntos_interes' in qgs and '<authid>EPSG:4258</authid>' in qgs
    assert qgs.count('<maplayer ') == 5


def test_proyecto_de_invitado_no_lleva_capas_que_no_ve(app, tmp_path):
    _datos(app)
    r = _exportar(_cliente(app, 'invitado'), capa='vias', formato='proyecto', alcance='todo',
                  otras=['obstaculos', 'mis_obstaculos', 'eventos'])
    assert r.status_code == 200
    assert set(fiona.listlayers(_gpkg(tmp_path, r))) == {'vias', 'eventos', 'layer_styles'}


def test_exportar_geojson_rfc7946(app):
    r = _exportar(_cliente(app), capa='pois', formato='geojson', alcance='seleccion', fids=[1, 2, 3])
    d = json.loads(r.data)
    assert r.status_code == 200 and [f['id'] for f in d['features']] == [1, 2, 3]
    assert 'crs' not in d
    lon, lat = d['features'][0]['geometry']['coordinates']
    assert -2 < lon < -1.5 and 37 < lat < 38


def test_exportar_shapefile_zip(app, tmp_path):
    _datos(app)
    r = _exportar(_cliente(app), capa='eventos', formato='shp', alcance='todo')
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.data))
    assert sorted(z.namelist()) == ['eventos.cpg', 'eventos.dbf', 'eventos.prj', 'eventos.shp', 'eventos.shx']
    assert z.read('eventos.cpg') == b'UTF-8' and b'ETRS' in z.read('eventos.prj')
    avisos = json.loads(r.headers['X-GeoRuta-Avisos'])
    assert 'modificado_por → modificado' in avisos[0] and 'modificado_en → modifica_1' in avisos[0]
    (tmp_path / 'e').mkdir()
    z.extractall(tmp_path / 'e')
    with fiona.open(str(tmp_path / 'e' / 'eventos.shp')) as capa:
        assert [f['properties']['nombre'] for f in capa] == ['Mercado']


def test_exportar_shapefile_conserva_acentos(app, tmp_path):
    r = _exportar(_cliente(app), capa='pois', formato='shp', alcance='todo')
    z = zipfile.ZipFile(io.BytesIO(r.data))
    z.extractall(tmp_path)
    with fiona.open(str(tmp_path / 'puntos_interes.shp')) as capa:
        assert 'Dirección' in capa.schema['properties'] and len(capa) == 43


def test_exportar_kml_y_csv(app):
    c = _cliente(app)
    r = _exportar(c, capa='pois', formato='kml', alcance='filtrado', filtro={'modo': 'exp', 'expresion': "tipo = 'Farmacias'"})
    kml = r.data.decode('utf-8')
    n = int(r.headers['X-GeoRuta-Objetos'])
    assert r.status_code == 200 and n > 0 and kml.count('<Placemark') == n and '<name>' in kml
    r = _exportar(c, capa='vias', formato='csv', alcance='filtrado',
                  filtro={'modo': 'vis', 'bbox': [-1.815, 37.555, -1.805, 37.565]})
    filas = r.data.decode('utf-8-sig').splitlines()
    assert r.status_code == 200 and filas[0].startswith('fid,') and 'geometry' not in filas[0]
    assert len(filas) - 1 == int(r.headers['X-GeoRuta-Objetos']) > 0


@pytest.mark.parametrize('cuerpo', [
    {'formato': 'pdf'}, {'formato': 'csv', 'alcance': 'parte'}, {'formato': 'csv', 'alcance': 'seleccion', 'fids': []},
    {'formato': 'csv', 'alcance': 'filtrado', 'filtro': {'modo': 'exp', 'expresion': 'nada = 1'}},
    {'formato': 'csv', 'alcance': 'filtrado', 'filtro': {'modo': 'vis', 'bbox': [1, 2]}},
    {'formato': 'csv', 'alcance': 'filtrado', 'filtro': 'todos'},
    {'formato': 'proyecto', 'otras': 'vias'},
])
def test_exportar_invalido(app, cuerpo):
    r = _exportar(_cliente(app), capa='vias', **cuerpo)
    assert r.status_code == 400 and r.get_json()['error']


def test_exportar_capa_vacia(app, tmp_path):
    r = _exportar(_cliente(app, 'admin'), capa='obstaculos', formato='gpkg', alcance='todo')
    assert r.status_code == 200
    with fiona.open(_gpkg(tmp_path, r), layer='obstaculos_compartidos') as capa:
        assert len(capa) == 0 and capa.schema['geometry'] == 'Point'


@pytest.mark.skipif(PYTHON_QGIS is None, reason='QGIS no está instalado en este equipo')
def test_qgis_abre_el_proyecto_con_estilo_y_metadatos(app, tmp_path):
    _datos(app)
    r = _exportar(_cliente(app, 'admin'), capa='vias', formato='proyecto', alcance='todo',
                  otras=['pois', 'obstaculos', 'eventos'])
    ruta = _gpkg(tmp_path, r)
    orden = ['cmd', '/c', PYTHON_QGIS] if PYTHON_QGIS.lower().endswith('.bat') else [PYTHON_QGIS]
    salida = subprocess.run(orden + [COMPROBAR, ruta], capture_output=True, text=True,
                            encoding='utf-8', timeout=240)
    linea = [l for l in salida.stdout.splitlines() if l.startswith('{')]
    assert linea, salida.stderr[-2000:]
    d = json.loads(linea[-1])
    esperadas = {'vias': (2090, 24), 'puntos_interes': (43, 6), 'obstaculos_compartidos': (1, 3), 'eventos': (1, 3)}
    for tabla, (n, cats) in esperadas.items():
        capa = d['capas'][tabla]
        assert capa['valida'] and capa['n'] == n and capa['src'] == 'EPSG:4258', capa
        assert capa['estilo'] and capa['renderer'] == 'categorizedSymbol' and capa['categorias'] == cats, capa
        assert capa['titulo'] and capa['licencias'], capa
    assert d['proyecto']['leido']
    assert {k: v['valida'] for k, v in d['proyecto']['capas'].items()} == {
        'Vías': True, 'Puntos de interés': True, 'Obstáculos compartidos': True, 'Eventos': True}
    assert all(v['renderer'] == 'categorizedSymbol' for v in d['proyecto']['capas'].values())
