import io
import math
import zipfile

import geopandas as gpd
import pytest
from shapely.geometry import LineString

from routing_core import crear_grafo, nodo_cercano, _angulo_giro
from utils_zip import ZipInseguroError, _extraer_zip_seguro
from ogc_bp import _xml_txt, _wfs_typename
from sockets import _coord, _nivel, _id_bd


def _gdf(filas):
    return gpd.GeoDataFrame(
        [{'geometry': LineString(c), 'highway': h, 'maxspeed': 50, 'lanes': 1, 'oneway': o}
         for c, h, o in filas], crs='EPSG:4258')


# ── routing_core ──────────────────────────────────────────────
def test_oneway_solo_una_direccion():
    G = crear_grafo(_gdf([([(0, 0), (0.001, 0)], 'residential', 'yes')]))
    assert G.has_edge((0, 0), (0.001, 0))
    assert not G.has_edge((0.001, 0), (0, 0))

def test_via_bidireccional():
    G = crear_grafo(_gdf([([(0, 0), (0.001, 0)], 'residential', None)]))
    assert G.has_edge((0, 0), (0.001, 0)) and G.has_edge((0.001, 0), (0, 0))

def test_vias_peatonales_excluidas():
    G = crear_grafo(_gdf([([(0, 0), (0.001, 0)], 'footway', None)]))
    assert G.number_of_edges() == 0

def test_nodo_cercano_coincide_con_busqueda_lineal():
    G = crear_grafo(_gdf([([(0, 0), (0.001, 0), (0.001, 0.001)], 'residential', None)]))
    for p in [(0.0004, 0.0001), (0.0011, 0.0009), (-1, -1)]:
        esperado = min(G.nodes(), key=lambda n: (n[0]-p[0])**2 + (n[1]-p[1])**2)
        assert nodo_cercano(G, p) == esperado

def test_indice_sobrevive_a_la_copia():
    G = crear_grafo(_gdf([([(0, 0), (0.001, 0)], 'residential', None)]))
    assert '_idx_nodos' in G.copy().graph

def test_angulo_giro():
    assert _angulo_giro((0, 0), (1, 0), (2, 0)) == pytest.approx(0)
    assert _angulo_giro((0, 0), (1, 0), (1, 1)) == pytest.approx(90)
    assert _angulo_giro((0, 0), (1, 0), (0, 0)) == pytest.approx(180)


# ── utils_zip ─────────────────────────────────────────────────
def _zip_bytes(nombre):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr(nombre, 'x')
    return buf.getvalue()

def test_zip_slip_rechazado(tmp_path):
    zp = tmp_path / 'malo.zip'
    zp.write_bytes(_zip_bytes('../evil.txt'))
    with pytest.raises(ZipInseguroError):
        _extraer_zip_seguro(str(zp), str(tmp_path / 'out'))
    assert not (tmp_path / 'evil.txt').exists()

def test_zip_normal_se_extrae(tmp_path):
    zp = tmp_path / 'bueno.zip'
    zp.write_bytes(_zip_bytes('capa.shp'))
    _extraer_zip_seguro(str(zp), str(tmp_path / 'out'))
    assert (tmp_path / 'out' / 'capa.shp').exists()


# ── OGC ───────────────────────────────────────────────────────
def test_xml_escapa():
    assert _xml_txt('Bar Pepe & Hijos <1>') == 'Bar Pepe &amp; Hijos &lt;1&gt;'

def test_xml_quita_caracteres_ilegales():
    assert _xml_txt('a\x00b') == 'ab'

@pytest.mark.parametrize('raw,esperado', [
    ('georuta:vias', 'vias'), ('PUNTOS', 'puntos'), (None, 'vias'),
    ('a"><evil/>', None), ('otra', None)])
def test_typename(raw, esperado):
    assert _wfs_typename(raw) == esperado


# ── WebSocket ─────────────────────────────────────────────────
@pytest.mark.parametrize('v,ok', [(37.56, True), ('37.56', True), ('abc', False),
                                  (None, False), (float('nan'), False),
                                  (float('inf'), False), (10.0, False)])
def test_coord_lat(v, ok):
    assert (_coord(v, 37.35, 38.75) is not None) == ok

@pytest.mark.parametrize('v,esperado', [(1, 1), ('3', 3), (0, None), (4, None), ('x', None)])
def test_nivel(v, esperado):
    assert _nivel(v) == esperado

def test_id_bd():
    assert _id_bd('7') == 7 and _id_bd('x') is None and _id_bd(None) is None