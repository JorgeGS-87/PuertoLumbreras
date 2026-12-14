"""Intérprete de expresiones de /tabla (expresiones.py): gramática tipo QGIS,
lógica de tres valores con NULL, límites y entradas maliciosas (nunca se ejecuta
código: todo lo que no está en la gramática es un error con posición)."""
import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point

from expresiones import MAX_LONGITUD, ErrorExpresion, analizar, evaluar


@pytest.fixture()
def gdf():
    return gpd.GeoDataFrame({
        'fid':      [1, 2, 3, 4, 5],
        'name':     ['Calle Mayor', 'Calle Cruz', None, 'Avenida de Andalucía', 'calle mayor'],
        'highway':  ['residential', 'residential', 'track', 'primary', 'service'],
        'maxspeed': ['30', '50', None, '50', 'None'],
        'lanes':    [1, 2, 1, 2, None],
    }, geometry=[LineString([(-1.81, 37.56), (-1.80, 37.56)]), LineString([(-1.81, 37.56), (-1.811, 37.561)]),
                 Point(-1.8, 37.5).buffer(0.001).exterior, LineString([(-1.82, 37.55), (-1.70, 37.55)]),
                 LineString([(-1.8, 37.6), (-1.8001, 37.6)])], crs='EPSG:4258')


def fids(expr, gdf):
    return sorted(gdf.loc[evaluar(expr, gdf).values, 'fid'].tolist())


@pytest.mark.parametrize('expr, esperado', [
    ("\"highway\" = 'residential'", [1, 2]),
    ("highway = 'residential'", [1, 2]),                           # campo sin comillas, como QGIS
    ("\"maxspeed\" >= 50 AND \"highway\" <> 'residential'", [4]),   # texto numérico comparado como número
    ("maxspeed = '50'", [2, 4]),
    ("name LIKE 'Calle %'", [1, 2]),                                # LIKE distingue mayúsculas
    ("name ILIKE 'calle%'", [1, 2, 5]),
    ("name NOT LIKE 'Calle%'", [4, 5]),                             # NULL no cumple ni LIKE ni NOT LIKE
    ("highway IN ('primary', 'track')", [3, 4]),
    ("highway NOT IN ('primary', 'track')", [1, 2, 5]),
    ("name IS NULL", [3]),
    ("maxspeed IS NULL", [3, 5]),                                   # 'None' en el shapefile cuenta como NULL
    ("name IS NOT NULL AND lanes = 2", [2, 4]),
    ("NOT (highway = 'residential' OR lanes = 2)", [3]),            # lanes NULL → NOT NULL = NULL → falso
    ("lanes * 2 >= 4", [2, 4]),
    ("lower(name) = 'calle mayor'", [1, 5]),
    ("upper(highway) = 'PRIMARY'", [4]),
    ("length(name) > 11", [4]),
    ("coalesce(name, 'sin nombre') = 'sin nombre'", [3]),
    ("name || ' (' || highway || ')' = 'Calle Cruz (residential)'", [2]),
    ("$id IN (2, 5)", [2, 5]),
    ("$length > 5000", [4]),                                        # metros (EPSG:25830)
    ("round($length / 1000) = 11", [4]),
    ("-lanes < -1", [2, 4]),
    ("TRUE", [1, 2, 3, 4, 5]),
    ("name = NULL", []),                                            # comparar con NULL nunca es cierto
])
def test_expresiones_validas(gdf, expr, esperado):
    assert fids(expr, gdf) == esperado


@pytest.mark.parametrize('expr, trozo', [
    ('', 'Escribe una expresión'),
    ("highway = ", 'incompleta'),
    ("highway = 'residential", 'comilla simple'),
    ('"highway = 1', 'comilla doble'),
    ('nada = 1', 'Campo desconocido «nada»'),
    ('highway = 1 1', 'Sobra'),
    ('lanes', 'condición'),
    ("highway LIKE name", 'patrón'),
    ("highway IN (name)", 'valores fijos'),
    ('foo(1) = 1', 'Función desconocida'),
    ('round(lanes, 99) = 1', 'entero entre 0 y 10'),
    ('$fid = 1', 'Variable desconocida'),
])
def test_expresiones_invalidas_dan_mensaje(gdf, expr, trozo):
    with pytest.raises(ErrorExpresion) as e:
        evaluar(expr, gdf)
    assert trozo in e.value.mensaje


@pytest.mark.parametrize('expr', [
    '__import__("os").system("calc")',
    "os.system('calc')",
    "highway = 'x'; DROP TABLE vias",
    "eval('1')",
    "highway = `ls`",
    "lambda: 1",
    "[c for c in ()]",
    "getattr(highway, 'x')",
    '{}.__class__',
    "highway = 'a' -- comentario",
])
def test_codigo_malicioso_se_rechaza_sin_ejecutar(gdf, expr):
    with pytest.raises(ErrorExpresion):
        evaluar(expr, gdf)


def test_posicion_del_error(gdf):
    with pytest.raises(ErrorExpresion) as e:
        evaluar("highway = 'x' AND ; 1", gdf)
    assert e.value.pos == 18
    assert e.value.como_dict() == {'error': 'Carácter no permitido «;»', 'posicion': 18}


def test_limites_de_longitud_y_anidamiento(gdf):
    with pytest.raises(ErrorExpresion, match='demasiado larga'):
        analizar('1 = 1 AND ' * 60)
    assert len('1 = 1 AND ' * 60) > MAX_LONGITUD
    with pytest.raises(ErrorExpresion, match='anidada'):
        analizar('(' * 30 + '1 = 1' + ')' * 30)
    with pytest.raises(ErrorExpresion, match='anidada'):
        analizar('NOT ' * 30 + 'TRUE')
    assert fids('(' * 5 + "highway = 'track'" + ')' * 5, gdf) == [3]


def test_comilla_simple_escapada(gdf):
    gdf.loc[0, 'name'] = "Calle d'Or"
    assert fids("name = 'Calle d''Or'", gdf) == [1]


def test_no_acepta_texto_que_no_sea_str(gdf):
    with pytest.raises(ErrorExpresion):
        evaluar(['highway'], gdf)
