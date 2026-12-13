"""
rutas_bp.py
Blueprint de cálculo de rutas (Dijkstra sobre el grafo de vías con
obstáculos, eventos, factores temporales, vehículo pesado y modo emergencia)
y estado del servidor.

Formato de petición antiguo (v1/v2): tipo_vehiculo = coche | camion, emergencia.
Formato nuevo (v3): vehiculo = coche | camion | pie y emergencia por separado;
además eventos (polígonos por tramo), salida (hora local de Europe/Madrid,
'AAAA-MM-DDTHH:MM'), alternativas (0-2) y detalles (incidencias e indicaciones).
Sin los campos nuevos, la respuesta es la misma que antes (tests/test_rutas_referencia.py).
Extraído de app.py como parte de la reorganización en blueprints (paso 6/9).
"""
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

import networkx as nx
from flask import Blueprint, jsonify, request
from shapely.geometry import Point, Polygon
from shapely.prepared import prep
from trafico import aplicar_trafico_real

from math import atan2, cos, degrees, radians
import state
from utils_geo import distanciaLatLon, normalizar_texto
from routing_core import (aplicar_restricciones_camion, _angulo_giro,
                          _angulo_acumulado, nodo_cercano,
                          crear_grafo_peatonal, factor_obstruccion)

import logging
log = logging.getLogger(__name__)

rutas_bp = Blueprint('rutas_bp', __name__)

# ── Constantes de payload ───────────────────────────────────────────────────
MAX_OBSTACULOS = 500
MAX_PESOS      = 20000
MAX_EVENTOS    = 200
MAX_VERTICES_EVENTO = 500

# Hora local de las peticiones de v3 (parámetro salida y horario de los eventos)
ZONA_MADRID = ZoneInfo('Europe/Madrid')

# Grafo peatonal: se construye la primera vez que se pide una ruta a pie
_pie_lock  = threading.Lock()
_pie_cache = {'gdf': None, 'G': None}

_ESTADO_OBS = [0.00, 0.33, 0.67, 0.99]  # índice = estado 0-3

# ── Momento: periodos críticos por tipo de POI ──────────────────────────────
PERIODOS_CRITICOS = {
    'colegios': {
        'dias': [1, 2, 3, 4, 5],
        'horarios': [
            {'inicio': 8,    'fin': 9,    'factor': 1.6},
            {'inicio': 13.5, 'fin': 14.5, 'factor': 1.3},
            {'inicio': 17,   'fin': 17.5, 'factor': 1.6},
        ],
        'tipos':  ['colegio', 'colegios', 'centro escolar', 'centros escolares', 'school', 'college', 'kindergarten', 'university', 'educacion', 'educaci'],
        'radio':  80,
    },
    'iglesias': {
        'dias': [7],
        'horarios': [{'inicio': 10, 'fin': 13, 'factor': 1.3}],
        'tipos':  ['iglesia', 'church', 'chapel', 'cathedral', 'parroquia'],
        'radio':  100,
    },
    'oficinas': {
        'dias': [1, 2, 3, 4, 5],
        'horarios': [
            {'inicio': 7.5, 'fin': 9,    'factor': 1.6},
            {'inicio': 14,  'fin': 15,   'factor': 1.3},
            {'inicio': 18,  'fin': 19.5, 'factor': 1.6},
        ],
        'tipos':  ['office', 'oficina', 'commercial', 'industrial', 'ayuntamiento'],
        'radio':  150,
    },
    'ocio': {
        'dias': [5, 6, 7],
        'horarios': [
            {'inicio': 20, 'fin': 24, 'factor': 1.6},
            {'inicio': 12, 'fin': 15, 'factor': 1.3},
        ],
        'tipos':  ['restaurant', 'bar', 'pub', 'cafe', 'cinema', 'theatre', 'restaurante'],
        'radio':  60,
    },
}
COLS_TIPO = ['tipo', 'amenity', 'building', 'denCorta', 'tipo_centr']

TIPOS_CONTRAMANO_EXCLUIDOS = {'motorway', 'motorway_link', 'trunk', 'trunk_link'}

ANGULO_MAX_CAMION     = 120
ANGULO_MAX_COCHE      = 140
ANGULO_MAX_COCHE_ACUM = 140
VENTANA_ACUMULADO     = 2
MAX_ITERACIONES       = 15


@rutas_bp.route('/api/status')
def status():
    """Estado actual del servidor y de las capas cargadas."""
    info = {
        'status': 'online',
        'vias_cargadas': state.vias_gdf is not None,
        'vias_personalizadas': state.vias_es_personalizada,
        'grafo_listo':   state.grafo_vias is not None,
        'puntos_capas':  list(state.PuntosDinteres_dic.keys()),
    }
    if state.vias_gdf is not None:
        info['vias_count'] = len(state.vias_gdf)
    return jsonify(info)


