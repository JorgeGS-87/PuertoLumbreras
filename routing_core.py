"""
routing_core.py
Construcción del grafo de routing (NetworkX) a partir de una capa de vías,
y restricciones específicas de vehículo pesado. Compartido entre vias_bp.py
(construye el grafo al cargar/recortar una capa) y /api/calcular-ruta
(aplica restricciones de camión sobre una copia del grafo).
Extraído de app.py como parte de la reorganización en blueprints (paso 4/9).
"""
from math import degrees, sin, cos, sqrt, atan2, acos

import networkx as nx
import numpy as np
from scipy.spatial import cKDTree

from utils_geo import distanciaLatLon

import logging
log = logging.getLogger(__name__)

FACTORES_VIA = {
    'motorway': 0.7,       'motorway_link': 0.75,
    'trunk': 0.8,          'trunk_link': 0.85,
    'primary': 0.9,        'primary_link': 0.95,
    'secondary': 1.0,      'secondary_link': 1.05,
    'tertiary': 1.1,       'tertiary_link': 1.15,
    'unclassified': 1.2,   'residential': 1.25,
    'living_street': 1.3,  'service': 1.35,
    'road': 1.2,           'track': 1.5,
    'path': 1.6,           'footway': 2.0,
    'pedestrian': 2.0,     'steps': 3.0,
}

# Ancho estimado por carril según tipo de vía OSM (metros)
ANCHO_CARRIL_POR_TIPO = {
    'motorway':      3.75, 'motorway_link':  3.50,
    'trunk':         3.50, 'trunk_link':     3.25,
    'primary':       3.50, 'primary_link':   3.25,
    'secondary':     3.25, 'secondary_link': 3.00,
    'tertiary':      3.00, 'tertiary_link':  2.90,
    'unclassified':  2.90,
    'residential':   3.00,
    'living_street': 2.75,
    'service':       3.00,
    'road':          2.90,
    'track':         2.50,
    'path':          1.50,
    'footway':       1.50,
    'pedestrian':    2.00,
    'steps':         1.00,
}

TIPOS_PROHIBIDOS_VEHICULOS = {'footway', 'pedestrian', 'steps', 'path', 'cycleway'}
TIPOS_PROHIBIDOS_CAMION    = TIPOS_PROHIBIDOS_VEHICULOS

ANCHO_COMODO_CAMION  = 3.5
ANCHO_MINIMO_CAMION  = 2.8

MAX_ANGULO_PENALIZAR = 120
MAX_ANGULO_FUERTE    = 120
FACTOR_ROTONDA_CURVA = 0.5


def _angulo_giro(nodo_prev, nodo_actual, nodo_next):
    """
    Calcula el ángulo de cambio de dirección en nodo_actual.
    Devuelve grados [0, 180]: 0° = recto, 90° = escuadra, 180° = inversión.
    """
    vx_in  = nodo_actual[0] - nodo_prev[0]
    vy_in  = nodo_actual[1] - nodo_prev[1]
    vx_out = nodo_next[0]   - nodo_actual[0]
    vy_out = nodo_next[1]   - nodo_actual[1]
    mag_in  = sqrt(vx_in**2  + vy_in**2)
    mag_out = sqrt(vx_out**2 + vy_out**2)
    if mag_in < 1e-12 or mag_out < 1e-12:
        return 0.0
    angulo = degrees(atan2(
        abs(vx_in * vy_out - vy_in * vx_out),
        vx_in * vx_out + vy_in * vy_out
    ))
    return angulo


def _angulo_acumulado(ruta, i, ventana=2):
    """
    Ángulo de desvío total entre la dirección de entrada al nodo i y la
    dirección resultante 'ventana' nodos más adelante.
    Devuelve [0, 180]: 0° = sin desvío, 180° = inversión completa.
    """
    if i < 1 or i + ventana >= len(ruta):
        return 0.0
    dx_in  = ruta[i][0] - ruta[i-1][0]
    dy_in  = ruta[i][1] - ruta[i-1][1]
    dx_out = ruta[i+ventana][0] - ruta[i][0]
    dy_out = ruta[i+ventana][1] - ruta[i][1]
    mag_in  = sqrt(dx_in**2 + dy_in**2)
    mag_out = sqrt(dx_out**2 + dy_out**2)
    if mag_in < 1e-12 or mag_out < 1e-12:
        return 0.0
    dot = (dx_in*dx_out + dy_in*dy_out) / (mag_in * mag_out)
    dot = max(-1.0, min(1.0, dot))
    return degrees(acos(dot))


