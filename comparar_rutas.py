"""
comparar_rutas.py
Compara las rutas de la capa actual con las de OTRA fuente de vías (GeoJSON o ZIP).
No modifica el motor ni las capas.

Uso:
  python comparar_rutas.py DB\\originales\\vias.geojson
  python comparar_rutas.py otra_fuente.geojson

Salida:
  - Tabla por pareja (referencia + aleatorias sobre la red) con distancia, tiempo,
    diferencia y cobertura geométrica.
  - Para parejas con cobertura < 90 %: tramos exclusivos de cada ruta, distancia de
    esos tramos a la otra red y tiempo en sentido único.
  - comparacion/*_tramos.geojson: un registro por tramo con highway, sentido_unico,
    tiempo_min, peso y componente de la red.
"""
import collections
import json
import os
import random
import sys

import geopandas as gpd
import networkx as nx
from shapely.geometry import LineString

from utils_geo import EPSG4258, normalizar_lanes, normalizar_maxspeed, distanciaLatLon
from routing_core import crear_grafo, nodo_cercano

ORIGEN_REF     = (-1.8112903833389284, 37.55838237402501)   # (lon, lat)
DESTINO_REF    = (-1.8103730678558352, 37.56300049930216)
N_ALEATORIAS   = 20
SEMILLA        = 7
TOLERANCIA_M   = 15          # distancia para cobertura geométrica
MAX_SNAP_M    = 30           # el punto debe tener vía a menos de esta distancia
UMBRAL_COB     = 90          # por debajo, se analiza y exporta la pareja
CARPETA_SALIDA = 'comparacion'

_cache_comp = {}


# ── Carga ─────────────────────────────────────────────────────────────────────

def cargar_fuente(ruta):
    """Carga un GeoJSON o ZIP de vías con la misma normalización que el servidor."""
    if ruta.lower().endswith('.zip'):
        gdf = EPSG4258(ruta)
    else:
        fc = json.load(open(ruta, encoding='utf-8'))
        gdf = gpd.GeoDataFrame.from_features(fc['features'], crs='EPSG:4258')
    for col in ('maxspeed', 'lanes', 'oneway', 'highway', 'junction'):
        if col not in gdf.columns:
            gdf[col] = None
    gdf['lanes']    = gdf['lanes'].apply(normalizar_lanes)
    gdf['maxspeed'] = gdf['maxspeed'].apply(normalizar_maxspeed)
    return gdf


# ── Rutas ─────────────────────────────────────────────────────────────────────

def ruta_y_medidas(G, origen, destino, max_snap_m=MAX_SNAP_M):
    """Devuelve (ruta, km, min) o (None, motivo)."""
    no = nodo_cercano(G, origen)
    nd = nodo_cercano(G, destino)
    if distanciaLatLon((origen[1], origen[0]), (no[1], no[0])) > max_snap_m:
        return None, f'origen sin vía a {max_snap_m} m'
    if distanciaLatLon((destino[1], destino[0]), (nd[1], nd[0])) > max_snap_m:
        return None, f'destino sin vía a {max_snap_m} m'
    if no == nd:
        return None, 'mismo nodo (sin red en la zona)'
    try:
        ruta = nx.shortest_path(G, no, nd, weight='weight')
    except nx.NetworkXNoPath:
        return None, 'sin camino'
    km = mn = 0.0
    for u, v in zip(ruta, ruta[1:]):
        km += G[u][v].get('distancia_km', 0)
        mn += G[u][v].get('tiempo_minutos', 0)
    return ruta, round(km, 3), round(mn, 2)


def pares_en_red(G_act, G_alt, n=N_ALEATORIAS, seed=SEMILLA):
    """Parejas de nodos de la capa actual con vía a MAX_SNAP_M en la otra capa."""
    rnd = random.Random(seed)
    nodos = sorted(G_act.nodes())

    def en_red(p):
        c = nodo_cercano(G_alt, p)
        return distanciaLatLon((p[1], p[0]), (c[1], c[0])) <= MAX_SNAP_M

    pares, intentos = [], 0
    while len(pares) < n and intentos < 5000:
        intentos += 1
        o, d = rnd.choice(nodos), rnd.choice(nodos)
        if o != d and en_red(o) and en_red(d):
            pares.append((o, d))
    return pares


# ── Métricas ──────────────────────────────────────────────────────────────────

def cobertura_geometrica(ra, rb):
    """% de la longitud de la ruta A que queda a menos de TOLERANCIA_M de la ruta B."""
    if len(ra) < 2 or len(rb) < 2:
        return 0.0
    A = gpd.GeoSeries([LineString(ra)], crs=4258).to_crs(25830).iloc[0]
    B = gpd.GeoSeries([LineString(rb)], crs=4258).to_crs(25830).iloc[0]
    if A.length == 0:
        return 0.0
    return round(A.intersection(B.buffer(TOLERANCIA_M)).length / A.length * 100, 1)


def aristas(ruta):
    return set(zip(ruta, ruta[1:]))


def exclusivas(G, ruta_propia, ruta_ajena):
    """Tramos que solo usa una de las dos rutas: total, sentido único y tipos de vía."""
    solo = aristas(ruta_propia) - aristas(ruta_ajena)
    unicos = sum(1 for u, v in solo if not G.has_edge(v, u))
    tipos = collections.Counter(G[u][v].get('highway', '?') for u, v in solo)
    return len(solo), unicos, tipos.most_common(2)