def _validar_coord(punto):
    """Devuelve (lat, lon) como float si son válidos y están en rango, o None."""
    try:
        lat = float(punto['lat'])
        lon = float(punto['lon'])
    except (TypeError, ValueError, KeyError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def _fmt_tiempo_legible(minutos):
    total_seg = round(minutos * 60)
    h = total_seg // 3600
    m = (total_seg % 3600) // 60
    s = total_seg % 60
    if h > 0:
        return f"{h}h {m}min {s}s" if s else f"{h}h {m}min"
    if m > 0:
        return f"{m}min {s}s" if s else f"{m}min"
    return f"{s}s"


def _parsear_fecha(valor):
    """'AAAA-MM-DDTHH:MM' (hora local de Europe/Madrid, sin zona) -> datetime sin zona, o None."""
    if not isinstance(valor, str) or not (10 <= len(valor) <= 32):
        return None
    try:
        f = datetime.fromisoformat(valor.strip())
    except ValueError:
        return None
    if f.tzinfo is not None:
        f = f.astimezone(ZONA_MADRID).replace(tzinfo=None)
    return f


def _ahora_madrid():
    return datetime.now(ZONA_MADRID).replace(tzinfo=None)


def _grafo_peatonal():
    """Grafo para ir a pie, construido la primera vez y reutilizado mientras no cambie la capa de vías."""
    with _pie_lock:
        gdf = state.vias_gdf
        if gdf is None:
            return None
        if _pie_cache['gdf'] is not gdf:
            _pie_cache['G'] = crear_grafo_peatonal(gdf)
            _pie_cache['gdf'] = gdf
        return _pie_cache['G']


def _eventos_validos(lista, salida):
    """Eventos (polígonos) activos a la hora de salida, listos para aplicar a las aristas."""
    validos = []
    for k, ev in enumerate(lista):
        if not isinstance(ev, dict):
            continue
        verts = ev.get('vertices')
        if not isinstance(verts, list) or not (3 <= len(verts) <= MAX_VERTICES_EVENTO):
            continue
        try:
            coords = [(float(p[1]), float(p[0])) for p in verts]          # [lat, lon] -> (lon, lat)
        except (TypeError, ValueError, IndexError):
            continue
        if not all(-90 <= la <= 90 and -180 <= lo <= 180 for lo, la in coords):
            continue
        try:
            if 'obstruccion' in ev:
                obstr = float(ev['obstruccion'])
            else:
                obstr = _ESTADO_OBS[max(1, min(3, int(ev.get('nivel', 1))))]
        except (TypeError, ValueError):
            continue
        obstr = max(0.0, min(0.99, obstr))
        inicio, fin = _parsear_fecha(ev.get('inicio')), _parsear_fecha(ev.get('fin'))
        if inicio and salida < inicio or fin and salida >= fin:
            continue                                                       # fuera de su horario
        poly = Polygon(coords)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty or obstr <= 0:
            continue
        validos.append({'id': str(ev.get('id', k))[:64], 'nombre': str(ev.get('nombre') or '')[:120],
                        'obstruccion': obstr, 'factor': factor_obstruccion(obstr),
                        'poly': prep(poly), 'bounds': poly.bounds})
    return validos


def _ruta_con_giros(G, nodo_ori, nodo_dst, giro, peso='weight'):
    """
    Dijkstra con recálculo iterativo para restricciones de giro: calcula una ruta,
    detecta giros por encima del máximo, retira esas aristas y recalcula.
    `giro` = (aplicar, angulo_max, acumulado). Restaura siempre las aristas retiradas.
    Devuelve la lista de nodos, o None si no hay camino.
    """
    aplicar, angulo_max, acumulado = giro
    bloqueadas = {}
    try:
        for iteracion in range(MAX_ITERACIONES):
            try:
                ruta = nx.shortest_path(G, nodo_ori, nodo_dst, weight=peso)
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                return None
            if not aplicar:
                return ruta

            giros_imposibles = []
            ya_anadido = set()
            for i in range(1, len(ruta) - 1):
                # 1) Ángulo nodo a nodo
                ang_local = _angulo_giro(ruta[i-1], ruta[i], ruta[i+1])
                if ang_local > angulo_max:
                    u_mal, v_mal = ruta[i], ruta[i+1]
                    if G.has_edge(u_mal, v_mal) and (u_mal, v_mal) not in ya_anadido:
                        giros_imposibles.append((u_mal, v_mal))
                        ya_anadido.add((u_mal, v_mal))
                # 2) Ángulo acumulado (solo turismo con restricción de giro)
                if acumulado:
                    ang_acum = _angulo_acumulado(ruta, i, ventana=VENTANA_ACUMULADO)
                    if ang_acum > ANGULO_MAX_COCHE_ACUM:
                        u_mal, v_mal = ruta[i], ruta[i+1]
                        if G.has_edge(u_mal, v_mal) and (u_mal, v_mal) not in ya_anadido:
                            giros_imposibles.append((u_mal, v_mal))
                            ya_anadido.add((u_mal, v_mal))

            if not giros_imposibles:
                return ruta
            log.debug("Iteración %d: %d giro(s) prohibido(s), recalculando", iteracion + 1, len(giros_imposibles))
            for u_mal, v_mal in giros_imposibles:
                if G.has_edge(u_mal, v_mal) and (u_mal, v_mal) not in bloqueadas:
                    bloqueadas[(u_mal, v_mal)] = dict(G[u_mal][v_mal])
                    G.remove_edge(u_mal, v_mal)
        log.warning("Se agotaron %d iteraciones de restricción de giro: se usa la mejor ruta disponible", MAX_ITERACIONES)
        return ruta
    finally:
        for (u_b, v_b), attrs in bloqueadas.items():
            if not G.has_edge(u_b, v_b):
                G.add_edge(u_b, v_b, **attrs)


def _estadisticas(G, ruta, delta_acum, event_factors, coef_temporal, factor_eventos_global):
    """Distancia, tiempos y desglose de una ruta. tiempo_real = tiempo_minutos * (weight / peso_base)."""
    dist_km = tiempo_min = 0
    tiempo_base = tiempo_extra_eventos = tiempo_extra_obstaculos = tiempo_extra_temporal = 0
    tiempo_extra_anchura = 0
    tipos_vias = {}
    for i in range(len(ruta) - 1):
        u, v = ruta[i], ruta[i+1]
        if G.has_edge(u, v):
            d = G[u][v]
            dist_km   += d.get('distancia_km', 0)
            t_base     = d.get('tiempo_minutos', 0)
            peso_base  = d.get('peso_base', None)
            w_actual   = d.get('weight', t_base)
            if peso_base and peso_base > 0:
                factor_total = w_actual / peso_base
                tiempo_min  += t_base * factor_total
                tiempo_base += t_base

                event_factor = event_factors.get((u, v), 1.0)
                _delta = delta_acum.get((u, v), 0)
                _obs   = _ESTADO_OBS[min(3, _delta)] if _delta > 0 else 0.0
                obst_factor     = 1.0 / (1.0 - _obs * 0.99) if _delta > 0 else 1.0
                temporal_factor = coef_temporal if coef_temporal != 1.0 else 1.0

                if event_factor > 1.0:
                    tiempo_extra_eventos += t_base * factor_total * (1.0 - 1.0 / event_factor)
                if obst_factor > 1.0:
                    tiempo_extra_obstaculos += t_base * factor_total * (1.0 - 1.0 / obst_factor)
                if temporal_factor != 1.0:
                    tiempo_extra_temporal += t_base * factor_total * (1.0 - 1.0 / temporal_factor)
                f_camion = d.get('f_camion', 1.0)
                if f_camion > 1.0:
                    tiempo_extra_anchura += t_base * factor_total * (1.0 - 1.0 / f_camion)
            else:
                tiempo_min  += t_base
                tiempo_base += t_base
            hw = d.get('highway', 'unclassified')
            tipos_vias[hw] = tipos_vias.get(hw, 0) + 1

    # Overhead fijo de arranque y parada (5 s + 5 s)
    tiempo_min += (5.0 + 5.0) / 60.0

    # Factor de evento global enviado desde el frontend (v1/v2)
    if factor_eventos_global > 1.0:
        tiempo_sin_evento    = tiempo_min
        tiempo_min           = tiempo_min * factor_eventos_global
        tiempo_extra_eventos = tiempo_min - tiempo_sin_evento

    vel            = round(dist_km / (tiempo_base / 60), 2) if tiempo_base > 0 else 0
    tipo_principal = max(tipos_vias, key=tipos_vias.get) if tipos_vias else 'unclassified'

    usa_obstaculos = any(
        (ruta[i], ruta[i+1]) in delta_acum or (ruta[i+1], ruta[i]) in delta_acum
        for i in range(len(ruta)-1)
    )
    segs_penalizados = sum(
        1 for i in range(len(ruta)-1)
        if (ruta[i], ruta[i+1]) in delta_acum or (ruta[i+1], ruta[i]) in delta_acum
    )

    ruta_geojson = {
        'type': 'Feature',
        'geometry': {
            'type': 'LineString',
            'coordinates': [[lon, lat] for lon, lat in ruta]
        },
        'properties': {
            'distancia_km':                 round(dist_km, 2),
            'tiempo_minutos':               round(tiempo_min, 2),
            'tiempo_minutos_base':          round(tiempo_base, 2),
            'tiempo_extra_eventos':         round(tiempo_extra_eventos, 3),
            'tiempo_extra_obstaculos':      round(tiempo_extra_obstaculos, 3),
            'tiempo_extra_temporal':        round(tiempo_extra_temporal, 3),
            'tiempo_horas':                 round(tiempo_min / 60, 2),
            'velocidad_promedio_km_h':      vel,
            'velocidad_promedio_ponderada': vel,  # alias para compatibilidad con el JS
            'num_nodos':                    len(ruta),
            'tipo_via_principal':           tipo_principal,
            'tipos_via':                    tipos_vias,
            'usa_obstaculos':               usa_obstaculos,
            'usa_eventos':                  factor_eventos_global > 1.0,
        }
    }

    ruta_edges = set()
    for i in range(len(ruta) - 1):
        ruta_edges.add((ruta[i], ruta[i+1]))
        ruta_edges.add((ruta[i+1], ruta[i]))
    segs_coords = [
        {'start': {'lat': u[1], 'lon': u[0]}, 'end': {'lat': v[1], 'lon': v[0]}}
        for u, v in delta_acum
        if (u, v) in ruta_edges or (v, u) in ruta_edges
    ]
    extra = {'tiempo_extra_anchura': tiempo_extra_anchura, 'tiempo_min': tiempo_min, 'dist_km': dist_km}
    return ruta_geojson, usa_obstaculos, segs_penalizados, segs_coords, extra


def _aristas(ruta):
    return list(zip(ruta, ruta[1:]))


def _incidencias(G, ruta, obstaculos, obs_arista, eventos, ev_arista, aristas_libre, props, extra):
    """Obstáculos y eventos que atraviesa la ruta (con su penalización), los que evita
    respecto a la ruta sin incidencias, y la penalización total en segundos."""
    extra_obs, extra_ev = {}, {}
    for u, v in _aristas(ruta):
        if not G.has_edge(u, v):
            continue
        d = G[u][v]
        peso_base = d.get('peso_base') or 0
        if peso_base <= 0:
            continue
        t_real = d.get('tiempo_minutos', 0) * d.get('weight', 0) / peso_base
        ks = obs_arista.get((u, v))
        if ks:
            f = d.get('_f_obs', 1.0)
            if f > 1.0:
                parte = t_real * (1.0 - 1.0 / f) / len(ks)
                for k in ks:
                    extra_obs[k] = extra_obs.get(k, 0.0) + parte
        j = ev_arista.get((u, v))
        if j is not None:
            f = eventos[j]['factor']
            extra_ev[j] = extra_ev.get(j, 0.0) + t_real * (1.0 - 1.0 / f)

    propias = set(_aristas(ruta))
    obs_en_ruta = {k for (u, v), ks in obs_arista.items() if (u, v) in propias for k in ks}
    ev_en_ruta = {j for (u, v), j in ev_arista.items() if (u, v) in propias}
    obs_libre = {k for (u, v), ks in obs_arista.items() if (u, v) in aristas_libre for k in ks}
    ev_libre = {j for (u, v), j in ev_arista.items() if (u, v) in aristas_libre}

    s = lambda minutos: round(minutos * 60, 1)
    pen = {
        'obstaculos_s': s(props['tiempo_extra_obstaculos']),
        'eventos_s':    s(props['tiempo_extra_eventos']),
        'calendario_s': s(props['tiempo_extra_temporal']),
        'anchura_s':    s(extra['tiempo_extra_anchura']),
    }
    pen['total_s'] = round(sum(pen.values()), 1)
    return {
        'obstaculos': [{'id': obstaculos[k]['id'], 'nivel': obstaculos[k]['nivel'], 'extra_s': s(extra_obs.get(k, 0.0))}
                       for k in sorted(obs_en_ruta)],
        'eventos':    [{'id': eventos[j]['id'], 'nombre': eventos[j]['nombre'], 'extra_s': s(extra_ev.get(j, 0.0))}
                       for j in sorted(ev_en_ruta)],
        'evitados':   [{'tipo': 'obstaculo', 'id': obstaculos[k]['id'], 'nivel': obstaculos[k]['nivel']}
                       for k in sorted(obs_libre - obs_en_ruta)] +
                      [{'tipo': 'evento', 'id': eventos[j]['id'], 'nombre': eventos[j]['nombre']}
                       for j in sorted(ev_libre - ev_en_ruta)],
        'penalizacion': pen,
    }


NOMBRE_TIPO_VIA = {
    'motorway': 'autovía', 'motorway_link': 'enlace de autovía', 'trunk': 'carretera',
    'trunk_link': 'enlace', 'primary': 'carretera', 'primary_link': 'enlace',
    'secondary': 'vía sin nombre', 'secondary_link': 'enlace', 'tertiary': 'vía sin nombre',
    'tertiary_link': 'enlace', 'unclassified': 'vía sin nombre', 'road': 'vía sin nombre',
    'residential': 'calle sin nombre', 'living_street': 'calle residencial',
    'service': 'vía de servicio', 'services': 'área de servicio', 'track': 'camino',
    'path': 'senda', 'footway': 'acera', 'pedestrian': 'calle peatonal',
    'steps': 'escaleras', 'cycleway': 'carril bici', 'construction': 'vía en obras',
}
_PUNTOS_CARDINALES = ['norte', 'noreste', 'este', 'sureste', 'sur', 'suroeste', 'oeste', 'noroeste']
TRAMO_MINIMO_M = 20      # tramos más cortos se funden con el anterior (ruido en cruces)


def _rumbo(a, b):
    """Rumbo en grados (0 = norte, 90 = este) de a a b, puntos (lon, lat)."""
    dx = (b[0] - a[0]) * cos(radians(a[1]))
    dy = b[1] - a[1]
    return degrees(atan2(dx, dy)) % 360


def _indicaciones(G, ruta):
    """Pasos agrupados por nombre de vía; los tramos consecutivos sin nombre forman un solo paso."""
    tramos = []
    for u, v in _aristas(ruta):
        d = G[u][v] if G.has_edge(u, v) else {}
        nombre = d.get('nombre') or ''
        m = d.get('distancia_km', 0) * 1000
        hw = d.get('highway', 'unclassified')
        if tramos and tramos[-1]['nombre'] == nombre:
            t = tramos[-1]
            t['m'] += m
            t['pts'].append(v)
            t['tipos'][hw] = t['tipos'].get(hw, 0) + m
        else:
            tramos.append({'nombre': nombre, 'm': m, 'pts': [u, v], 'tipos': {hw: m}})

    # Fundir tramos muy cortos con el anterior y volver a unir los de igual nombre
    limpios = []
    for t in tramos:
        if limpios and (t['m'] < TRAMO_MINIMO_M or t['nombre'] == limpios[-1]['nombre']):
            p = limpios[-1]
            p['m'] += t['m']
            p['pts'] += t['pts'][1:]
            for hw, m in t['tipos'].items():
                p['tipos'][hw] = p['tipos'].get(hw, 0) + m
        else:
            limpios.append(t)

    def via(t):
        if t['nombre']:
            return t['nombre']
        return NOMBRE_TIPO_VIA.get(max(t['tipos'], key=t['tipos'].get), 'vía')

    pasos = []
    for i, t in enumerate(limpios):
        pts = t['pts']
        if i == 0:
            rumbo = _rumbo(pts[0], pts[min(len(pts) - 1, 2)])
            texto = f"Sal hacia el {_PUNTOS_CARDINALES[int((rumbo + 22.5) // 45) % 8]} por {via(t)}"
        else:
            prev = limpios[i - 1]['pts']
            r_in, r_out = _rumbo(prev[-2], prev[-1]), _rumbo(pts[0], pts[min(len(pts) - 1, 2)])
            giro = (r_out - r_in + 540) % 360 - 180            # > 0: derecha
            if abs(giro) < 30:
                texto = f"Continúa por {via(t)}"
            elif abs(giro) <= 150:
                texto = f"Gira a la {'derecha' if giro > 0 else 'izquierda'} por {via(t)}"
            else:
                texto = f"Da la vuelta por {via(t)}"
        pasos.append({'texto': texto, 'distancia_m': int(round(t['m']))})
    pasos.append({'texto': 'Llegas a tu destino', 'distancia_m': 0})

    con_nombre = [t for t in limpios if t['nombre']]
    principal = max(con_nombre, key=lambda t: t['m'])['nombre'] if con_nombre else (via(limpios[0]) if limpios else '')
    return pasos, principal


def _longitud_compartida(ruta, otra_aristas):
    """Fracción de la longitud de `ruta` que comparte tramos (en cualquier sentido) con otra."""
    total = comun = 0.0
    for u, v in _aristas(ruta):
        m = distanciaLatLon((u[1], u[0]), (v[1], v[0]))
        total += m
        if frozenset((u, v)) in otra_aristas:
            comun += m
    return comun / total if total else 1.0


@rutas_bp.route('/api/calcular-ruta', methods=['POST'])
def calcular_ruta():
    if state.grafo_vias is None:
        return jsonify({'error': 'No hay red de vías cargada. Carga primero la capa de vías.'}), 404

    data = request.get_json(force=True, silent=True)
    if data is None:
        return jsonify({'error': 'No se pudo leer el cuerpo JSON de la petición'}), 400

    origen         = data.get('origen')
    destino        = data.get('destino')
    obstaculos     = data.get('obstaculos', [])
    pesos_input    = data.get('pesos', [])
    coef_temporal  = float(data.get('coef_temporal', 1.0))
    factor_eventos_global = float(data.get('factor_eventos_global', 1.0))
    factor_eventos_global = max(1.0, min(100.0, factor_eventos_global))
    coef_temporal = max(0.5, min(3.0, coef_temporal))
    emergencia    = bool(data.get('emergencia', False))

    # Vehículo. Formato nuevo (v3): vehiculo = coche | camion | pie, y emergencia aparte.
    # Formato antiguo (v1/v2): tipo_vehiculo = coche | camion. vehiculo='emergencia' = turismo con emergencia.
    formato_nuevo = 'vehiculo' in data
    if formato_nuevo:
        vehiculo = data.get('vehiculo')
        if vehiculo == 'emergencia':
            vehiculo, emergencia = 'coche', True
        if vehiculo not in ('coche', 'camion', 'pie'):
            return jsonify({'error': 'vehiculo debe ser "coche", "camion" o "pie"'}), 400
        tipo_vehiculo = vehiculo
    else:
        tipo_vehiculo = data.get('tipo_vehiculo', 'coche')   # 'coche' | 'camion'
    a_pie = tipo_vehiculo == 'pie'
    if a_pie:
        emergencia = False                                   # a pie no hay modo emergencia

    # Opciones de emergencia (solo relevantes si emergencia=True)
    emerg_velocidad = bool(data.get('emerg_velocidad', True))
    emerg_giros     = bool(data.get('emerg_giros',     True))
    emerg_sentido   = bool(data.get('emerg_sentido',   True))

    # Extras de v3 (no cambian la respuesta del formato antiguo si no se piden)
    eventos_input = data.get('eventos', [])
    detalles      = bool(data.get('detalles', False))
    try:
        n_alternativas = max(0, min(2, int(data.get('alternativas', 0))))
    except (TypeError, ValueError):
        n_alternativas = 0
    salida = _parsear_fecha(data.get('salida')) or _ahora_madrid()

    # ── Validación de límites del payload ────────────────────────────────
    if not isinstance(obstaculos, list):
        return jsonify({'error': 'El campo "obstaculos" debe ser una lista'}), 400
    if len(obstaculos) > MAX_OBSTACULOS:
        return jsonify({'error': f'Demasiados obstáculos en la petición (máx. {MAX_OBSTACULOS})'}), 400
    if not isinstance(pesos_input, list):
        return jsonify({'error': 'El campo "pesos" debe ser una lista'}), 400
    if len(pesos_input) > MAX_PESOS:
        return jsonify({'error': f'Demasiados pesos personalizados en la petición (máx. {MAX_PESOS})'}), 400
    if not isinstance(eventos_input, list):
        return jsonify({'error': 'El campo "eventos" debe ser una lista'}), 400
    if len(eventos_input) > MAX_EVENTOS:
        return jsonify({'error': f'Demasiados eventos en la petición (máx. {MAX_EVENTOS})'}), 400
    if not formato_nuevo and tipo_vehiculo not in ('coche', 'camion'):
        return jsonify({'error': 'tipo_vehiculo debe ser "coche" o "camion"'}), 400

    if not origen or not destino:
        return jsonify({'error': 'Faltan coordenadas de origen o destino'}), 400
    if 'lat' not in origen or 'lon' not in origen:
        return jsonify({'error': 'El origen debe tener lat y lon'}), 400
    if 'lat' not in destino or 'lon' not in destino:
        return jsonify({'error': 'El destino debe tener lat y lon'}), 400
    if _validar_coord(origen) is None:
        return jsonify({'error': 'El origen tiene coordenadas inválidas (deben ser numéricas y estar en rango geográfico)'}), 400
    if _validar_coord(destino) is None:
        return jsonify({'error': 'El destino tiene coordenadas inválidas (deben ser numéricas y estar en rango geográfico)'}), 400

    try:
        pto_ori = (origen['lon'],  origen['lat'])
        pto_dst = (destino['lon'], destino['lat'])

        log.info("Ruta: %s → %s | obstáculos: %d", pto_ori, pto_dst, len(obstaculos))

        if a_pie:
            grafo_pie = _grafo_peatonal()
            if grafo_pie is None or not grafo_pie.number_of_nodes():
                return jsonify({'error': 'No hay red de vías para ir a pie'}), 404
            G = grafo_pie.copy()
        else:
            with state._vias_lock:
                G = state.grafo_vias.copy()
        event_factors = {}

        # Dato real de tráfico (si hay proveedor): tiene prioridad sobre la simulación.
        # A pie no le afectan el tráfico, Momento ni el calendario (modelan tráfico rodado).
        tramos_reales = set() if a_pie else aplicar_trafico_real(G, pto_ori, pto_dst)

        # --- Factores de Momento enviados por el frontend ---
        # El cliente envía solo el FACTOR de congestión por segmento; el peso base lo pone
        # siempre el servidor, así los tramos con y sin congestión son comparables.
        if pesos_input and not a_pie:
            pesos_aplicados = 0
            for p in pesos_input:
                try:
                    inicio = tuple(float(x) for x in (p.get('s') or []))
                    fin    = tuple(float(x) for x in (p.get('e') or []))
                    if len(inicio) != 2 or len(fin) != 2:
                        continue
                    fm = float(p.get('factor_momento', 1.0))
                except (TypeError, ValueError, AttributeError):
                    continue
                if not (1.0 < fm < 1e6):      # descarta 1.0, NaN e infinito
                    continue
                fm = min(fm, 10.0)

                if G.has_edge(inicio, fin) and (inicio, fin) not in tramos_reales:
                    G[inicio][fin]['weight'] *= fm
                    pesos_aplicados += 1
                if G.has_edge(fin, inicio) and (fin, inicio) not in tramos_reales:
                    G[fin][inicio]['weight'] *= fm
                    pesos_aplicados += 1

            log.debug("Aplicados %d factores de Momento de %d segmentos", pesos_aplicados, len(pesos_input))

        # --- Obstáculos (deltas de nivel acumulados) ---
        obstaculos_validos = []
        for k_obs, obs in enumerate(obstaculos):
            if not isinstance(obs, dict):
                continue
            try:
                obs_lat = float(obs['lat'])
                obs_lon = float(obs['lon'])
            except (TypeError, ValueError, KeyError):
                continue
            if not (-90 <= obs_lat <= 90 and -180 <= obs_lon <= 180):
                continue
            try:
                radio = float(obs.get('radio', 7))
            except (TypeError, ValueError):
                radio = 7.0
            radio = max(1.0, min(500.0, radio))
            try:
                nivel = max(1, min(3, int(obs.get('nivel', 1))))
            except (TypeError, ValueError):
                nivel = 1
            obstaculos_validos.append({'lat': obs_lat, 'lon': obs_lon, 'radio': radio, 'nivel': nivel,
                                       'id': str(obs.get('id', k_obs))[:64]})

        # Prefiltro: caja envolvente de cada obstáculo (en grados), ampliada un 1 %
        obs_prep = []
        for obs in obstaculos_validos:
            lat0, lon0, radio = obs['lat'], obs['lon'], obs['radio']
            dlat = radio / 111000.0 * 1.01
            dlon = dlat / max(cos(radians(lat0)), 0.01)
            obs_prep.append((lat0, lon0, radio, obs['nivel'],
                             lat0 - dlat, lat0 + dlat, lon0 - dlon, lon0 + dlon))

        delta_acum = {}
        obs_arista = {}          # arista -> índices de los obstáculos que la tocan (para los detalles)
        for u, v in G.edges():
            e_lat_min, e_lat_max = (u[1], v[1]) if u[1] < v[1] else (v[1], u[1])
            e_lon_min, e_lon_max = (u[0], v[0]) if u[0] < v[0] else (v[0], u[0])
            for k_obs, (lat0, lon0, radio, delta, la0, la1, lo0, lo1) in enumerate(obs_prep):
                if e_lat_max < la0 or e_lat_min > la1 or e_lon_max < lo0 or e_lon_min > lo1:
                    continue
                for j in range(21):
                    t  = j / 20
                    pt = (u[1] + t*(v[1]-u[1]), u[0] + t*(v[0]-u[0]))
                    if distanciaLatLon((lat0, lon0), pt) <= radio:
                        delta_acum[(u, v)] = delta_acum.get((u, v), 0) + delta
                        obs_arista.setdefault((u, v), []).append(k_obs)
                        break

        for (u, v), delta_total in delta_acum.items():
            if G.has_edge(u, v):
                estado_final = min(3, delta_total)
                obstruccion  = _ESTADO_OBS[estado_final]
                factor       = factor_obstruccion(obstruccion)
                G[u][v]['weight'] *= factor
                G[u][v]['_f_obs'] = factor

        # --- Eventos de v3: polígonos activos a la hora de salida, por tramo ---
        eventos_validos = _eventos_validos(eventos_input, salida) if eventos_input else []
        ev_arista = {}
        if eventos_validos:
            for u, v in G.edges():
                mid_lon, mid_lat = (u[0] + v[0]) / 2, (u[1] + v[1]) / 2
                f_max, j_max = 1.0, None
                for j, ev in enumerate(eventos_validos):
                    x0, y0, x1, y1 = ev['bounds']
                    if not (x0 <= mid_lon <= x1 and y0 <= mid_lat <= y1):
                        continue
                    if ev['factor'] > f_max and ev['poly'].contains(Point(mid_lon, mid_lat)):
                        f_max, j_max = ev['factor'], j
                if j_max is not None:
                    G[u][v]['weight'] *= f_max
                    event_factors[(u, v)] = f_max
                    ev_arista[(u, v)] = j_max

        # --- Momento: penalización temporal por POI/hora (solo si activo) ---
        momento_activo = bool(data.get('momento_activo', False)) and not a_pie
        momento_dia    = int(data.get('momento_dia',  1))
        momento_hora   = float(data.get('momento_hora', 12))

        if momento_activo and state.PuntosDinteres_dic:
            pois_activos = []  # (lon, lat, factor, radio_m)
            for _, config in PERIODOS_CRITICOS.items():
                if momento_dia not in config['dias']:
                    continue
                factor_horario = next(
                    (h['factor'] for h in config['horarios']
                     if h['inicio'] <= momento_hora <= h['fin']),
                    None
                )
                if factor_horario is None:
                    continue
                tipos_buscar = [normalizar_texto(t) for t in config['tipos']]
                for _, gdf in state.PuntosDinteres_dic.items():
                    for _, row in gdf.iterrows():
                        tipo_poi = []
                        for col in COLS_TIPO:
                            if col in row.index and row[col] and str(row[col]).strip().lower() not in ('nan', 'none', ''):
                                tipo_poi.append(normalizar_texto(row[col]))
                        tipo_poi = ' '.join(tipo_poi).strip()
                        if any(t in tipo_poi for t in tipos_buscar):
                            geom = row.geometry
                            pois_activos.append((geom.x, geom.y, factor_horario, config['radio']))

            if pois_activos:
                aristas_penalizadas = 0
                for u, v in G.edges():
                    mid_lon = (u[0] + v[0]) / 2
                    mid_lat = (u[1] + v[1]) / 2
                    factor_max = 1.0
                    for (poi_lon, poi_lat, f_poi, radio) in pois_activos:
                        d = distanciaLatLon((mid_lat, mid_lon), (poi_lat, poi_lon))
                        if d <= radio:
                            factor_max = max(factor_max, f_poi)
                    if factor_max > 1.0:
                        G[u][v]['weight'] *= factor_max
                        aristas_penalizadas += 1
                log.debug("Momento: %d POIs activos, %d aristas penalizadas", len(pois_activos), aristas_penalizadas)
            else:
                log.debug("Momento activo pero sin POIs activos en este día/hora")

        # Coef. calendario: escalar global
        if a_pie:
            coef_temporal = 1.0
        if coef_temporal != 1.0:
            for u, v in G.edges():
                G[u][v]['weight'] *= coef_temporal

        # --- Modo Emergencia: +20 km/h si "Velocidad máx." está desactivado ---
        if emergencia and not emerg_velocidad:
            log.info("Modo emergencia: velocidad +20 km/h en todas las aristas")
            for u, v, d in G.edges(data=True):
                spd = d.get('maxspeed', 50)
                if spd and spd > 0:
                    factor_emg = spd / (spd + 20.0)
                    G[u][v]['weight']         *= factor_emg
        elif emergencia and emerg_velocidad:
            log.info("Modo emergencia: respetando velocidad máxima de la vía")

        # --- Restricciones de vehículo pesado ---
        if tipo_vehiculo == 'camion':
            log.info("Modo vehículo pesado: restricciones de anchura y ángulo de giro")
            G = aplicar_restricciones_camion(G)

        # --- Emergencia: sentido contrario (contramano en urbano) ---
        if emergencia and not emerg_sentido:
            aristas_contramano = []
            for u, v, d in list(G.edges(data=True)):
                if G.has_edge(v, u):
                    continue
                if d.get('highway', '') in TIPOS_CONTRAMANO_EXCLUIDOS:
                    continue
                attrs_inv = dict(d)
                attrs_inv['weight']         = d.get('weight', 1.0)         * 3.0
                attrs_inv['contramano']     = True
                aristas_contramano.append((v, u, attrs_inv))
            for v, u, attrs_inv in aristas_contramano:
                G.add_edge(v, u, **attrs_inv)
            log.info("Emergencia contramano: %d aristas inversas añadidas", len(aristas_contramano))

        # --- Nodos más cercanos ---
        nodo_ori = nodo_cercano(G, pto_ori)
        nodo_dst = nodo_cercano(G, pto_dst)

        # --- Dijkstra con recálculo iterativo para restricciones de giro ---
        if tipo_vehiculo == 'camion':
            angulo_max_activo = ANGULO_MAX_CAMION
            aplicar_restriccion_giro = True
        elif tipo_vehiculo == 'coche' and not emergencia:
            angulo_max_activo = ANGULO_MAX_COCHE
            aplicar_restriccion_giro = True
        elif tipo_vehiculo == 'coche' and emergencia and emerg_giros:
            angulo_max_activo = ANGULO_MAX_COCHE
            aplicar_restriccion_giro = True
        else:
            angulo_max_activo = 180
            aplicar_restriccion_giro = False
        giro = (aplicar_restriccion_giro, angulo_max_activo,
                tipo_vehiculo == 'coche' and (not emergencia or emerg_giros))

        ruta = _ruta_con_giros(G, nodo_ori, nodo_dst, giro)
        if ruta is None:
            msg = 'No existe camino entre origen y destino en el sentido de la marcha'
            if a_pie:
                msg = 'No existe camino a pie entre origen y destino'
            elif tipo_vehiculo == 'camion':
                msg += ' (no se encontró ruta sin giros imposibles para vehículo pesado)'
            elif tipo_vehiculo == 'coche' and (not emergencia or emerg_giros):
                msg += ' (no se encontró ruta sin cambios de sentido bruscos para turismo)'
            if obstaculos:
                msg += '. Los obstáculos activos pueden estar bloqueando rutas alternativas'
            return jsonify({'error': msg}), 400

        stats = lambda r: _estadisticas(G, r, delta_acum, event_factors, coef_temporal, factor_eventos_global)
        ruta_geojson, usa_obstaculos, segs_penalizados, segs_coords, extra = stats(ruta)
        dist_km, tiempo_min = extra['dist_km'], extra['tiempo_min']

        mensaje = f"{round(dist_km, 2)} km · {_fmt_tiempo_legible(tiempo_min)}"
        if obstaculos:
            if usa_obstaculos:
                mensaje += f" ⚠️ atraviesa {segs_penalizados} tramo(s) bloqueado(s)"
            else:
                mensaje += f" (evitando {len(obstaculos)} obstáculo(s))"

        log.info("Ruta calculada: %s", mensaje)

        respuesta = {
            'ruta':                         ruta_geojson,
            'origen_snap':                  {'lon': nodo_ori[0], 'lat': nodo_ori[1]},
            'destino_snap':                 {'lon': nodo_dst[0], 'lat': nodo_dst[1]},
            'segmentos_bloqueados':         segs_coords,
            'usa_obstaculos':               usa_obstaculos,
            'segmentos_penalizados_usados': segs_penalizados,
            'mensaje':                      mensaje,
            'tipo_vehiculo':                tipo_vehiculo,
            'restriccion_giro_activa':      aplicar_restriccion_giro,
            'angulo_max_giro':              angulo_max_activo,
        }
        if formato_nuevo:
            respuesta['vehiculo'] = tipo_vehiculo
            respuesta['emergencia'] = emergencia

        if detalles or n_alternativas:
            respuesta['rutas'] = _rutas_v3(G, ruta, nodo_ori, nodo_dst, giro, n_alternativas, stats,
                                           obstaculos_validos, obs_arista, eventos_validos, ev_arista,
                                           (ruta_geojson, segs_coords, extra))
        return jsonify(respuesta)

    except Exception:
        log.exception('calcular ruta')
        return jsonify({'error': 'Error interno'}), 500


ALT_PENALIZACION    = 1.8    # multiplica el peso de los tramos ya usados
ALT_MAX_COMPARTIDO  = 0.70   # se descarta si comparte más longitud con otra ruta
ALT_MAX_TIEMPO      = 1.4    # ... o si tarda más que la más rápida x 1,4
ALT_MAX_DISTANCIA   = 1.5    # ... o si es más larga que ella x 1,5
ALT_MAX_INTENTOS    = 4


def _rutas_v3(G, ruta, nodo_ori, nodo_dst, giro, n_alternativas, stats,
              obstaculos, obs_arista, eventos, ev_arista, principal):
    """Ruta principal y hasta n alternativas, cada una con incidencias e indicaciones."""
    candidatas = [(ruta,) + principal]
    if n_alternativas:
        pen = {}
        ultima = ruta
        for _ in range(ALT_MAX_INTENTOS):
            if len(candidatas) > n_alternativas:
                break
            for u, v in _aristas(ultima):
                pen[(u, v)] = pen.get((u, v), 1.0) * ALT_PENALIZACION
                pen[(v, u)] = pen.get((v, u), 1.0) * ALT_PENALIZACION
            peso = lambda u, v, d: d['weight'] * pen.get((u, v), 1.0)
            otra = _ruta_con_giros(G, nodo_ori, nodo_dst, giro, peso)
            if otra is None:
                break
            ultima = otra
            geo, _, _, segs, extra = stats(otra)
            base = candidatas[0]
            if extra['tiempo_min'] > base[3]['tiempo_min'] * ALT_MAX_TIEMPO or \
               extra['dist_km'] > base[3]['dist_km'] * ALT_MAX_DISTANCIA:
                break                                   # las siguientes solo serán peores
            usadas = [{frozenset(a) for a in _aristas(c[0])} for c in candidatas]
            if any(_longitud_compartida(otra, us) > ALT_MAX_COMPARTIDO for us in usadas):
                continue                                # casi igual que otra: se descarta
            candidatas.append((otra, geo, segs, extra))

    # Ruta sin obstáculos ni eventos, para saber cuáles se evitan
    aristas_libre = set()
    if obs_arista or ev_arista:
        f_ev = {a: eventos[j]['factor'] for a, j in ev_arista.items()}
        peso_libre = lambda u, v, d: d['weight'] / (d.get('_f_obs', 1.0) * f_ev.get((u, v), 1.0))
        libre = _ruta_con_giros(G, nodo_ori, nodo_dst, giro, peso_libre)
        aristas_libre = set(_aristas(libre)) if libre else set()

    rapida = min(range(len(candidatas)), key=lambda i: candidatas[i][3]['tiempo_min'])
    salida = []
    for i, (r, geo, segs, extra) in enumerate(candidatas):
        pasos, via = _indicaciones(G, r)
        salida.append({
            'ruta': geo,
            'segmentos_bloqueados': segs,
            'via_principal': via,
            'mas_rapida': i == rapida,
            'incidencias': _incidencias(G, r, obstaculos, obs_arista, eventos, ev_arista,
                                        aristas_libre, geo['properties'], extra),
            'indicaciones': pasos,
        })
    return salida
