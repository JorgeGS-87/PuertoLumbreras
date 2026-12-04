"""
rutas_bp.py
Blueprint de cálculo de rutas (Dijkstra sobre el grafo de vías con
obstáculos, eventos, factores temporales, vehículo pesado y modo emergencia)
y estado del servidor.
Extraído de app.py como parte de la reorganización en blueprints (paso 6/9).
"""
import networkx as nx
from flask import Blueprint, jsonify, request
from trafico import aplicar_trafico_real

from math import cos, radians
import state
from utils_geo import distanciaLatLon, normalizar_texto
from routing_core import (aplicar_restricciones_camion, _angulo_giro,
                          _angulo_acumulado, nodo_cercano)

import logging
log = logging.getLogger(__name__)

rutas_bp = Blueprint('rutas_bp', __name__)

# ── Constantes de payload ───────────────────────────────────────────────────
MAX_OBSTACULOS = 500
MAX_PESOS      = 20000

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
    tipo_vehiculo = data.get('tipo_vehiculo', 'coche')   # 'coche' | 'camion'
    emergencia    = bool(data.get('emergencia', False))

    # Opciones de emergencia (solo relevantes si emergencia=True)
    emerg_velocidad = bool(data.get('emerg_velocidad', True))
    emerg_giros     = bool(data.get('emerg_giros',     True))
    emerg_sentido   = bool(data.get('emerg_sentido',   True))

    # ── Validación de límites del payload ────────────────────────────────
    if not isinstance(obstaculos, list):
        return jsonify({'error': 'El campo "obstaculos" debe ser una lista'}), 400
    if len(obstaculos) > MAX_OBSTACULOS:
        return jsonify({'error': f'Demasiados obstáculos en la petición (máx. {MAX_OBSTACULOS})'}), 400
    if not isinstance(pesos_input, list):
        return jsonify({'error': 'El campo "pesos" debe ser una lista'}), 400
    if len(pesos_input) > MAX_PESOS:
        return jsonify({'error': f'Demasiados pesos personalizados en la petición (máx. {MAX_PESOS})'}), 400
    if tipo_vehiculo not in ('coche', 'camion'):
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

        with state._vias_lock:
            G = state.grafo_vias.copy()
        event_factors = {}

        # Dato real de tráfico (si hay proveedor): tiene prioridad sobre la simulación
        tramos_reales = aplicar_trafico_real(G, pto_ori, pto_dst)

        # --- Factores de Momento enviados por el frontend ---
        # El cliente envía solo el FACTOR de congestión por segmento; el peso base lo pone
        # siempre el servidor, así los tramos con y sin congestión son comparables.
        if pesos_input:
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
        for obs in obstaculos:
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
            obstaculos_validos.append({'lat': obs_lat, 'lon': obs_lon, 'radio': radio, 'nivel': nivel})

        # Prefiltro: caja envolvente de cada obstáculo (en grados), ampliada un 1 %
        obs_prep = []
        for obs in obstaculos_validos:
            lat0, lon0, radio = obs['lat'], obs['lon'], obs['radio']
            dlat = radio / 111000.0 * 1.01
            dlon = dlat / max(cos(radians(lat0)), 0.01)
            obs_prep.append((lat0, lon0, radio, obs['nivel'],
                             lat0 - dlat, lat0 + dlat, lon0 - dlon, lon0 + dlon))

        delta_acum = {}
        for u, v in G.edges():
            e_lat_min, e_lat_max = (u[1], v[1]) if u[1] < v[1] else (v[1], u[1])
            e_lon_min, e_lon_max = (u[0], v[0]) if u[0] < v[0] else (v[0], u[0])
            for lat0, lon0, radio, delta, la0, la1, lo0, lo1 in obs_prep:
                if e_lat_max < la0 or e_lat_min > la1 or e_lon_max < lo0 or e_lon_min > lo1:
                    continue
                for j in range(21):
                    t  = j / 20
                    pt = (u[1] + t*(v[1]-u[1]), u[0] + t*(v[0]-u[0]))
                    if distanciaLatLon((lat0, lon0), pt) <= radio:
                        delta_acum[(u, v)] = delta_acum.get((u, v), 0) + delta
                        break
                        break

        for (u, v), delta_total in delta_acum.items():
            if G.has_edge(u, v):
                estado_final = min(3, delta_total)
                obstruccion  = _ESTADO_OBS[estado_final]
                factor       = 1.0 / (1.0 - obstruccion * 0.99)
                G[u][v]['weight'] *= factor

        # --- Momento: penalización temporal por POI/hora (solo si activo) ---
        momento_activo = bool(data.get('momento_activo', False))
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

        aristas_bloqueadas_camion = set()

        for iteracion in range(MAX_ITERACIONES):
            try:
                ruta = nx.shortest_path(G, nodo_ori, nodo_dst, weight='weight')
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                for u_b, v_b, attrs_b in aristas_bloqueadas_camion:
                    G.add_edge(u_b, v_b, **dict(attrs_b))
                msg = 'No existe camino entre origen y destino en el sentido de la marcha'
                if tipo_vehiculo == 'camion':
                    msg += ' (no se encontró ruta sin giros imposibles para vehículo pesado)'
                elif tipo_vehiculo == 'coche' and (not emergencia or emerg_giros):
                    msg += ' (no se encontró ruta sin cambios de sentido bruscos para turismo)'
                if obstaculos:
                    msg += '. Los obstáculos activos pueden estar bloqueando rutas alternativas'
                return jsonify({'error': msg}), 400

            if not aplicar_restriccion_giro:
                break

            giros_imposibles = []
            ya_anadido = set()

            for i in range(1, len(ruta) - 1):
                # 1) Ángulo nodo a nodo
                ang_local = _angulo_giro(ruta[i-1], ruta[i], ruta[i+1])
                if ang_local > angulo_max_activo:
                    u_mal, v_mal = ruta[i], ruta[i+1]
                    if G.has_edge(u_mal, v_mal) and (u_mal, v_mal) not in ya_anadido:
                        giros_imposibles.append((u_mal, v_mal))
                        ya_anadido.add((u_mal, v_mal))

                # 2) Ángulo acumulado (solo turismo con restricción de giro)
                if tipo_vehiculo == 'coche' and (not emergencia or emerg_giros):
                    ang_acum = _angulo_acumulado(ruta, i, ventana=VENTANA_ACUMULADO)
                    if ang_acum > ANGULO_MAX_COCHE_ACUM:
                        u_mal, v_mal = ruta[i], ruta[i+1]
                        if G.has_edge(u_mal, v_mal) and (u_mal, v_mal) not in ya_anadido:
                            giros_imposibles.append((u_mal, v_mal))
                            ya_anadido.add((u_mal, v_mal))

            if not giros_imposibles:
                break

            etiqueta = 'camión' if tipo_vehiculo == 'camion' else 'turismo'
            log.debug("Iteración %d (%s): %d giro(s) prohibido(s), recalculando", iteracion + 1, etiqueta, len(giros_imposibles))
            for u_mal, v_mal in giros_imposibles:
                if G.has_edge(u_mal, v_mal) and (u_mal, v_mal) not in {(a, b) for a, b, _ in aristas_bloqueadas_camion}:
                    attrs_guardados = dict(G[u_mal][v_mal])
                    aristas_bloqueadas_camion.add((u_mal, v_mal, frozenset(attrs_guardados.items())))
                    G.remove_edge(u_mal, v_mal)
        else:
            log.warning("Se agotaron %d iteraciones de restricción de giro: se usa la mejor ruta disponible", MAX_ITERACIONES)

        # Restaurar aristas bloqueadas temporalmente
        for u_b, v_b, attrs_frozen in aristas_bloqueadas_camion:
            if not G.has_edge(u_b, v_b):
                G.add_edge(u_b, v_b, **dict(attrs_frozen))

        # --- Estadísticas ---
        # tiempo_real = tiempo_minutos * (weight / peso_base) por segmento
        dist_km = tiempo_min = 0
        tiempo_base = tiempo_extra_eventos = tiempo_extra_obstaculos = tiempo_extra_temporal = 0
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
                else:
                    tiempo_min  += t_base
                    tiempo_base += t_base
                hw = d.get('highway', 'unclassified')
                tipos_vias[hw] = tipos_vias.get(hw, 0) + 1

        # Overhead fijo de arranque y parada (5 s + 5 s)
        tiempo_min += (5.0 + 5.0) / 60.0

        # Factor de evento global enviado desde el frontend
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

        mensaje = f"{round(dist_km, 2)} km · {_fmt_tiempo_legible(tiempo_min)}"
        if obstaculos:
            if usa_obstaculos:
                mensaje += f" ⚠️ atraviesa {segs_penalizados} tramo(s) bloqueado(s)"
            else:
                mensaje += f" (evitando {len(obstaculos)} obstáculo(s))"

        log.info("Ruta calculada: %s", mensaje)

        return jsonify({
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
        })

    except Exception:
        log.exception('calcular ruta')
        return jsonify({'error': 'Error interno'}), 500