/**
 * dijkstra-offline.js
 * Motor de routing en el navegador para modo sin conexión.
 *
 * Reimplementa crear_grafo() (routing_core.py) y calcular_ruta() (rutas_bp.py)
 * en JavaScript puro, usando el GeoJSON de vías cacheado en IndexedDB por
 * offline-store.js. Objetivo: que, con los mismos datos, la ruta offline
 * coincida con la del servidor.
 *
 * Paridad con el servidor:
 *   [x] Haversine para distancias
 *   [x] Factores por tipo de vía y por carriles (mismos valores que FACTORES_VIA)
 *   [x] Tipos prohibidos (peatonal/ciclista): se excluyen del grafo
 *   [x] Autopistas siempre en sentido único si no se indica lo contrario
 *   [x] Tiempo extra por curva con el mismo modelo cinemático (_tiempo_curva_minutos)
 *   [x] Obstáculos por niveles 1-3: los deltas se acumulan por tramo (máx. 3)
 *       y el estado resultante se convierte en factor 1 / (1 - obstruccion * 0.99)
 *   [x] Coeficiente temporal (calendario)
 *   [x] Vehículo pesado: penalización por anchura de calzada
 *   [x] Restricción de giros (140° turismo / 120° camión) con bloqueo iterativo
 *       de aristas y comprobación acumulada en ventana de 2 nodos (turismo)
 *   [x] Emergencia: +20 km/h, giros libres, contramano en vías urbanas (x3)
 *   [x] Tiempo final = tiempo base x (peso final / peso base) + 10 s de arranque/parada
 *   [x] Factor de eventos global (lo calcula el cliente y se aplica al tiempo total)
 *   [ ] Modo Momento (POIs por hora): omitido — requiere los POIs en caché
 *
 * Rendimiento: el grafo NO se clona en cada cálculo. Cada arista lleva campos de
 * trabajo (w = peso actual, b = bloqueada) que se reinician al empezar.
 */

