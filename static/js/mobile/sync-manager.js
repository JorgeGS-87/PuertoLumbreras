/**
 * sync-manager.js
 * Orquestador offline-first para GeoRuta (versión móvil).
 *
 * Responsabilidades:
 *   1. Detectar si el servidor Flask está disponible.
 *   2. Interceptar calcularRuta(): servidor si hay conexión, DijkstraOffline si no.
 *   3. Interceptar crearObstaculo(): encolar en IndexedDB si está offline (solo usuarios registrados).
 *   4. Al recuperar conexión: guardar la sesión de obstáculos en el servidor (usuarios registrados).
 *   5. Mostrar badge de estado (verde online / rojo offline) en la UI.
 *
 * Notas de implementación:
 *   - Las variables de route-manager.js / map-config.js (puntoOrigen, puntoDestino,
 *     obstaculos, rutaLayer) se declaran con `let`, por lo que NO son propiedades de
 *     window: se acceden por nombre, nunca como window.X.
 *   - Los parches son idempotentes (_offlineAware) y no sondean: este script se
 *     inicializa en DOMContentLoaded, cuando todos los scripts ya se han ejecutado.
 */

const SyncManager = (() => {

    // ── Estado ───────────────────────────────────────────────────────────────
    let _online          = true;    // ¿Servidor accesible?
    let _sincronizando   = false;
    let _iniciado        = false;
    let _checkInterval   = null;
    const CHECK_MS       = 8000;    // Comprobar cada 8 segundos
    const PING_ENDPOINT  = '/api/auth/me';

    // ── Helpers ──────────────────────────────────────────────────────────────

    function _esRegistrado() {
        return ['registrado', 'admin'].includes(window._userRol);
    }

    function _hayStore() {
        return typeof OfflineStore !== 'undefined';
    }

    function _radioObstaculo() {
        return (typeof RADIO_OBSTACULO_M !== 'undefined') ? RADIO_OBSTACULO_M : 7;
    }

    function _obstaculosMapa() {
        return (typeof obstaculos !== 'undefined' ? obstaculos : []).filter(Boolean);
    }

    function _notificar(msg, tipo) {
        if (typeof showNotification === 'function') showNotification(msg, tipo);
    }

    function _finProgreso() {
        if (typeof ocultarProgreso === 'function') ocultarProgreso();
    }

    // Mismo sistema de 3 niveles que route-manager.js (_nivelObs)
    function _nivelDeObstruccion(p) {
        if (typeof _nivelObs === 'function') return _nivelObs(p);
        const v = p ?? 0.33;
        return v <= 0.5 ? 1 : (v <= 0.8 ? 2 : 3);
    }

    // Mismo cálculo que calcularRuta() de route-manager.js: factor máximo de los eventos activos
    function _factorEventosGlobal(fecha) {
        if (typeof window.obtenerPenalizacionEventos !== 'function') return 1.0;
        if (typeof eventos === 'undefined' || !eventos.some(Boolean)) return 1.0;
        const geo = window.currentViasGeoJSON;
        if (!geo?.features?.length) return 1.0;
        let max = 1.0;
        outer: for (const feat of geo.features) {
            const lineas = feat.geometry?.type === 'MultiLineString'
                ? feat.geometry.coordinates : [feat.geometry?.coordinates || []];
            for (const linea of lineas) {
                for (let i = 0; i < linea.length - 1; i++) {
                    const f = window.obtenerPenalizacionEventos(linea[i], linea[i + 1], fecha);
                    if (f > max) { max = f; if (max >= 100) break outer; }
                }
            }
        }
        return max;
    }

    // ── Badge de estado ──────────────────────────────────────────────────────

    function _actualizarBadge(online) {
        const dot = document.getElementById('network-dot');
        if (!dot) return;

        dot.style.display      = 'block';
        dot.style.width        = '10px';
        dot.style.height       = '10px';
        dot.style.borderRadius = '50%';
        dot.style.position     = 'fixed';
        dot.style.bottom       = '72px';   // encima de la bottom nav
        dot.style.right        = '12px';
        dot.style.zIndex       = '9000';
        dot.style.boxShadow    = '0 1px 4px rgba(0,0,0,0.4)';
        dot.title = online ? 'Conectado al servidor' : 'Modo offline — rutas calculadas localmente';

        if (online) {
            dot.style.background = '#27ae60';
            dot.style.animation  = 'none';
        } else {
            dot.style.background = '#e74c3c';
            dot.style.animation  = 'offlinePulse 2s infinite';
            _inyectarAnimacion();
        }
    }

    function _inyectarAnimacion() {
        if (document.getElementById('__sync-anim')) return;
        const style = document.createElement('style');
        style.id = '__sync-anim';
        style.textContent = `
            @keyframes offlinePulse {
                0%,100% { opacity: 1; transform: scale(1); }
                50%      { opacity: 0.5; transform: scale(1.3); }
            }
        `;
        document.head.appendChild(style);
    }

    // ── Detección de conectividad ────────────────────────────────────────────

    async function _ping() {
        try {
            const r = await fetch(PING_ENDPOINT, {
                method: 'GET',
                silencioso: true,
                // Timeout corto para no bloquear la UI
                signal: AbortSignal.timeout ? AbortSignal.timeout(3000) : undefined,
            });
            return r.status < 500;
        } catch {
            return false;
        }
    }

    async function _comprobarConexion() {
        const estaba = _online;
        _online      = await _ping();
        _actualizarBadge(_online);

        if (!estaba && _online) {
            console.info('[SyncManager] Conexión recuperada — sincronizando...');
            _notificar('🟢 Conexión recuperada — sincronizando datos...', 'success');
            await sincronizarPendientes();
        } else if (estaba && !_online) {
            console.info('[SyncManager] Sin conexión — modo offline activado');
            _notificar('🔴 Sin conexión — modo offline activado', 'warning');
        }
    }

    // ── Inicialización ───────────────────────────────────────────────────────

    async function inicializar() {
        if (_iniciado) return;       // evita duplicar intervalo, listeners y parches
        _iniciado = true;

        // Parchear antes de la primera comprobación (puede tardar hasta 3 s sin red)
        _parcharCalcularRuta();
        _parcharCrearObstaculo();

        // Eventos nativos del navegador (complementarios al ping)
        window.addEventListener('online',  () => _comprobarConexion());
        window.addEventListener('offline', () => {
            _online = false;
            _actualizarBadge(false);
        });

        await _comprobarConexion();

        // Inicializar motor Dijkstra offline en segundo plano
        if (window.DijkstraOffline) {
            DijkstraOffline.inicializar().then(() => {
                if (DijkstraOffline.estaListo())
                    console.info('[SyncManager] Motor offline listo');
            }).catch(e => console.warn('[SyncManager] No se pudo iniciar el motor offline:', e));
        }

        // Polling periódico
        _checkInterval = setInterval(_comprobarConexion, CHECK_MS);

        console.info('[SyncManager] Inicializado');
    }

    // ── Intercepción de calcularRuta ─────────────────────────────────────────

    /**
     * Sustituye la función global calcularRuta() por una versión que decide
     * automáticamente si usar el servidor o el motor offline.
     */
    function _parcharCalcularRuta() {
        const _orig = window.calcularRuta;
        if (typeof _orig !== 'function') {
            console.warn('[SyncManager] calcularRuta no disponible: modo offline de rutas desactivado.');
            return;
        }
        if (_orig._offlineAware) return;

        const parcheada = async function (forzar = false) {
            // Ping rápido siempre — fuente de verdad en el momento de calcular
            const servidorVivo = await _ping();
            _online = servidorVivo;
            _actualizarBadge(servidorVivo);

            if (servidorVivo) {
                return _orig.call(this, forzar);
            }

            // ── Sin conexión: Dijkstra local ──
            console.warn('[SyncManager] Servidor no alcanzable — usando Dijkstra offline');
            _notificar('🔴 Sin conexión — calculando ruta localmente', 'warning');

            if (!window.DijkstraOffline?.estaListo()) {
                _notificar('⚠️ Motor offline no disponible. Conecta al servidor al menos una vez.', 'warning');
                _finProgreso();
                return;
            }

            if (typeof puntoOrigen === 'undefined' || !puntoOrigen ||
                typeof puntoDestino === 'undefined' || !puntoDestino) {
                _finProgreso();
                return;
            }

            // Obstáculos del mapa + pendientes de IndexedDB que no estén ya en el mapa
            const aPayload = (lat, lon, obstruccion) => ({
                lat, lon,
                radio:       _radioObstaculo(),
                nivel:       _nivelDeObstruccion(obstruccion),   // modelo actual (3 niveles)
                obstruccion: obstruccion ?? 0.33,                // compatibilidad con el motor antiguo
            });

            const delMapa = _obstaculosMapa()
                .map(o => aPayload(o.latlng.lat, o.latlng.lng, o.obstruccion));

            let pendientes = [];
            if (_hayStore()) pendientes = await OfflineStore.obtenerPendientes().catch(() => []);

            const claves   = new Set(delMapa.map(o => o.lat + ',' + o.lon));
            const todosObs = [
                ...delMapa,
                ...pendientes
                    .filter(p => !claves.has(p.lat + ',' + p.lng))
                    .map(p => aPayload(p.lat, p.lng, p.obstruccion)),
            ];

            const fechaEfectiva = typeof obtenerFechaEfectiva === 'function' ? obtenerFechaEfectiva() : new Date();
            const coefTemporal  = typeof obtenerCoeficiente   === 'function' ? obtenerCoeficiente(fechaEfectiva) : 1.0;

            const payload = {
                origen:          { lat: puntoOrigen.lat,  lon: puntoOrigen.lng  },
                destino:         { lat: puntoDestino.lat, lon: puntoDestino.lng },
                obstaculos:      forzar ? [] : todosObs,
                tipo_vehiculo:   window._vehiculoActual  || 'coche',
                emergencia:      window._modoEmergencia  || false,
                emerg_velocidad: window._emergVelocidad !== false,
                emerg_giros:     window._emergGiros     !== false,
                emerg_sentido:   window._emergSentido   !== false,
                coef_temporal:   coefTemporal,
                factor_eventos_global: _factorEventosGlobal(fechaEfectiva),
            };

            if (typeof mostrarProgreso === 'function') mostrarProgreso('Calculando ruta offline…', 50);

            let data;
            try {
                data = DijkstraOffline.calcularRuta(payload);
            } catch (e) {
                console.error('[SyncManager] Error en el motor offline:', e);
                data = { error: 'Error en el cálculo offline' };
            }

            _finProgreso();

            if (!data || data.error) {
                _notificar('❌ ' + (data?.error || 'Error offline'), 'error');
                return;
            }

            _mostrarResultadoOffline(data);
        };

        parcheada._offlineAware = true;
        window.calcularRuta = parcheada;

        console.info('[SyncManager] calcularRuta() interceptada para modo offline');
    }

    /**
     * Dibuja la ruta en el mapa usando las variables de route-manager.js
     * (rutaLayer es un `let` global: se asigna por nombre, no por window).
     */
    function _mostrarResultadoOffline(data) {
        try {
            // Eliminar ruta anterior
            if (typeof rutaLayer !== 'undefined' && rutaLayer) { map.removeLayer(rutaLayer); rutaLayer = null; }
            if (window._rutaLayerBordeEmergencia) {
                map.removeLayer(window._rutaLayerBordeEmergencia);
                window._rutaLayerBordeEmergencia = null;
            }
            // Y la que pudiera estar pintada desde el historial
            if (typeof historialLimpiarCapaMapa === 'function') historialLimpiarCapaMapa();

            const esEmergencia = window._modoEmergencia === true;
            const esCamion     = window._vehiculoActual === 'camion';

            const color  = esEmergencia ? '#e74c3c' : esCamion ? '#2980b9' : '#85c9f7';
            const weight = esEmergencia || esCamion ? 6 : 5;

            const coords = data.geojson.features[0].geometry.coordinates.map(c => [c[1], c[0]]);

            if (esEmergencia) {
                window._rutaLayerBordeEmergencia = L.polyline(coords, {
                    color: '#c0392b', weight: weight + 4, opacity: 0.6
                }).addTo(map);
            }

            rutaLayer = L.polyline(coords, { color, weight, opacity: 0.85 }).addTo(map);
            map.fitBounds(rutaLayer.getBounds(), { padding: [30, 30] });

            _rellenarResumen(data);

            _notificar(
                `📍 Ruta offline: ${data.distancia_km.toFixed(2)} km · ${_formatearTiempo(data.tiempo_minutos)} (calculada localmente)`,
                'info'
            );

            window._rutaCalculadaDuracionMinutos = data.tiempo_minutos;

        } catch (err) {
            console.error('[SyncManager] Error al mostrar resultado offline:', err);
        }
    }

    /**
     * Rellena el panel de resultados. Acepta los dos juegos de IDs que existen:
     *   - IDs del panel actual:  msw-distancia-km / msw-tiempo-minutos / msw-velocidad
     *     (la unidad va en un span aparte, se escribe solo el número)
     *   - IDs antiguos:          msw-ruta-distancia / msw-ruta-tiempo / msw-ruta-velocidad
     *     (se escribe el valor con su unidad)
     */
    function _rellenarResumen(data) {
        const panel = document.getElementById('msw-resultados-ruta');
        if (panel) panel.style.display = 'block';

        const poner = (idNuevo, textoNuevo, idViejo, textoViejo) => {
            const el = document.getElementById(idNuevo);
            if (el) { el.textContent = textoNuevo; return; }
            const el2 = document.getElementById(idViejo);
            if (el2) el2.textContent = textoViejo;
        };

        poner('msw-distancia-km',   data.distancia_km.toFixed(2),
              'msw-ruta-distancia', data.distancia_km.toFixed(2) + ' km');
        poner('msw-tiempo-minutos', _formatearTiempo(data.tiempo_minutos),
              'msw-ruta-tiempo',    _formatearTiempo(data.tiempo_minutos));
        poner('msw-velocidad',      data.velocidad_media.toFixed(0),
              'msw-ruta-velocidad', data.velocidad_media.toFixed(0) + ' km/h');

        const tv = document.getElementById('msw-tipo-via');
        if (tv && data.tipo_via_dominante) tv.textContent = data.tipo_via_dominante;
    }

    function _formatearTiempo(minutos) {
        if (minutos < 1)  return Math.round(minutos * 60) + ' s';
        if (minutos < 60) return Math.round(minutos) + ' min';
        const h = Math.floor(minutos / 60);
        const m = Math.round(minutos % 60);
        return `${h} h ${m} min`;
    }

    // ── Intercepción de crearObstaculo ───────────────────────────────────────

    function _parcharCrearObstaculo() {
        const _origCrear = window.crearObstaculo;
        if (typeof _origCrear !== 'function') {
            console.warn('[SyncManager] crearObstaculo no disponible: cola offline de obstáculos desactivada.');
            return;
        }
        if (_origCrear._offlineAware) return;

        const parcheada = async function (latlng, obstruccion, obsId, portal) {
            // Con conexión, o invitado (sus obstáculos nunca se guardan en servidor):
            // comportamiento normal. Se reenvían TODOS los argumentos (incluido portal).
            if (_online || !_esRegistrado() || !_hayStore()) {
                return _origCrear.apply(this, arguments);
            }

            // Sin conexión y usuario registrado: encolar en IndexedDB y dibujar en local
            const obs = {
                lat:         latlng.lat,
                lng:         latlng.lng,
                obstruccion: obstruccion ?? 0.33,
                obsId:       obsId || null,
                portal:      portal || '',
                nivel:       _nivelDeObstruccion(obstruccion),
            };

            const localId = await OfflineStore.encolarObstaculo(obs).catch(() => null);

            _origCrear.apply(this, arguments);   // dibuja el marcador

            _notificar('🚧 Obstáculo guardado offline — se sincronizará al recuperar conexión', 'warning');
            console.info('[SyncManager] Obstáculo encolado offline, localId:', localId);
        };

        parcheada._offlineAware = true;
        window.crearObstaculo = parcheada;

        console.info('[SyncManager] crearObstaculo() interceptada para modo offline');
    }

    // ── Sincronización al recuperar conexión ─────────────────────────────────

    /**
     * Al recuperar conexión, guarda la sesión de obstáculos del usuario en el
     * servidor (los obstáculos creados offline ya están en el mapa) y marca la
     * cola de IndexedDB como sincronizada.
     * Solo aplica a usuarios registrados; con la capa compartida activa, los
     * cambios se gestionan por WebSocket y no se toca la sesión privada.
     */
    async function sincronizarPendientes() {
        if (_sincronizando) return;
        _sincronizando = true;

        try {
            if (!_esRegistrado() || !_hayStore() || window._capaCompartidaActiva) return;

            const pendientes = await OfflineStore.obtenerPendientes();
            if (!pendientes.length) return;

            if (typeof sesionGuardarObstaculos !== 'function') {
                console.warn('[SyncManager] session-persistence.js no cargado: los pendientes se conservan.');
                return;
            }

            console.info(`[SyncManager] Sincronizando ${pendientes.length} obstáculo(s)...`);
            const guardado = await sesionGuardarObstaculos(true);

            if (!guardado) {
                _notificar(`⚠️ ${pendientes.length} obstáculo(s) no pudieron sincronizarse`, 'warning');
                return;
            }

            for (const obs of pendientes) {
                await OfflineStore.marcarSincronizado(obs.localId, obs.obsId);
            }
            _notificar(`✅ ${pendientes.length} obstáculo(s) guardados en tu sesión`, 'success');

        } catch (e) {
            console.error('[SyncManager] Error en sincronización:', e);
        } finally {
            _sincronizando = false;
        }
    }

    // ── Cachear grafo cuando el servidor lo sirve ─────────────────────────────

    /**
     * Llamar cuando se recibe el GeoJSON de vías del servidor.
     * Actualiza la caché de IndexedDB para uso offline.
     */
    async function cachearGrafo(geojson) {
        if (!window.DijkstraOffline) return;
        // Copia SÍNCRONA, antes de cualquier await: layer-manager.js llama justo después
        // a procesarVias(), que altera las propiedades (maxspeed=30 en toda vía residential)
        // y dejarían de coincidir con las que usa el servidor.
        let copia;
        try {
            copia = (typeof structuredClone === 'function')
                ? structuredClone(geojson) : JSON.parse(JSON.stringify(geojson));
        } catch (e) {
            copia = JSON.parse(JSON.stringify(geojson));
        }
        try {
            await DijkstraOffline.actualizarCacheGrafo(copia);
        } catch (e) {
            console.warn('[SyncManager] No se pudo cachear el grafo:', e);
        }
    }

    /** Devuelve true si el servidor está accesible. */
    function estaOnline() { return _online; }

    // ── API pública ──────────────────────────────────────────────────────────
    return {
        inicializar,
        estaOnline,
        sincronizarPendientes,
        cachearGrafo,
    };
})();

window.GeoRutaSyncManager = SyncManager;

// Auto-inicializar en DOMContentLoaded
document.addEventListener('DOMContentLoaded', () => {
    GeoRutaSyncManager.inicializar();
});