def distancia_a_otra(G_otra, tramos):
    """Mediana (m) de la distancia de cada tramo al nodo más cercano de la otra red,
    y % de tramos a menos de 30 m."""
    ds = []
    for u, v in tramos:
        m = ((u[0] + v[0]) / 2, (u[1] + v[1]) / 2)     # (lon, lat)
        c = nodo_cercano(G_otra, m)
        ds.append(distanciaLatLon((m[1], m[0]), (c[1], c[0])))
    if not ds:
        return None, 0.0
    ds.sort()
    return round(ds[len(ds) // 2], 1), round(sum(d <= 30 for d in ds) / len(ds) * 100, 1)


def componentes(G):
    """Mapa nodo -> id de componente conexa. Se calcula una vez por grafo."""
    k = id(G)
    if k not in _cache_comp:
        comp = {}
        for i, c in enumerate(nx.connected_components(G.to_undirected())):
            for n in c:
                comp[n] = i
        _cache_comp[k] = comp
    return _cache_comp[k]


def resumen_ruta(G, ruta):
    """% del tiempo de la ruta en sentido único y los tipos de vía más usados."""
    tiempo = sentido = 0.0
    tipos = collections.Counter()
    for u, v in zip(ruta, ruta[1:]):
        d = G[u][v]
        t = d.get('tiempo_minutos', 0)
        tiempo += t
        tipos[d.get('highway', '?')] += 1
        if not G.has_edge(v, u):
            sentido += t
    return round(sentido / tiempo * 100, 1) if tiempo else 0.0, tipos.most_common(3)


# ── Exportación ───────────────────────────────────────────────────────────────

def exportar(nombre, ra, rb, Ga, Go):
    """Un registro por tramo con los atributos que usa el motor."""
    os.makedirs(CARPETA_SALIDA, exist_ok=True)
    slug = nombre.replace(' ', '_')
    for etiqueta, ruta, G in (('actual', ra, Ga), ('otra', rb, Go)):
        if not ruta or len(ruta) < 2:
            continue
        comp = componentes(G)
        filas, geoms = [], []
        for u, v in zip(ruta, ruta[1:]):
            d = G[u][v]
            filas.append({
                'ruta': nombre, 'fuente': etiqueta,
                'highway': d.get('highway'),
                'sentido_unico': not G.has_edge(v, u),
                'tiempo_min': round(d.get('tiempo_minutos', 0), 4),
                'peso': round(d.get('weight', 0), 4),
                'componente': comp.get(u),
            })
            geoms.append(LineString([u, v]))
        gdf = gpd.GeoDataFrame(filas, geometry=geoms, crs='EPSG:4258')
        gdf.to_file(os.path.join(CARPETA_SALIDA, f'{slug}_{etiqueta}_tramos.geojson'),
                    driver='GeoJSON')


# ── Principal ─────────────────────────────────────────────────────────────────

def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return
    otra = sys.argv[1]

    actual = cargar_fuente('static/data/Vías_PuertoLumbreras.zip')
    alt    = cargar_fuente(otra)
    Ga, Go = crear_grafo(actual), crear_grafo(alt)

    pares = [('referencia', ORIGEN_REF, DESTINO_REF)] + \
            [(f'aleatoria {i+1}', o, d) for i, (o, d) in enumerate(pares_en_red(Ga, Go))]

    print(f"\n{'ruta':14s} {'km act':>8s} {'km otra':>8s} {'min act':>8s} {'min otra':>9s} {'dif':>7s}  {'cobertura':>9s}")
    difs = []
    for nombre, o, d in pares:
        ra, *ma = ruta_y_medidas(Ga, o, d)
        rb, *mb = ruta_y_medidas(Go, o, d)
        if ra is None or rb is None:
            fallos = []
            if ra is None: fallos.append(f'actual: {ma[0]}')
            if rb is None: fallos.append(f'otra: {mb[0]}')
            print(f"{nombre:14s} sin ruta -> {'; '.join(fallos)}")
            continue
        ka, ta = ma
        kb, tb = mb
        dif = (tb - ta) / ta * 100 if ta else 0.0
        difs.append(abs(dif))
        cob = cobertura_geometrica(ra, rb)
        print(f"{nombre:14s} {ka:8.3f} {kb:8.3f} {ta:8.2f} {tb:9.2f} {dif:+6.1f}%  {cob:8.1f}%")

        if cob < UMBRAL_COB:
            na, ua, ta_tipos = exclusivas(Ga, ra, rb)
            nb, ub, tb_tipos = exclusivas(Go, rb, ra)
            print(f"    solo actual: {na} tramos, {ua} de sentido único, {ta_tipos}")
            print(f"    solo otra:   {nb} tramos, {ub} de sentido único, {tb_tipos}")
            med_a, pct_a = distancia_a_otra(Go, aristas(ra) - aristas(rb))
            med_b, pct_b = distancia_a_otra(Ga, aristas(rb) - aristas(ra))
            print(f"    solo actual -> dist. mediana a otra: {med_a} m, {pct_a}% a <=30 m")
            print(f"    solo otra   -> dist. mediana a actual: {med_b} m, {pct_b}% a <=30 m")
            exportar(nombre, ra, rb, Ga, Go)
            pa, ta_top = resumen_ruta(Ga, ra)
            pb, tb_top = resumen_ruta(Go, rb)
            print(f"    tiempo en sentido único: actual {pa}%  otra {pb}%")
            print(f"    tipos usados: actual {ta_top}  otra {tb_top}")

    print(f"\nParejas comparables: {len(difs)}")
    if difs:
        s = sorted(difs)
        print(f"Diferencia de tiempo (valor absoluto): mediana {s[len(s)//2]:.1f}%, máxima {s[-1]:.1f}%")
    else:
        print("No hay parejas comparables: revisa MAX_SNAP_M o las capas cargadas.")
    print(f"Tramos exportados en: {CARPETA_SALIDA}/")


if __name__ == '__main__':
    main()