const DijkstraOffline = (() => {

    // ── Constantes (copia de routing_core.py / rutas_bp.py) ─────────────────
    const FACTORES_VIA = {
        motorway: 0.7,       motorway_link: 0.75,
        trunk: 0.8,          trunk_link: 0.85,
        primary: 0.9,        primary_link: 0.95,
        secondary: 1.0,      secondary_link: 1.05,
        tertiary: 1.1,       tertiary_link: 1.15,
        unclassified: 1.2,   residential: 1.25,
        living_street: 1.3,  service: 1.35,
        road: 1.2,           track: 1.5,
        path: 1.6,           footway: 2.0,
        pedestrian: 2.0,     steps: 3.0,
    };

    // Ancho estimado por carril (m), para las restricciones de vehículo pesado
    const ANCHO_CARRIL_POR_TIPO = {
        motorway: 3.75, motorway_link: 3.50,
        trunk: 3.50,    trunk_link: 3.25,
        primary: 3.50,  primary_link: 3.25,
        secondary: 3.25, secondary_link: 3.00,
        tertiary: 3.00, tertiary_link: 2.90,
        unclassified: 2.90, residential: 3.00,
        living_street: 2.75, service: 3.00,
        road: 2.90, track: 2.50,
        path: 1.50, footway: 1.50,
        pedestrian: 2.00, steps: 1.00,
    };

    const TIPOS_PROHIBIDOS = new Set(['footway', 'pedestrian', 'steps', 'path', 'cycleway']);
    const TIPOS_CONTRAMANO_EXCLUIDOS = new Set(['motorway', 'motorway_link', 'trunk', 'trunk_link']);

    const ANGULO_MAX_COCHE   = 140;
    const ANGULO_MAX_CAMION  = 120;
    const VENTANA_ACUMULADO  = 2;
    const MAX_ITER           = 15;
    const ANCHO_COMODO_CAMION = 3.5;
    const ANCHO_MINIMO_CAMION = 2.8;
    const FACTOR_ROTONDA_CURVA = 0.5;
    const ESTADO_OBS         = [0.00, 0.33, 0.67, 0.99];   // estado de vía 0-3 -> obstruccion
    const OVERHEAD_MIN       = 10 / 60;                    // 5 s arranque + 5 s parada
    const MAX_OBSTACULOS     = 500;

    // ── Estado interno ───────────────────────────────────────────────────────
    let _grafo         = null;   // Map<nKey, Map<nKey, arista>>
    let _nodos         = null;   // Map<nKey, [lon, lat]>
    let _listo         = false;
    let _inicio        = null;   // promesa de la inicialización (se ejecuta una sola vez)
    let _huellaActual  = null;

    // ── Utilidades geométricas ───────────────────────────────────────────────

    /** Distancia en metros (Haversine). Igual que distanciaLatLon() del servidor. */
    function haversine(lat1, lon1, lat2, lon2) {
        const R  = 6371000;
        const p1 = lat1 * Math.PI / 180, p2 = lat2 * Math.PI / 180;
        const dp = (lat2 - lat1) * Math.PI / 180;
        const dl = (lon2 - lon1) * Math.PI / 180;
        const a  = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
        return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
    }

    /** Cambio de dirección en B del tramo A->B->C, en grados [0, 180] (_angulo_giro). */
    function anguloGiro(A, B, C) {
        const vxIn = B[0] - A[0], vyIn = B[1] - A[1];
        const vxOut = C[0] - B[0], vyOut = C[1] - B[1];
        const mIn = Math.hypot(vxIn, vyIn), mOut = Math.hypot(vxOut, vyOut);
        if (mIn < 1e-12 || mOut < 1e-12) return 0;
        return Math.atan2(Math.abs(vxIn * vyOut - vyIn * vxOut),
                          vxIn * vxOut + vyIn * vyOut) * 180 / Math.PI;
    }

    /** Desvío total entre la dirección de entrada en i y la de i+ventana (_angulo_acumulado). */
    function anguloAcumulado(coords, i, ventana) {
        if (i < 1 || i + ventana >= coords.length) return 0;
        const dxIn = coords[i][0] - coords[i - 1][0], dyIn = coords[i][1] - coords[i - 1][1];
        const dxOut = coords[i + ventana][0] - coords[i][0], dyOut = coords[i + ventana][1] - coords[i][1];
        const mIn = Math.hypot(dxIn, dyIn), mOut = Math.hypot(dxOut, dyOut);
        if (mIn < 1e-12 || mOut < 1e-12) return 0;
        const dot = Math.max(-1, Math.min(1, (dxIn * dxOut + dyIn * dyOut) / (mIn * mOut)));
        return Math.acos(dot) * 180 / Math.PI;
    }

    /** Tiempo extra (min) por frenado y aceleración en una curva (_tiempo_curva_minutos). */
    function tiempoCurva(angulo, maxspeed) {
        if (angulo < 5) return 0;
        const v0    = maxspeed / 3.6;
        const ratio = Math.max(0.15, 1.0 - angulo / 180.0 * 0.85);
        const dv    = Math.max(0, v0 - v0 * ratio);
        const a     = 2.0;
        return (dv / a + dv / a) / 60.0;
    }

    /** Atributo oneway de OSM (_parsear_oneway). */
    function parsearOneway(val, junction) {
        if (junction != null && String(junction).trim().toLowerCase() === 'roundabout') return 'forward';
        if (val == null) return 'both';
        const v = String(val).trim().toLowerCase();
        if (v === 'yes' || v === 'true' || v === '1' || v === 'roundabout') return 'forward';
        if (v === '-1' || v === 'reverse') return 'backward';
        return 'both';
    }

    // Clave de nodo: coordenadas redondeadas a 7 decimales (evita errores de float)
    function nKey(lon, lat) {
        return `${lon.toFixed(7)},${lat.toFixed(7)}`;
    }

    // ── Construcción del grafo (crear_grafo) ─────────────────────────────────

    function _construirGrafo(geojson) {
        const grafo = new Map();
        const nodos = new Map();

        function addEdge(s, e, attrs) {
            const ks = nKey(s[0], s[1]);
            const ke = nKey(e[0], e[1]);
            if (!grafo.has(ks)) grafo.set(ks, new Map());
            // Si ya existía la arista (s,e), la última gana (igual que DiGraph.add_edge)
            grafo.get(ks).set(ke, { ...attrs, u: s, v: e, w: attrs.peso_base, b: false });
            nodos.set(ks, s);
            nodos.set(ke, e);
        }

        for (const feat of (geojson.features || [])) {
            const geom = feat.geometry;
            if (!geom) continue;
            let lineas;
            if (geom.type === 'LineString')           lineas = [geom.coordinates];
            else if (geom.type === 'MultiLineString') lineas = geom.coordinates;
            else continue;

            const p = feat.properties || {};

            let maxspeed = parseFloat(p.maxspeed);
            if (!(maxspeed > 0)) maxspeed = 50;
            maxspeed = Math.max(10, Math.min(120, maxspeed));

            let lanes = parseInt(p.lanes, 10);
            if (!(lanes >= 1)) lanes = 1;

            const highway = String(p.highway || 'unclassified');
            if (TIPOS_PROHIBIDOS.has(highway)) continue;

            const esRotonda = p.junction != null && String(p.junction).trim().toLowerCase() === 'roundabout';
            let oneway = parsearOneway(p.oneway, p.junction);
            if (oneway === 'both' && (highway === 'motorway' || highway === 'motorway_link')) {
                oneway = 'forward';
            }

            const factor = FACTORES_VIA[highway] ?? 1.2;
            const fLanes = lanes >= 3 ? 0.8 : (lanes === 2 ? 0.9 : 1.0);

            for (const linea of lineas) {
                const coords = linea.map(c => [c[0], c[1]]);   // forzar 2D
                for (let i = 0; i < coords.length - 1; i++) {
                    const s = coords[i], e = coords[i + 1];
                    const distKm = haversine(s[1], s[0], e[1], e[0]) / 1000;
                    const tiempo = distKm / maxspeed * 60;

                    let tCurva = 0;
                    if (i > 0) {
                        tCurva = tiempoCurva(anguloGiro(coords[i - 1], s, e), maxspeed);
                        if (esRotonda) tCurva *= FACTOR_ROTONDA_CURVA;
                    }

                    const tiempoTotal = tiempo + tCurva;
                    const attrs = {
                        peso_base:   tiempoTotal * factor * fLanes,
                        tiempo_base: tiempoTotal,
                        dist_km:     distKm,
                        maxspeed, lanes, highway,
                    };

                    if (oneway === 'forward') {
                        addEdge(s, e, attrs);
                    } else if (oneway === 'backward') {
                        addEdge(e, s, attrs);
                    } else {
                        addEdge(s, e, attrs);
                        addEdge(e, s, attrs);
                    }
                }
            }
        }
        return { grafo, nodos };
    }

    // ── Pasos de preparación de pesos (mismo orden que calcular_ruta) ────────

    function _reiniciarPesos(grafo) {
        for (const [, vec] of grafo) {
            for (const [, e] of vec) { e.w = e.peso_base; e.b = false; }
        }
    }

    function _prepararObstaculos(lista) {
        const out = [];
        for (const o of (Array.isArray(lista) ? lista : []).slice(0, MAX_OBSTACULOS)) {
            const lat = Number(o?.lat), lon = Number(o?.lon);
            if (!Number.isFinite(lat) || !Number.isFinite(lon)) continue;

            let radio = Number(o.radio);
            if (!Number.isFinite(radio)) radio = 7;
            radio = Math.max(1, Math.min(500, radio));

            let nivel = parseInt(o.nivel, 10);
            if (!(nivel >= 1)) {
                const ob = Number(o.obstruccion);
                nivel = (!Number.isFinite(ob) || ob <= 0.5) ? 1 : (ob <= 0.83 ? 2 : 3);
            }
            nivel = Math.max(1, Math.min(3, nivel));

            const dLat = radio / 111000 * 1.01;
            const dLon = dLat / Math.max(Math.cos(lat * Math.PI / 180), 0.01);
            out.push({ lat, lon, radio, nivel,
                       la0: lat - dLat, la1: lat + dLat, lo0: lon - dLon, lo1: lon + dLon });
        }
        return out;
    }

    /** Los deltas de nivel de todas las barreras que tocan un tramo se acumulan (máx. 3). */
    function _penalizarObstaculos(grafo, obstaculos) {
        if (!obstaculos.length) return;
        for (const [, vec] of grafo) {
            for (const [, e] of vec) {
                const laMin = Math.min(e.u[1], e.v[1]), laMax = Math.max(e.u[1], e.v[1]);
                const loMin = Math.min(e.u[0], e.v[0]), loMax = Math.max(e.u[0], e.v[0]);
                let delta = 0;
                for (const o of obstaculos) {
                    // Prefiltro por caja envolvente: no cambia el resultado
                    if (laMax < o.la0 || laMin > o.la1 || loMax < o.lo0 || loMin > o.lo1) continue;
                    for (let j = 0; j <= 20; j++) {
                        const t = j / 20;
                        const pLat = e.u[1] + t * (e.v[1] - e.u[1]);
                        const pLon = e.u[0] + t * (e.v[0] - e.u[0]);
                        if (haversine(o.lat, o.lon, pLat, pLon) <= o.radio) { delta += o.nivel; break; }
                    }
                }
                if (delta > 0) {
                    const obstruccion = ESTADO_OBS[Math.min(3, delta)];
                    e.w *= 1.0 / (1.0 - obstruccion * 0.99);
                }
            }
        }
    }

    function _aplicarFactorGlobal(grafo, factor) {
        for (const [, vec] of grafo) for (const [, e] of vec) e.w *= factor;
    }

    function _aplicarVelocidadEmergencia(grafo) {
        for (const [, vec] of grafo) {
            for (const [, e] of vec) {
                const spd = e.maxspeed;
                if (spd > 0) e.w *= spd / (spd + 20.0);
            }
        }
    }

    function _aplicarRestriccionesCamion(grafo) {
        for (const [, vec] of grafo) {
            for (const [, e] of vec) {
                const ancho = (ANCHO_CARRIL_POR_TIPO[e.highway] ?? 2.90) * e.lanes;
                if (ancho < ANCHO_MINIMO_CAMION) {
                    e.w *= 20.0;
                } else if (ancho < ANCHO_COMODO_CAMION) {
                    e.w *= 1.0 + (ANCHO_COMODO_CAMION - ancho) / (ANCHO_COMODO_CAMION - ANCHO_MINIMO_CAMION) * 5.0;
                }
            }
        }
    }

    /** Aristas inversas (x3) para las vías de sentido único urbanas. */
    function _crearContramano(grafo) {
        const extras = new Map();
        for (const [ks, vec] of grafo) {
            for (const [ke, e] of vec) {
                if (grafo.get(ke)?.has(ks)) continue;                 // ya es bidireccional
                if (TIPOS_CONTRAMANO_EXCLUIDOS.has(e.highway)) continue;
                if (!extras.has(ke)) extras.set(ke, new Map());
                extras.get(ke).set(ks, { ...e, u: e.v, v: e.u, w: e.w * 3.0, b: false });
            }
        }
        return extras;
    }

    function _getEdge(grafo, extras, a, b) {
        return grafo.get(a)?.get(b) ?? extras?.get(a)?.get(b) ?? null;
    }

    // ── Nodo más cercano (distancia euclídea en grados, igual que el servidor) ─

    function _nodoCercano(nodos, lon, lat) {
        let mejorKey = null, mejorD = Infinity;
        for (const [k, c] of nodos) {
            const dx = c[0] - lon, dy = c[1] - lat;
            const d = dx * dx + dy * dy;
            if (d < mejorD) { mejorD = d; mejorKey = k; }
        }
        return mejorKey;
    }

    // ── Dijkstra ─────────────────────────────────────────────────────────────

    class MinHeap {
        constructor() { this._data = []; }
        push(item) { this._data.push(item); this._bubbleUp(this._data.length - 1); }
        pop() {
            const top  = this._data[0];
            const last = this._data.pop();
            if (this._data.length > 0) { this._data[0] = last; this._siftDown(0); }
            return top;
        }
        get size() { return this._data.length; }
        _bubbleUp(i) {
            while (i > 0) {
                const parent = (i - 1) >> 1;
                if (this._data[parent][0] <= this._data[i][0]) break;
                [this._data[parent], this._data[i]] = [this._data[i], this._data[parent]];
                i = parent;
            }
        }
        _siftDown(i) {
            const n = this._data.length;
            while (true) {
                let m = i;
                const l = 2 * i + 1, r = 2 * i + 2;
                if (l < n && this._data[l][0] < this._data[m][0]) m = l;
                if (r < n && this._data[r][0] < this._data[m][0]) m = r;
                if (m === i) break;
                [this._data[m], this._data[i]] = [this._data[i], this._data[m]];
                i = m;
            }
        }
    }

    /** Dijkstra sobre el grafo + aristas extra; ignora las bloqueadas (b). Devuelve el camino o null. */
    function _dijkstra(grafo, extras, origen, destino) {
        const dist = new Map([[origen, 0]]);
        const prev = new Map();
        const heap = new MinHeap();
        heap.push([0, origen]);

        const relajar = (u, d0, vecinos) => {
            if (!vecinos) return;
            for (const [v, e] of vecinos) {
                if (e.b) continue;
                const nd = d0 + e.w;
                if (nd < (dist.get(v) ?? Infinity)) {
                    dist.set(v, nd);
                    prev.set(v, u);
                    heap.push([nd, v]);
                }
            }
        };

        while (heap.size > 0) {
            const [d0, u] = heap.pop();
            if (d0 > (dist.get(u) ?? Infinity)) continue;
            if (u === destino) break;
            relajar(u, d0, grafo.get(u));
            if (extras) relajar(u, d0, extras.get(u));
        }

        if (!dist.has(destino)) return null;
        const path = [];
        let cur = destino;
        while (cur !== undefined) { path.unshift(cur); cur = prev.get(cur); }
        return path;
    }

    /**
     * Restricción de giros iterativa, igual que el servidor: se detectan los giros
     * prohibidos de la ruta, se BLOQUEAN esas aristas y se recalcula. Si se agotan las
     * iteraciones se usa la última ruta encontrada.
     */
    function _dijkstraConGiros(grafo, extras, nodos, origen, destino, anguloMax, acumulado) {
        let ultima = null;
        for (let iter = 0; iter < MAX_ITER; iter++) {
            const path = _dijkstra(grafo, extras, origen, destino);
            if (!path) return null;
            ultima = path;

            const coords = path.map(k => nodos.get(k));
            const aBloquear = [];
            for (let i = 1; i < path.length - 1; i++) {
                if (anguloGiro(coords[i - 1], coords[i], coords[i + 1]) > anguloMax) {
                    const e = _getEdge(grafo, extras, path[i], path[i + 1]);
                    if (e) aBloquear.push(e);
                }
                if (acumulado && anguloAcumulado(coords, i, VENTANA_ACUMULADO) > ANGULO_MAX_COCHE) {
                    const e = _getEdge(grafo, extras, path[i], path[i + 1]);
                    if (e) aBloquear.push(e);
                }
            }
            if (aBloquear.length === 0) return path;
            for (const e of aBloquear) e.b = true;
        }
        return ultima;
    }

    // ── Resultado ────────────────────────────────────────────────────────────

    function _rutaAResultado(path, grafo, extras, nodos, factorEventos) {
        const coords = path.map(k => nodos.get(k));
        let distKm = 0, tiempo = 0, tBase = 0;
        const tipos = new Map();

        for (let i = 0; i < path.length - 1; i++) {
            const e = _getEdge(grafo, extras, path[i], path[i + 1]);
            if (!e) continue;
            distKm += e.dist_km;
            tBase  += e.tiempo_base;
            // tiempo real = tiempo base x (peso final / peso base): incluye obstáculos,
            // calendario, emergencia y restricciones de camión
            tiempo += e.peso_base > 0 ? e.tiempo_base * (e.w / e.peso_base) : e.tiempo_base;
            tipos.set(e.highway, (tipos.get(e.highway) || 0) + 1);
        }

        tiempo += OVERHEAD_MIN;
        if (factorEventos > 1.0) tiempo *= factorEventos;

        let tipoDominante = 'unclassified', maxN = 0;
        for (const [hw, n] of tipos) if (n > maxN) { maxN = n; tipoDominante = hw; }

        const velocidad = tBase > 0 ? distKm / (tBase / 60) : 0;

        return {
            geojson: {
                type: 'FeatureCollection',
                features: [{ type: 'Feature',
                             geometry: { type: 'LineString', coordinates: coords },
                             properties: {} }],
            },
            distancia_km:       Math.round(distKm * 100) / 100,
            tiempo_minutos:     Math.round(tiempo * 100) / 100,
            velocidad_media:    Math.round(velocidad * 100) / 100,
            tipo_via_dominante: tipoDominante,
            offline:            true,
        };
    }

    // ── Huella del GeoJSON (evita reconstruir/rescribir la caché si no ha cambiado) ──

    function _huella(geojson) {
        const f = geojson.features || [];
        let chk = 0;
        for (const x of f) {
            const p = x.properties || {};
            chk += (parseInt(p.maxspeed, 10) || 0) + 3 * (parseInt(p.lanes, 10) || 0);
        }
        const pt = x => {
            let c = x?.geometry?.coordinates;
            while (Array.isArray(c) && Array.isArray(c[0])) c = c[0];
            return Array.isArray(c) ? c.slice(0, 2).join(',') : '';
        };
        return f.length + '|' + chk + '|' + pt(f[0]) + '|' + pt(f[f.length - 1]);
    }

    // ═══════════════════════════════════════════════════════════════════════
    // API PÚBLICA
    // ═══════════════════════════════════════════════════════════════════════

    async function _inicializar() {
        try {
            const geojson = await OfflineStore.cargarGrafo();
            if (!geojson) {
                console.info('[DijkstraOffline] No hay grafo en caché: modo offline no disponible todavía.');
                return;
            }
            const meta = await OfflineStore.cargarMetaGrafo().catch(() => null);
            console.info('[DijkstraOffline] Construyendo grafo desde caché…');
            const { grafo, nodos } = _construirGrafo(geojson);
            _grafo = grafo;
            _nodos = nodos;
            _huellaActual = meta?.huella || _huella(geojson);
            _listo = true;
            console.info(`[DijkstraOffline] Grafo listo: ${_nodos.size} nodos`);
        } catch (err) {
            console.error('[DijkstraOffline] Error al inicializar:', err);
        }
    }

    /** Carga el grafo desde IndexedDB. Se ejecuta una sola vez aunque se llame varias. */
    function inicializar() {
        if (!_inicio) _inicio = _inicializar();
        return _inicio;
    }

    /**
     * Actualiza el grafo cacheado cuando hay conexión. Si el GeoJSON no ha cambiado
     * respecto al que ya está en memoria, no hace nada (evita reconstruir ~80k aristas
     * y reescribir IndexedDB en cada arranque).
     */
    async function actualizarCacheGrafo(geojson) {
        try {
            if (_inicio) await _inicio;
            if (!geojson?.features?.length) return;
            const huella = _huella(geojson);
            if (_listo && huella === _huellaActual) return;

            const { grafo, nodos } = _construirGrafo(geojson);
            await OfflineStore.guardarGrafo(geojson);
            await OfflineStore.guardarMetaGrafo({ features: geojson.features.length, huella });
            _grafo = grafo;
            _nodos = nodos;
            _huellaActual = huella;
            _listo = true;
            console.info(`[DijkstraOffline] Caché de grafo actualizada: ${_nodos.size} nodos`);
        } catch (err) {
            console.warn('[DijkstraOffline] No se pudo cachear el grafo:', err);
        }
    }

    function estaListo() { return _listo; }

    /**
     * Calcula una ruta offline. Recibe el mismo payload que /api/calcular-ruta.
     * Cada obstáculo: { lat, lon, radio, nivel (1-3) | obstruccion (0-1) }.
     * Devuelve { geojson, distancia_km, tiempo_minutos, velocidad_media, ... } o { error }.
     */
    function calcularRuta(payload) {
        if (!_listo) {
            return { error: 'Motor offline no inicializado. Conecta al servidor al menos una vez para cachear el grafo.' };
        }

        const {
            origen, destino,
            obstaculos            = [],
            tipo_vehiculo         = 'coche',
            emergencia            = false,
            emerg_velocidad       = true,
            emerg_giros           = true,
            emerg_sentido         = true,
            coef_temporal         = 1.0,
            factor_eventos_global = 1.0,
        } = payload || {};

        try {
            if (!origen || !destino ||
                !Number.isFinite(Number(origen.lat))  || !Number.isFinite(Number(origen.lon)) ||
                !Number.isFinite(Number(destino.lat)) || !Number.isFinite(Number(destino.lon))) {
                return { error: 'Origen o destino no válidos.' };
            }

            const esCamion = tipo_vehiculo === 'camion';
            const coef     = Math.max(0.5, Math.min(3.0, Number(coef_temporal) || 1.0));
            const fEventos = Math.max(1.0, Math.min(100.0, Number(factor_eventos_global) || 1.0));

            // 1) Pesos de trabajo, en el mismo orden que el servidor
            _reiniciarPesos(_grafo);
            _penalizarObstaculos(_grafo, _prepararObstaculos(obstaculos));
            if (coef !== 1.0) _aplicarFactorGlobal(_grafo, coef);
            if (emergencia && !emerg_velocidad) _aplicarVelocidadEmergencia(_grafo);
            if (esCamion) _aplicarRestriccionesCamion(_grafo);
            const extras = (emergencia && !emerg_sentido) ? _crearContramano(_grafo) : null;

            // 2) Nodos más cercanos
            const origenKey  = _nodoCercano(_nodos, Number(origen.lon),  Number(origen.lat));
            const destinoKey = _nodoCercano(_nodos, Number(destino.lon), Number(destino.lat));
            if (!origenKey || !destinoKey) {
                return { error: 'No se encontraron nodos cercanos al origen o destino.' };
            }

            // 3) Restricción de giros según vehículo y modo emergencia
            let anguloMax = 180, aplicarGiros = false, acumulado = false;
            if (esCamion) {
                anguloMax = ANGULO_MAX_CAMION; aplicarGiros = true;
            } else if (!emergencia || emerg_giros) {
                anguloMax = ANGULO_MAX_COCHE;  aplicarGiros = true; acumulado = true;
            }

            const path = aplicarGiros
                ? _dijkstraConGiros(_grafo, extras, _nodos, origenKey, destinoKey, anguloMax, acumulado)
                : _dijkstra(_grafo, extras, origenKey, destinoKey);

            if (!path) {
                let msg = 'No existe camino entre origen y destino en el sentido de la marcha';
                if (esCamion) msg += ' (no se encontró ruta sin giros imposibles para vehículo pesado)';
                else if (aplicarGiros) msg += ' (no se encontró ruta sin cambios de sentido bruscos para turismo)';
                return { error: msg };
            }
            if (path.length < 2) {
                return { error: 'El origen y el destino caen en el mismo punto de la red.' };
            }

            return _rutaAResultado(path, _grafo, extras, _nodos, fEventos);

        } catch (err) {
            console.error('[DijkstraOffline] Error al calcular ruta:', err);
            return { error: 'Error interno del motor offline.' };
        }
    }

    return { inicializar, actualizarCacheGrafo, estaListo, calcularRuta };
})();

window.DijkstraOffline = DijkstraOffline;