def aplicar_restricciones_camion(G):
    """
    Penaliza aristas del grafo por anchura para vehículo pesado.
    La restricción de giros se hace de forma iterativa en calcular_ruta:
    Dijkstra calcula una ruta, se detectan giros > 120°, se bloquean esas
    aristas temporalmente y se recalcula, hasta obtener una ruta válida.
    """
    for u, v, data in list(G.edges(data=True)):
        hw    = data.get('highway', 'unclassified')
        lanes = int(data.get('lanes', 1) or 1)
        # f_camion guarda el factor aplicado, para separar en los detalles la
        # penalización por anchura (no interviene en el cálculo)
        if hw in TIPOS_PROHIBIDOS_CAMION:
            G[u][v]['weight'] *= 1e6
            G[u][v]['f_camion'] = 1e6
            continue
        ancho = ANCHO_CARRIL_POR_TIPO.get(hw, 2.90) * lanes
        if ancho < ANCHO_MINIMO_CAMION:
            G[u][v]['weight'] *= 20.0
            G[u][v]['f_camion'] = 20.0
        elif ancho < ANCHO_COMODO_CAMION:
            f = 1.0 + (ANCHO_COMODO_CAMION - ancho) / (ANCHO_COMODO_CAMION - ANCHO_MINIMO_CAMION) * 5.0
            G[u][v]['weight'] *= f
            G[u][v]['f_camion'] = f
    return G


def factor_obstruccion(obstruccion):
    """Factor de tiempo de un tramo con obstrucción 0-1 (obstáculos y eventos)."""
    return 1.0 / (1.0 - obstruccion * 0.99)


def _nombre_via(valor):
    """Nombre de la vía como texto ('' si falta o es NaN)."""
    if valor is None or isinstance(valor, float):
        return ''
    return str(valor).strip()


def _parsear_oneway(valor, junction=None):
    """
    Interpreta el atributo oneway de OSM.
    Devuelve: 'forward' | 'backward' | 'both'.
    """
    if junction is not None and str(junction).strip().lower() == 'roundabout':
        return 'forward'

    if valor is None:
        return 'both'
    v = str(valor).strip().lower()
    if v in ('yes', 'true', '1', 'roundabout'):
        return 'forward'
    if v in ('-1', 'reverse'):
        return 'backward'
    return 'both'


def _tiempo_curva_minutos(angulo_grados, maxspeed_kmh):
    """
    Tiempo extra (minutos) por frenado/aceleración en una curva o cambio
    de dirección, a partir del ángulo de giro y la velocidad de la vía.
    """
    if angulo_grados < 5:
        return 0.0

    v0_ms   = maxspeed_kmh / 3.6
    ratio   = max(0.15, 1.0 - angulo_grados / 180.0 * 0.85)
    v_curva = v0_ms * ratio

    a  = 2.0
    dv = max(0.0, v0_ms - v_curva)

    t_freno   = dv / a
    t_acel    = dv / a
    t_extra_s = t_freno + t_acel

    return t_extra_s / 60.0


