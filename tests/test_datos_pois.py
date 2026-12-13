"""Calidad de los datos de puntos de interés (static/data/PuntosDinteres.zip)."""
import os
import re
import sys

import pytest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZIP_POIS = os.path.join(RAIZ, 'static', 'data', 'PuntosDinteres.zip')
sys.path.insert(0, os.path.join(RAIZ, 'scripts'))

# Caracteres típicos de mojibake: CP850 leído como Latin-1 (Ö à ¡ ¢ ¥...),
# UTF-8 leído como Latin-1 (Ã Â), controles C1 y el carácter de sustitución.
MOJIBAKE = re.compile('[ÖàÃÂ¡¢£¤¥¦§¨µ\u0080-\u009f�]')


@pytest.fixture(scope='module')
def pois():
    from puntos_bp import leer_puntos_zip
    capas, total, _ = leer_puntos_zip(ZIP_POIS)
    assert total > 0
    return capas


def test_textos_de_poi_sin_mojibake(pois):
    malos = []
    for capa, gdf in pois.items():
        for col in gdf.columns:
            if col == 'geometry':
                continue
            for valor in gdf[col].dropna().astype(str):
                if MOJIBAKE.search(valor):
                    malos.append(f'{capa} / {col}: {valor}')
    assert not malos, 'Textos con la codificación rota:\n' + '\n'.join(malos)


def test_crs_de_los_pois_es_web_mercator():
    import zipfile
    with zipfile.ZipFile(ZIP_POIS) as z:
        assert 'Web_Mercator' in z.read('POIs.prj').decode()
        assert z.read('POIs.cpg').strip() == b'UTF-8'


def test_categorias_existentes_intactas(pois):
    assert {k: len(v) for k, v in pois.items() if k != 'Centros de salud'} == {
        'Centros Escolares': 7, 'Farmacias': 4, 'Gasolineras': 4, 'Monumento': 4, 'Restaurantes': 16}


def test_centros_de_salud(pois):
    from shapely.geometry import Point
    salud = pois['Centros de salud']
    assert len(salud) == 8
    assert set(salud['subtipo']) <= {'Hospital', 'Centro de salud', 'Consultorio'}
    assert set(salud['fuente']) <= {'OSM', 'MurciaSalud + CartoCiudad'}
    assert salud['Nombre'].is_unique
    assert any('RAFAEL MÉNDEZ' in n for n in salud['Nombre'])
    # Todos a menos de 30 km del pueblo (cálculo en ETRS89 / UTM 30N)
    utm = salud.to_crs(25830)
    centro = __import__('geopandas').GeoSeries([Point(-1.8104, 37.5598)], crs=4326).to_crs(25830)[0]
    assert (utm.distance(centro) < 30_000).all()


def test_pois_anteriores_sin_subtipo_ni_fuente(pois):
    for capa, gdf in pois.items():
        if capa == 'Centros de salud':
            continue
        assert gdf['subtipo'].isna().all() and gdf['fuente'].isna().all(), capa


@pytest.mark.parametrize('roto,bien', [
    ('GARCÖA CABALLERO', 'GARCÍA CABALLERO'),
    ('GàMEZ', 'GÓMEZ'),
    ('Av. de Almer¡a, 32', 'Av. de Almería, 32'),
    ('Regi¢n de Murcia', 'Región de Murcia'),
    ('PURÍSIMA CONCEPCIÓN', 'PURÍSIMA CONCEPCIÓN'),   # bien escrito: no se toca
    ('Autovía A7', 'Autovía A7'),
])
def test_reparar_cp850(roto, bien):
    from arreglar_codificacion import reparar
    assert reparar(roto) == bien
    assert reparar(bien) == bien                       # idempotente
