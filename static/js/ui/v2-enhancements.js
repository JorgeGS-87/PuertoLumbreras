/**
 * v2-enhancements.js — Mejoras de la versión 2 (solo lo carga index_v2.html).
 *
 *  1. Origen y destino son campos de texto escribibles, con sugerencias de
 *     direcciones (portales), puntos de interés y coordenadas "lat, lon".
 *     El botón 📍 de cada campo sigue permitiendo elegir el punto en el mapa.
 *  2. Los campos muestran el nombre de la calle (geocodificación inversa con
 *     /api/portal-por-coordenadas) en lugar de las coordenadas.
 *  3. El resultado muestra "por <calle principal>" y el tipo de vía en español.
 *  4. La línea de la ruta usa el color principal del tema, más visible.
 *  5. El historial guarda el nombre de la calle en lugar de las coordenadas.
 *
 * No modifica ningún fichero de la v1: envuelve funciones globales de
 * route-manager.js y map-widgets.js manteniendo su comportamiento original.
 */
(function () {
    'use strict';

    const COLOR_RUTA        = '#2563eb';
    const COLOR_RUTA_CAMION = '#1e3a8a';
    const RADIO_GEOCOD_M    = 60;     // portal más lejano que se acepta como "dirección" del punto

    const TIPOS_VIA_ES = {
        motorway: 'Autovía', motorway_link: 'Enlace de autovía',
        trunk: 'Vía rápida', trunk_link: 'Enlace de vía rápida',
        primary: 'Carretera principal', primary_link: 'Enlace de carretera principal',
        secondary: 'Carretera secundaria', secondary_link: 'Enlace de carretera secundaria',
        tertiary: 'Carretera local', tertiary_link: 'Enlace de carretera local',
        residential: 'Calle residencial', living_street: 'Calle de prioridad peatonal',
        unclassified: 'Vía sin clasificar', service: 'Vía de servicio',
        track: 'Camino', road: 'Vía', path: 'Senda', footway: 'Paso peatonal',
        pedestrian: 'Calle peatonal', steps: 'Escaleras', cycleway: 'Carril bici',
    };

    // ── Utilidades ───────────────────────────────────────────────────────────
    const $ = id => document.getElementById(id);
    const norm = s => String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();
    const titulo = s => String(s || '').toLowerCase().replace(/(^|[\s(/-])(\p{L})/gu, (m, a, b) => a + b.toUpperCase());
    const escapar = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

    function nombreDePortal(p) {
        const via = [p.tipo_vial, p.nombre_via].filter(x => x && x !== 'None' && x !== 'nan').join(' ');
        const num = p.numero && p.numero !== 'None' && p.numero !== 'nan' ? String(p.numero).replace(/\.0$/, '') : '';
        return titulo(via) + (num ? `, ${num}` : '');
    }

    /** "37.558, -1.811" (o "-1.811, 37.558") → {lat, lon} dentro de la zona; si no, null. */
    function parsearCoordenadas(texto) {
        const m = String(texto).trim().match(/^(-?\d{1,3}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)$/);
        if (!m) return null;
        let a = parseFloat(m[1]), b = parseFloat(m[2]);
        if (Math.abs(a) < Math.abs(b)) [a, b] = [b, a];          // lat (~37) va primero
        if (a < 35 || a > 40 || b < -4 || b > 1) return null;    // fuera de la Región de Murcia y alrededores
        return { lat: a, lon: b };
    }

    // ── Geocodificación inversa (con caché) ─────────────────────────────────
    const _cacheInversa = new Map();
    async function nombreDeCoordenadas(latlng) {
        const clave = latlng.lat.toFixed(5) + ',' + latlng.lng.toFixed(5);
        if (_cacheInversa.has(clave)) return _cacheInversa.get(clave);
        let nombre = null;
        try {
            const r = await fetch(`/api/portal-por-coordenadas?lat=${latlng.lat}&lon=${latlng.lng}&radio=${RADIO_GEOCOD_M}`);
            if (r.ok) {
                const d = await r.json();
                if (d && d.resultado) nombre = (d.distancia > 25 ? 'Cerca de ' : '') + nombreDePortal(d.resultado);
            }
        } catch (_) { /* sin servidor o sin portales: se usa el texto genérico */ }
        if (!nombre) nombre = nombreViaCercana(latlng);
        _cacheInversa.set(clave, nombre);
        return nombre;
    }

    /** Si no hay portal cerca (zona rural), usar el nombre de la vía más próxima. */
    function nombreViaCercana(latlng) {
        const idx = indiceNombresVia();
        if (!idx.length) return null;
        let mejor = null, dMin = Infinity;
        const k = Math.cos(latlng.lat * Math.PI / 180);
        for (const s of idx) {
            const dx = (s.lon - latlng.lng) * k, dy = s.lat - latlng.lat;
            const d = dx * dx + dy * dy;
            if (d < dMin) { dMin = d; mejor = s; }
        }
        // ~150 m como máximo (en grados al cuadrado)
        return mejor && dMin < Math.pow(150 / 111000, 2) ? mejor.nombre : null;
    }

    // ── Índice de nombres de vía (para "por <calle>") ───────────────────────
    let _idxNombres = null, _idxClave = null;
    function indiceNombresVia() {
        const geo = window.currentViasGeoJSON;
        if (!geo || !geo.features) return [];
        const clave = geo.features.length;
        if (_idxNombres && _idxClave === clave) return _idxNombres;
        const idx = [];
        for (const f of geo.features) {
            const n = f.properties && (f.properties.name || f.properties.nombre || f.properties.NOMBRE);
            if (!n || n === 'None' || n === 'nan') continue;
            const g = f.geometry; if (!g) continue;
            const lineas = g.type === 'MultiLineString' ? g.coordinates : [g.coordinates];
            for (const l of lineas) for (let i = 0; i < l.length - 1; i++) {
                idx.push({ lon: (l[i][0] + l[i + 1][0]) / 2, lat: (l[i][1] + l[i + 1][1]) / 2, nombre: titulo(n) });
            }
        }
        _idxNombres = idx; _idxClave = clave;
        return idx;
    }

    /** Calle por la que discurre la mayor parte de la ruta (ponderado por longitud). */
    function callePrincipal(coords) {
        const idx = indiceNombresVia();
        if (!idx.length || !coords || coords.length < 2) return null;
        const peso = {};
        for (let i = 0; i < coords.length - 1; i++) {
            const lon = (coords[i][0] + coords[i + 1][0]) / 2, lat = (coords[i][1] + coords[i + 1][1]) / 2;
            const k = Math.cos(lat * Math.PI / 180);
            let mejor = null, dMin = Infinity;
            for (const s of idx) {
                const dx = (s.lon - lon) * k, dy = s.lat - lat, d = dx * dx + dy * dy;
                if (d < dMin) { dMin = d; mejor = s; }
            }
            if (!mejor || dMin > Math.pow(20 / 111000, 2)) continue;      // tramo sin nombre cerca
            const len = Math.hypot((coords[i + 1][0] - coords[i][0]) * k, coords[i + 1][1] - coords[i][1]);
            peso[mejor.nombre] = (peso[mejor.nombre] || 0) + len;
        }
        let top = null, pMax = 0;
        for (const [n, p] of Object.entries(peso)) if (p > pMax) { pMax = p; top = n; }
        return top;
    }

    // ── Fijar origen / destino desde el campo de texto ──────────────────────
    function limpiarRutaDibujada() {
        if (typeof rutaLayer !== 'undefined' && rutaLayer) { map.removeLayer(rutaLayer); rutaLayer = null; }
        if (window._rutaLayerBordeEmergencia) { map.removeLayer(window._rutaLayerBordeEmergencia); window._rutaLayerBordeEmergencia = null; }
        (window.segmentosBloqueadosCapas || []).forEach(c => map.removeLayer(c));
        window.segmentosBloqueadosCapas = [];
        const res = $('msw-resultados-ruta'); if (res) res.style.display = 'none';
    }

    function fijarPunto(tipo, lat, lon, nombre) {
        const ll = L.latLng(lat, lon);
        ll._v2nombre = nombre;
        limpiarRutaDibujada();
        window._esperandoOrigen = window._esperandoDestino = false;
        if (typeof ocultarInstruccion === 'function') ocultarInstruccion();
        $('map')?.classList.remove('cursor-origen', 'cursor-destino');

        if (tipo === 'origen') {
            if (marcadorOrigen) map.removeLayer(marcadorOrigen);
            puntoOrigen = ll;
            marcadorOrigen = L.marker(ll, { icon: crearIconoMarcador('📍') }).addTo(map);
        } else {
            if (marcadorDestino) map.removeLayer(marcadorDestino);
            puntoDestino = ll;
            marcadorDestino = L.marker(ll, { icon: crearIconoMarcador('🎯') }).addTo(map);
        }
        if (typeof _actualizarLabels === 'function') _actualizarLabels();
        if (typeof window._actualizarLabelsMsw === 'function') window._actualizarLabelsMsw();

        if (puntoOrigen && puntoDestino) {
            map.fitBounds(L.latLngBounds([puntoOrigen, puntoDestino]), { padding: [90, 90], maxZoom: 17 });
        } else {
            map.setView(ll, Math.max(map.getZoom(), 16));
        }
        // Pasar el foco al campo siguiente que falte
        if (tipo === 'origen' && !puntoDestino) $('v2-destino-input')?.focus();
    }

    // ── Sugerencias ─────────────────────────────────────────────────────────
    function buscarPois(q) {
        const geo = window.currentPuntosGeoJSON;
        if (!geo || !geo.features) return [];
        const nq = norm(q);
        const out = [];
        for (const f of geo.features) {
            const p = f.properties || {};
            const nombre = p.Nombre || p.nombre || p.name;
            if (!nombre || !norm(nombre).includes(nq)) continue;
            const c = f.geometry && f.geometry.coordinates;
            if (!c) continue;
            out.push({ titulo: titulo(nombre), detalle: p.tipo || p._capa || 'Punto de interés', lat: c[1], lon: c[0] });
            if (out.length >= 5) break;
        }
        return out;
    }

    async function buscarDirecciones(q) {
        // "Calle Francia, 32" y "Calle Francia 32" se tratan igual
        const consulta = q.replace(/,\s*/, ' ').trim();
        try {
            const r = await fetch('/api/buscar-portal?q=' + encodeURIComponent(consulta));
            if (!r.ok) return [];
            const d = await r.json();
            // Varias entradas por calle si no se dio número: quedarse con una por calle + número
            const vistos = new Set(), out = [];
            for (const p of (d.resultados || [])) {
                const t = nombreDePortal(p);
                if (vistos.has(t)) continue;
                vistos.add(t);
                out.push({ titulo: t, detalle: [p.cod_postal, titulo(p.municipio)].filter(x => x && x !== 'None').join(' · '), lat: p.lat, lon: p.lon });
                if (out.length >= 8) break;
            }
            return out;
        } catch (_) { return []; }
    }

    function crearCampo(tipo) {
        const label = $(`msw-${tipo}-label`);
        if (!label || $(`v2-${tipo}-input`)) return;
        label.style.display = 'none';      // se mantiene en el DOM: map-widgets.js lo consulta

        const wrap = document.createElement('div');
        wrap.className = 'v2-punto-wrap';
        wrap.innerHTML = `
            <input id="v2-${tipo}-input" class="v2-punto-input" type="text" autocomplete="off" spellcheck="false"
                   placeholder="${tipo === 'origen' ? 'Origen: calle, número, lugar o coordenadas' : 'Destino: calle, número, lugar o coordenadas'}"
                   aria-label="${tipo === 'origen' ? 'Origen' : 'Destino'}">
            <button type="button" class="v2-punto-pick" title="Elegir el ${tipo} en el mapa"
                    aria-label="Elegir el ${tipo} en el mapa">📍</button>
            <div class="v2-sugerencias" role="listbox"></div>`;
        label.parentNode.insertBefore(wrap, label.nextSibling);

        const input = wrap.querySelector('input');
        const lista = wrap.querySelector('.v2-sugerencias');
        let items = [], activo = -1, temporizador = null, peticion = 0;

        wrap.querySelector('.v2-punto-pick').addEventListener('click', () => {
            cerrar();
            (tipo === 'origen' ? window.iniciarSeleccionOrigen : window.iniciarSeleccionDestino)?.();
        });

        function pintar() {
            if (!items.length) {
                lista.innerHTML = `<div class="v2-sugerencia-vacia">Sin resultados. Prueba con "Calle, número" o elige en el mapa con 📍</div>`;
            } else {
                lista.innerHTML = items.map((it, i) =>
                    `<div class="v2-sugerencia${i === activo ? ' activa' : ''}" data-i="${i}" role="option">
                        ${escapar(it.titulo)}<small>${escapar(it.detalle || '')}</small></div>`).join('');
            }
            lista.classList.add('abierto');
        }
        function cerrar() { lista.classList.remove('abierto'); activo = -1; }
        function elegir(i) {
            const it = items[i]; if (!it) return;
            cerrar();
            fijarPunto(tipo, it.lat, it.lon, it.nombre === null ? null : it.titulo);
        }
        function restaurar() {
            const p = tipo === 'origen' ? puntoOrigen : puntoDestino;
            input.value = p ? (p._v2nombre || '') : '';
        }

        input.addEventListener('input', () => {
            clearTimeout(temporizador);
            const q = input.value.trim();
            if (q.length < 2) { cerrar(); return; }
            temporizador = setTimeout(async () => {
                const id = ++peticion;
                const coords = parsearCoordenadas(q);
                let res = [];
                // nombre null: al fijarlo se busca la calle de esas coordenadas
                if (coords) res.push({ titulo: `${coords.lat.toFixed(5)}, ${coords.lon.toFixed(5)}`, detalle: 'Usar estas coordenadas', lat: coords.lat, lon: coords.lon, nombre: null });
                res = res.concat(buscarPois(q));
                if (!coords) res = res.concat(await buscarDirecciones(q));
                if (id !== peticion) return;          // llegó otra pulsación mientras tanto
                items = res; activo = res.length ? 0 : -1;
                pintar();
            }, 220);
        });
        input.addEventListener('keydown', e => {
            if (!lista.classList.contains('abierto')) return;
            if (e.key === 'ArrowDown') { activo = Math.min(items.length - 1, activo + 1); pintar(); e.preventDefault(); }
            else if (e.key === 'ArrowUp') { activo = Math.max(0, activo - 1); pintar(); e.preventDefault(); }
            else if (e.key === 'Enter') { if (activo >= 0) elegir(activo); e.preventDefault(); }
            else if (e.key === 'Escape') { cerrar(); restaurar(); input.blur(); }
        });
        lista.addEventListener('mousedown', e => {
            const el = e.target.closest('.v2-sugerencia');
            if (el) { e.preventDefault(); elegir(Number(el.dataset.i)); }
        });
        input.addEventListener('focus', () => input.select());
        input.addEventListener('blur', () => setTimeout(() => { cerrar(); restaurar(); }, 150));
    }

    // ── Etiquetas: nombre de calle en lugar de coordenadas ──────────────────
    function instalarEtiquetas() {
        const original = window._actualizarLabelsMsw;
        if (typeof original !== 'function' || original._v2) return;

        const envuelta = function () {
            original.apply(this, arguments);          // mantiene las etiquetas ocultas y la clase placeholder
            for (const tipo of ['origen', 'destino']) {
                const p = tipo === 'origen' ? puntoOrigen : puntoDestino;
                const input = $(`v2-${tipo}-input`);
                if (!input) continue;
                if (!p) { if (document.activeElement !== input) input.value = ''; continue; }
                if (p._v2nombre) { input.value = p._v2nombre; continue; }
                input.value = 'Buscando dirección…';
                nombreDeCoordenadas(p).then(n => {
                    const actual = tipo === 'origen' ? puntoOrigen : puntoDestino;
                    if (actual !== p) return;              // el punto cambió mientras tanto
                    p._v2nombre = n || 'Punto seleccionado en el mapa';
                    input.value = p._v2nombre;
                    input.title = `${p.lat.toFixed(5)}, ${p.lng.toFixed(5)}`;
                });
            }
        };
        envuelta._v2 = true;
        window._actualizarLabelsMsw = envuelta;
    }

    // ── Resultado de la ruta: color, calle principal y tipo de vía ──────────
    function instalarResultado() {
        const tiempo = $('msw-tiempo-minutos');
        if (!tiempo) return;
        new MutationObserver(() => {
            if (typeof rutaLayer === 'undefined' || !rutaLayer || tiempo.textContent.trim() === '—') return;

            const color = window._vehiculoActual === 'camion' ? COLOR_RUTA_CAMION : COLOR_RUTA;
            rutaLayer.eachLayer(l => {
                if (l.setStyle) l.setStyle({ color, weight: 6, opacity: 0.92, lineCap: 'round', lineJoin: 'round' });
                if (l._path) { l._path.style.stroke = color; l._path.style.strokeWidth = '6px'; l._path.style.strokeOpacity = '0.92'; }
            });

            const gj = rutaLayer.toGeoJSON();
            const feat = gj.type === 'FeatureCollection' ? gj.features[0] : gj;
            const g = feat && feat.geometry;
            const coords = g ? (g.type === 'MultiLineString' ? g.coordinates.flat() : g.coordinates) : null;
            const calle = callePrincipal(coords);
            const nv = $('msw-nombre-via');
            if (nv) {
                nv.textContent = calle || 'varias vías';
                if (nv.previousElementSibling) nv.previousElementSibling.textContent = 'por';
            }
            const tv = $('msw-tipo-via');
            const crudo = tv && tv.textContent.trim();
            if (tv && TIPOS_VIA_ES[crudo]) tv.textContent = TIPOS_VIA_ES[crudo];
        }).observe(tiempo, { childList: true, characterData: true, subtree: true });

        // "Vía secondary" → el prefijo "Vía" sobra cuando el tipo ya va traducido
        const tv = $('msw-tipo-via');
        if (tv && tv.previousSibling && tv.previousSibling.nodeType === 3 && /Vía\s*$/.test(tv.previousSibling.textContent)) {
            tv.previousSibling.textContent = tv.previousSibling.textContent.replace(/Vía\s*$/, '');
        }
    }

    // ── «Limpiar ruta» también vacía los campos ─────────────────────────────
    function instalarLimpiar() {
        const original = window.limpiarRuta;
        if (typeof original !== 'function' || original._v2) return;
        const envuelta = function () {
            const r = original.apply(this, arguments);
            window._actualizarLabelsMsw?.();
            return r;
        };
        envuelta._v2 = true;
        window.limpiarRuta = envuelta;
    }

    // ── Historial con nombres en lugar de coordenadas ───────────────────────
    function instalarHistorial() {
        const original = window.historialRegistrarRuta;
        if (typeof original !== 'function' || original._v2) return;
        const envuelta = function (datos) {
            if (datos && puntoOrigen && puntoOrigen._v2nombre)   datos.origen_label  = puntoOrigen._v2nombre;
            if (datos && puntoDestino && puntoDestino._v2nombre) datos.destino_label = puntoDestino._v2nombre;
            return original.apply(this, arguments);
        };
        envuelta._v2 = true;
        window.historialRegistrarRuta = envuelta;
    }

    function iniciar() {
        crearCampo('origen');
        crearCampo('destino');
        instalarEtiquetas();
        instalarResultado();
        instalarHistorial();
        instalarLimpiar();
        if (typeof window._actualizarLabelsMsw === 'function') window._actualizarLabelsMsw();
        console.info('[v2] Mejoras de interfaz activas');
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', iniciar, { once: true });
    else iniciar();
})();