def crear_grafo(gdf):
    """Construye un grafo NetworkX dirigido (DiGraph) ponderado por tiempo de viaje.
    Respeta el atributo oneway de OSM.
    """
    G = nx.DiGraph()

    for _, row in gdf.iterrows():
        maxspeed = float(row.get('maxspeed', 50) or 50)
        lanes    = int(row.get('lanes', 1) or 1)
        highway  = str(row.get('highway', 'unclassified') or 'unclassified')
        junction = row.get('junction', None)
        oneway   = _parsear_oneway(row.get('oneway'), junction)
        nombre   = _nombre_via(row.get('name'))       # solo para las indicaciones

        if oneway == 'both' and highway in ('motorway', 'motorway_link'):
            oneway = 'forward'

        if highway in TIPOS_PROHIBIDOS_VEHICULOS:
            continue

        factor  = FACTORES_VIA.get(highway, 1.2)
        f_lanes = 0.8 if lanes >= 3 else (0.9 if lanes == 2 else 1.0)

        geom  = row.geometry
        lines = [geom] if geom.geom_type == 'LineString' else list(geom.geoms)

        for line in lines:
            coords = [(c[0], c[1]) for c in line.coords]
            n = len(coords)
            for i in range(n - 1):
                s, e    = coords[i], coords[i+1]
                dist_km = distanciaLatLon((s[1], s[0]), (e[1], e[0])) / 1000
                tiempo  = dist_km / maxspeed * 60

                t_curva = 0.0
                if i > 0:
                    angulo = _angulo_giro(coords[i-1], coords[i], coords[i+1])
                    t_curva = _tiempo_curva_minutos(angulo, maxspeed)
                    if junction is not None and str(junction).strip().lower() == 'roundabout':
                        t_curva *= FACTOR_ROTONDA_CURVA

                tiempo_total = tiempo + t_curva
                peso         = tiempo_total * factor * f_lanes

                attrs = dict(weight=peso, distancia_km=dist_km,
                             tiempo_minutos=tiempo_total, tiempo_base=tiempo_total,
                             peso_base=peso,
                             maxspeed=maxspeed, lanes=lanes, highway=highway,
                             nombre=nombre)

                if oneway == 'forward':
                    G.add_edge(s, e, **attrs)
                elif oneway == 'backward':
                    G.add_edge(e, s, **attrs)
                else:
                    G.add_edge(s, e, **attrs)
                    G.add_edge(e, s, **attrs)

    sentido_unico = sum(1 for u, v in G.edges() if not G.has_edge(v, u))
    log.info("Grafo dirigido: %d nodos, %d aristas (%d en sentido único)",
         G.number_of_nodes(), G.number_of_edges(), sentido_unico)
    if G.number_of_nodes():
        _indice_nodos(G)   # índice espacial: se construye una sola vez, al crear el grafo
    return G


VELOCIDAD_PIE_KMH       = 5.0
VELOCIDAD_ESCALERAS_KMH = 2.5
TIPOS_EXCLUIDOS_PIE     = {'motorway', 'motorway_link', 'construction'}
FACTOR_COSTE_PIE        = {'trunk': 1.5, 'trunk_link': 1.5}   # se permite, pero se evita si hay otra opción


def crear_grafo_peatonal(gdf):
    """Grafo para ir a pie: todas las vías en los dos sentidos (sin sentido único
    ni restricciones de giro), a 5 km/h (2,5 km/h en escaleras). Incluye aceras,
    sendas, caminos y escaleras; excluye autovías/autopistas y vías en obras.
    El peso es el tiempo, con coste x1,5 en trunk; tiempo_minutos es el tiempo real.
    """
    G = nx.DiGraph()
    for _, row in gdf.iterrows():
        highway = str(row.get('highway', 'unclassified') or 'unclassified')
        if highway in TIPOS_EXCLUIDOS_PIE:
            continue
        nombre = _nombre_via(row.get('name'))
        vel    = VELOCIDAD_ESCALERAS_KMH if highway == 'steps' else VELOCIDAD_PIE_KMH
        coste  = FACTOR_COSTE_PIE.get(highway, 1.0)
        geom   = row.geometry
        lines  = [geom] if geom.geom_type == 'LineString' else list(geom.geoms)
        for line in lines:
            coords = [(c[0], c[1]) for c in line.coords]
            for s, e in zip(coords, coords[1:]):
                dist_km = distanciaLatLon((s[1], s[0]), (e[1], e[0])) / 1000
                tiempo  = dist_km / vel * 60
                attrs = dict(weight=tiempo * coste, distancia_km=dist_km,
                             tiempo_minutos=tiempo, tiempo_base=tiempo,
                             peso_base=tiempo * coste, maxspeed=vel, lanes=1,
                             highway=highway, nombre=nombre)
                G.add_edge(s, e, **attrs)
                G.add_edge(e, s, **dict(attrs))
    log.info("Grafo peatonal: %d nodos, %d aristas", G.number_of_nodes(), G.number_of_edges())
    if G.number_of_nodes():
        _indice_nodos(G)
    return G


def _indice_nodos(grafo):
    """Devuelve (cKDTree, lista_de_nodos). Se construye una vez y se guarda en grafo.graph."""
    idx = grafo.graph.get('_idx_nodos')
    if idx is None:
        nodos = list(grafo.nodes())
        if not nodos:
            raise ValueError('El grafo no tiene nodos')
        idx = (cKDTree(np.asarray(nodos, dtype=float)), nodos)
        grafo.graph['_idx_nodos'] = idx
    return idx


def nodo_cercano(grafo, punto):
    """Devuelve el nodo del grafo más cercano al punto (lon, lat)."""
    tree, nodos = _indice_nodos(grafo)
    _, i = tree.query(punto)
    return nodos[int(i)]