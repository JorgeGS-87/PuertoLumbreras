/**
 * v3-ruta.js — Cómo llegar de la v3 (Fase 2).
 *
 * Reutiliza de route-manager.js construirPayloadRuta() (obstáculos, Momento y
 * coeficiente de calendario, igual que v1); route-manager.js no procesa los
 * clics del mapa en la v3 (guarda window._v3) y aquí se gestionan origen y destino.
 *
 * Petición (formato nuevo de /api/calcular-ruta): vehiculo (coche|camion|pie) y
 * emergencia por separado, salida 'YYYY-MM-DDTHH:MM' (hora local Europe/Madrid),
 * alternativas: 2 y detalles: true → respuesta con `rutas` (incidencias e indicaciones).
 *
 * Enlace para compartir: /v3?o=lat,lon&d=lat,lon&v=coche|camion|pie&e=1&eo=vgs
 *   &t=salir|llegar&h=YYYY-MM-DDTHH:MM   (h en hora local de Madrid, sin zona).
 *   eo = opciones de emergencia respetadas: v velocidad, g giros, s sentido.
 *   Los obstáculos privados no viajan en el enlace.
 *
 * Fase 3: los obstáculos (v3ObstaculosRuta, la lista activa: privada o capa
 * compartida) y los eventos (v3EventosRuta) van en la petición; al cambiar
 * cualquiera ('v3:incidencias') la ruta se recalcula sola. Los ocultos con su
 * chip siguen contando y la tarjeta lo indica («incluye N ocultos»).
 *
 * Fase 4: window.v3RutaReloj (leer/fijar la salida; evento 'v3:reloj') une la
 * hora de Cómo llegar con Momento; evento 'v3:ruta' con la ruta calculada (o null)
 * para el historial; window.v3RutaCargar(cfg) repite una ruta del historial.
 *
 * Fase 5: la ruta sigue en el mapa aunque se cierre el panel o se abra otro, y
 * se recalcula ante cualquier cambio (Momento, obstáculos, eventos, capa
 * compartida, calendario, hora) mientras haya origen y destino: nunca queda en
 * el mapa una ruta que no corresponde a las condiciones actuales. La ✕ de
 * Cómo llegar la quita (borra origen y destino) y cierra el panel.
 */
(function () {
    'use strict';
    if (typeof map === 'undefined' || typeof L === 'undefined') return;

    const $ = (sel, raiz) => (raiz || document).querySelector(sel);
    const $$ = (sel, raiz) => Array.from((raiz || document).querySelectorAll(sel));
    const aviso = (t, tipo) => window.v3Aviso?.(t, tipo);
    const escapar = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const pad = n => String(n).padStart(2, '0');
    const DEMORA_RECALCULO_MS = 300;
    const COLOR = { ruta: '#2563eb', emergencia: '#b91c1c', alternativa: '#94a3b8', borde: '#1e3a8a', bordeEmerg: '#7f1d1d' };

    const st = {
        modo: 'coche', emerg: false, opc: { vel: true, giros: true, sentido: true },
        tiempo: 'ahora', hora: '', fecha: '',
        origen: null, destino: null,          // { lat, lon, texto }
        rutas: [], sel: 0, detalle: false, llegada: null,
        ultimaClave: null, foco: null, encuadrado: null,
    };
    window.v3Ruta = st;                       // para depurar y para fases posteriores

    // ── Capas del mapa ───────────────────────────────────────────────────────
    map.createPane('v3Rutas');
    map.getPane('v3Rutas').style.zIndex = 450;   // sobre las vías (400), bajo los marcadores (600)
    const grupo = L.layerGroup().addTo(map);  // rutas + marcadores: siempre en el mapa (la ✕ los quita)
    const capaRutas = L.layerGroup().addTo(grupo);
    let marcaO = null, marcaD = null;

    const iconoOrigen = L.divIcon({ className: 'v3-marca-ruta', iconSize: [18, 18], iconAnchor: [9, 9],
        html: '<svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true"><circle cx="9" cy="9" r="6.5" fill="#fff" stroke="#121417" stroke-width="3"/></svg>' });
    const iconoDestino = L.divIcon({ className: 'v3-marca-ruta', iconSize: [28, 34], iconAnchor: [14, 34],
        html: '<svg width="28" height="34" viewBox="0 0 24 24" fill="#dc2626" aria-hidden="true"><path d="M12 22s-8-7-8-12a8 8 0 0 1 16 0c0 5-8 12-8 12z" stroke="#fff" stroke-width="1"/><circle cx="12" cy="10" r="3" fill="#fff"/></svg>' });

    function panelAbierto() { return window.v3Estado?.panel === 'ruta'; }

    // ── Formatos ─────────────────────────────────────────────────────────────
    function fmtTiempo(min) {
        if (min == null || isNaN(min)) return '—';
        const s = Math.round(min * 60);
        if (s < 60) return s + ' s';
        const m = Math.round(min);
        if (m < 60) return m + ' min';
        return Math.floor(m / 60) + ' h' + (m % 60 ? ' ' + (m % 60) + ' min' : '');
    }
    function fmtSegundos(s) {
        s = Math.round(s || 0);
        if (s < 60) return s + ' s';
        const m = Math.floor(s / 60), r = s % 60;
        return m + ' min' + (r ? ' ' + r + ' s' : '');
    }
    function fmtKm(km) {
        if (km == null || isNaN(km)) return '—';
        return km < 1 ? Math.round(km * 1000) + ' m' : km.toFixed(km < 10 ? 2 : 1).replace('.', ',') + ' km';
    }
    function fmtMetros(m) { return m < 1000 ? Math.round(m) + ' m' : (m / 1000).toFixed(1).replace('.', ',') + ' km'; }
    const fmtHora = d => pad(d.getHours()) + ':' + pad(d.getMinutes());
    const textoFecha = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
    const textoCoord = p => `${p.lat.toFixed(5)}, ${p.lon.toFixed(5)}`;

    // Hora elegida (Salir a las / Llegar a las) como Date local
    function fechaElegida() {
        if (!st.fecha || !st.hora) return null;
        const [a, m, d] = st.fecha.split('-').map(Number), [h, mi] = st.hora.split(':').map(Number);
        const f = new Date(a, m - 1, d, h, mi);
        return isNaN(f) ? null : f;
    }

    // ── Origen y destino ─────────────────────────────────────────────────────
    const inputs = { origen: $('#v3-origen'), destino: $('#v3-destino') };

    function pintarCampo(cual) {
        const p = st[cual];
        if (document.activeElement !== inputs[cual]) inputs[cual].value = p ? p.texto : '';
    }

    async function nombrarPunto(cual, p) {
        try {
            const r = await fetch(`/api/portal-por-coordenadas?lat=${p.lat}&lon=${p.lon}&radio=60`);
            const d = r.ok ? await r.json() : null, res = d && d.resultado;
            if (!res || st[cual] !== p) return;
            const ok = v => v && v !== 'None' && v !== 'nan';
            const via = [res.tipo_vial, res.nombre_via].filter(ok).join(' ').toLowerCase()
                .replace(/(^|[\s(/-])(\p{L})/gu, (m, a, b) => a + b.toUpperCase());
            const num = ok(res.numero) ? String(res.numero).replace(/\.0$/, '') : '';
            if (!via) return;
            p.texto = via + (num ? ', ' + num : '');
            pintarCampo(cual);
        } catch (_) { /* se queda con las coordenadas */ }
    }

    function fijarPunto(cual, lat, lon, texto, opciones = {}) {
        const p = { lat: Number(lat), lon: Number(lon), texto: texto || '' };
        if (!p.texto) p.texto = textoCoord(p);
        st[cual] = p;
        const icono = cual === 'origen' ? iconoOrigen : iconoDestino;
        let marca = cual === 'origen' ? marcaO : marcaD;
        if (!marca) {
            marca = L.marker([p.lat, p.lon], { icon: icono, draggable: true, keyboard: false, zIndexOffset: 500,
                title: cual === 'origen' ? 'Origen (arrastra para moverlo)' : 'Destino (arrastra para moverlo)' });
            marca.on('dragend', () => {
                const ll = marca.getLatLng();
                fijarPunto(cual, ll.lat, ll.lng);
            });
            marca.addTo(grupo);
            if (cual === 'origen') marcaO = marca; else marcaD = marca;
        } else {
            marca.setLatLng([p.lat, p.lon]);
        }
        pintarCampo(cual);
        if (!texto && !opciones.sinNombre) nombrarPunto(cual, p);
        programar();
    }

    function quitarPunto(cual) {
        st[cual] = null;
        const marca = cual === 'origen' ? marcaO : marcaD;
        if (marca) grupo.removeLayer(marca);
        if (cual === 'origen') marcaO = null; else marcaD = null;
        programar();
    }

    $('#v3-invertir').addEventListener('click', () => {
        const o = st.origen, d = st.destino;
        st.origen = null; st.destino = null;
        if (marcaO) { grupo.removeLayer(marcaO); marcaO = null; }
        if (marcaD) { grupo.removeLayer(marcaD); marcaD = null; }
        if (d) fijarPunto('origen', d.lat, d.lon, d.texto); else pintarCampo('origen');
        if (o) fijarPunto('destino', o.lat, o.lon, o.texto); else pintarCampo('destino');
        programar();
    });

    // Clic en el mapa con el panel abierto: rellena el campo con el foco o el primero vacío
    map.on('click', e => {
        if (!panelAbierto() || window.v3CapturaClic?.()) return;     // modo Obstáculos/Eventos o «Mover»
        let cual = st.foco;
        if (!cual) cual = !st.origen ? 'origen' : (!st.destino ? 'destino' : null);
        if (!cual) return;
        st.foco = null;
        inputs[cual].blur();
        fijarPunto(cual, e.latlng.lat, e.latlng.lng);
    });

    // Autocompletado (mismo buscador que la barra superior)
    Object.entries(inputs).forEach(([cual, input]) => {
        const lista = $('#v3-sugerencias-' + cual);
        let items = [], activo = -1, temporizador = null, peticion = 0;
        const cerrar = () => { lista.hidden = true; input.setAttribute('aria-expanded', 'false'); activo = -1; };
        const pintar = () => {
            lista.innerHTML = items.length
                ? items.map((it, i) => `<button type="button" class="v3-resultado" role="option" data-i="${i}" aria-selected="${i === activo}">${escapar(it.titulo)}<small>${escapar(it.detalle)}</small></button>`).join('')
                : '<div class="v3-resultado-vacio">Sin resultados. Prueba con «Calle, número», el nombre de un lugar o haz clic en el mapa.</div>';
            lista.hidden = false;
            input.setAttribute('aria-expanded', 'true');
        };
        const elegir = i => {
            const it = items[i];
            if (!it) return;
            cerrar();
            st.foco = null;
            input.blur();
            fijarPunto(cual, it.lat, it.lon, it.titulo);
        };
        const buscar = async () => {
            const q = input.value.trim(), id = ++peticion;
            if (q.length < 2 || typeof window.v3BuscarLugares !== 'function') { cerrar(); return; }
            const res = await window.v3BuscarLugares(q);
            if (id !== peticion || document.activeElement !== input) return;
            items = res; activo = res.length ? 0 : -1;
            pintar();
        };
        input.addEventListener('focus', () => { st.foco = cual; input.select(); });
        input.addEventListener('input', () => {
            clearTimeout(temporizador);
            if (!input.value.trim() && st[cual]) quitarPunto(cual);
            temporizador = setTimeout(buscar, 220);
        });
        input.addEventListener('keydown', e => {
            if (e.key === 'Enter') { e.preventDefault(); if (!lista.hidden && activo >= 0) elegir(activo); else buscar(); return; }
            if (e.key === 'Escape') { cerrar(); input.blur(); return; }
            if (lista.hidden || !items.length) return;
            if (e.key === 'ArrowDown') { activo = Math.min(items.length - 1, activo + 1); pintar(); e.preventDefault(); }
            if (e.key === 'ArrowUp') { activo = Math.max(0, activo - 1); pintar(); e.preventDefault(); }
        });
        lista.addEventListener('mousedown', e => {
            const el = e.target.closest('[data-i]');
            if (el) { e.preventDefault(); elegir(Number(el.dataset.i)); }
        });
        input.addEventListener('blur', () => {
            setTimeout(() => {
                cerrar();
                pintarCampo(cual);                       // texto del punto fijado (o vacío)
                if (st.foco === cual && document.activeElement !== input) {
                    // se deja un momento para que un clic en el mapa use este campo
                    setTimeout(() => { if (st.foco === cual && document.activeElement !== input) st.foco = null; }, 400);
                }
            }, 150);
        });
    });

    // ── Modo, emergencia, opciones y hora ────────────────────────────────────
    function pintarControles() {
        $$('.v3-modo').forEach(b => b.setAttribute('aria-checked', String(b.dataset.modo === st.modo)));
        const btnE = $('#v3-emerg');
        btnE.hidden = st.modo === 'pie';
        btnE.setAttribute('aria-pressed', String(st.emerg));
        const conOpc = st.emerg && st.modo !== 'pie';
        $('#v3-opciones-btn').hidden = !conOpc;
        if (!conOpc) { $('#v3-opciones').hidden = true; $('#v3-opciones-btn').setAttribute('aria-expanded', 'false'); }
        $$('#v3-opciones [data-opcion]').forEach(c => { c.checked = st.opc[c.dataset.opcion]; });
        $('#v3-tiempo').value = st.tiempo;
        $('#v3-hora').hidden = $('#v3-fecha').hidden = st.tiempo === 'ahora';
        $('#v3-hora').value = st.hora;
        $('#v3-fecha').value = st.fecha;
        aplicarAcento();
    }
    function aplicarAcento() {
        const b = document.body, actual = b.dataset.modo || 'normal';
        if (actual !== 'normal' && actual !== 'emergencia') return;      // otro modo (obstáculos/eventos) manda
        b.dataset.modo = (panelAbierto() && st.emerg && st.modo !== 'pie') ? 'emergencia' : 'normal';
    }

    $$('.v3-modo').forEach(b => b.addEventListener('click', () => {
        if (st.modo === b.dataset.modo) return;
        st.modo = b.dataset.modo;
        pintarControles();
        programar();
    }));
    $('#v3-emerg').addEventListener('click', () => {
        st.emerg = !st.emerg;
        pintarControles();
        programar();
    });
    $('#v3-opciones-btn').addEventListener('click', () => {
        const ab = $('#v3-opciones').hidden;
        $('#v3-opciones').hidden = !ab;
        $('#v3-opciones-btn').setAttribute('aria-expanded', String(ab));
    });
    $$('#v3-opciones [data-opcion]').forEach(c => c.addEventListener('change', () => {
        st.opc[c.dataset.opcion] = c.checked;
        programar();
    }));
    $('#v3-tiempo').addEventListener('change', e => {
        st.tiempo = e.target.value;
        if (st.tiempo !== 'ahora' && (!st.hora || !st.fecha)) {
            const ahora = new Date();
            st.hora = fmtHora(ahora);
            st.fecha = textoFecha(ahora).slice(0, 10);
        }
        pintarControles();
        avisarReloj();
        programar();
    });
    $('#v3-hora').addEventListener('change', e => { st.hora = e.target.value; avisarReloj(); programar(); });
    $('#v3-fecha').addEventListener('change', e => { st.fecha = e.target.value; avisarReloj(); programar(); });

    // ── Reloj único (fase 4): la salida de Cómo llegar es también la hora de Momento ──
    // v3-momento.js lee y cambia la hora con window.v3RutaReloj y escucha 'v3:reloj'.
    function avisarReloj() {
        document.dispatchEvent(new CustomEvent('v3:reloj', { detail: window.v3RutaReloj.leer() }));
    }
    window.v3RutaReloj = {
        // { tiempo: 'ahora'|'salir'|'llegar', fecha, hora, salidaEstimada: Date|null }
        leer: () => ({ tiempo: st.tiempo, fecha: st.fecha, hora: st.hora, salidaEstimada: st.salidaEstimada || null }),
        fijar({ tiempo, fecha, hora }) {
            if (tiempo) st.tiempo = tiempo;
            if (fecha) st.fecha = fecha;
            if (hora) st.hora = hora;
            if (st.tiempo === 'ahora') st.salidaEstimada = null;
            pintarControles();
            avisarReloj();
            programar();
        },
    };

    // ── Cálculo ──────────────────────────────────────────────────────────────
    let temporizador = null, controlador = null, secuencia = 0;

    function programar() {
        clearTimeout(temporizador);
        temporizador = setTimeout(calcular, DEMORA_RECALCULO_MS);
    }

    function payloadPara(fechaSalida) {
        const opciones = { fecha: fechaSalida || new Date(), sinEventoGlobal: true, conIds: true };
        let base;
        try {
            base = typeof construirPayloadRuta === 'function' ? construirPayloadRuta(opciones) : {};
        } catch (err) {
            console.warn('[v3] construirPayloadRuta:', err);
            base = {};
        }
        const emergencia = st.emerg && st.modo !== 'pie';
        const p = Object.assign({}, base, {
            origen: { lat: st.origen.lat, lon: st.origen.lon },
            destino: { lat: st.destino.lat, lon: st.destino.lon },
            vehiculo: st.modo,
            emergencia,
            emerg_velocidad: st.opc.vel,
            emerg_giros: st.opc.giros,
            emerg_sentido: st.opc.sentido,
            modo_tiempo: st.tiempo,
            alternativas: 2,
            detalles: true,
            eventos: (typeof window.v3EventosRuta === 'function' && window.v3EventosRuta()) || [],
        });
        if (typeof window.v3ObstaculosRuta === 'function') p.obstaculos = window.v3ObstaculosRuta();
        delete p.tipo_vehiculo;                    // formato nuevo: vehiculo + emergencia
        delete p.factor_eventos_global;            // v3: eventos por polígono (cada tramo)
        if (fechaSalida) p.salida = textoFecha(fechaSalida);
        return p;
    }

    async function pedir(payload, signal) {
        const r = await fetch('/api/calcular-ruta', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload), signal,
        });
        let d = null;
        try { d = await r.json(); } catch (_) { /* respuesta no JSON */ }
        if (!r.ok || !d || d.error) throw new Error((d && d.error) || `Error ${r.status} al calcular la ruta`);
        if (!Array.isArray(d.rutas) || !d.rutas.length) throw new Error('No se encontró ninguna ruta');
        return d;
    }

    async function calcular() {
        if (!st.origen || !st.destino) {
            if (controlador) controlador.abort();
            st.rutas = []; st.ultimaClave = null; st.llegada = null;
            dibujar(); pintarResultados();
            avisarRuta(null);
            return;
        }
        const llegar = st.tiempo === 'llegar';
        const elegida = st.tiempo === 'ahora' ? null : fechaElegida();
        if (st.tiempo !== 'ahora' && !elegida) { estado('Indica una hora y una fecha válidas.', true); return; }

        // Mismos parámetros que la última ruta calculada → nada que hacer
        const clave = JSON.stringify([payloadPara(llegar ? null : elegida), st.tiempo, st.hora, st.fecha]);
        if (clave === st.ultimaClave && st.rutas.length) return;

        if (controlador) controlador.abort();
        controlador = new AbortController();
        const id = ++secuencia, signal = controlador.signal;
        estado('Calculando ruta…');
        try {
            let datos, salida = elegida;
            if (!llegar) {
                datos = await pedir(payloadPara(elegida), signal);
            } else {
                // Llegar a las L: salida = L − T, iterando (como mucho 3 peticiones)
                datos = await pedir(payloadPara(elegida), signal);
                const t0 = datos.rutas[0].ruta.properties.tiempo_minutos;
                salida = new Date(elegida.getTime() - t0 * 60000);
                datos = await pedir(payloadPara(salida), signal);
                const t1 = datos.rutas[0].ruta.properties.tiempo_minutos;
                if (Math.abs(t1 - t0) > 1) {
                    salida = new Date(elegida.getTime() - t1 * 60000);
                    datos = await pedir(payloadPara(salida), signal);
                }
            }
            if (id !== secuencia) return;
            st.rutas = datos.rutas;
            st.sel = 0;
            st.detalle = false;
            st.llegada = llegar ? elegida : null;
            st.ultimaClave = clave;
            // Encuadrar solo si cambian los puntos: un recálculo por Momento u obstáculos no mueve el mapa
            const puntos = JSON.stringify([st.origen.lat, st.origen.lon, st.destino.lat, st.destino.lon]);
            dibujar(puntos !== st.encuadrado);
            st.encuadrado = puntos;
            pintarResultados();
            // Con «Llegar a las», Momento usa la salida estimada
            const antes = st.salidaEstimada ? st.salidaEstimada.getTime() : null;
            st.salidaEstimada = llegar ? salida : null;
            if ((st.salidaEstimada ? st.salidaEstimada.getTime() : null) !== antes) avisarReloj();
            avisarRuta(st.rutas[0]);
        } catch (err) {
            if (err.name === 'AbortError' || id !== secuencia) return;
            st.rutas = []; st.ultimaClave = null;
            dibujar();
            estado(err.message || 'No se pudo calcular la ruta', true);
            avisarRuta(null);
        }
    }

    // Ruta calculada (o ya no hay ruta): el historial la guarda cuando lleva 3 s estable
    function avisarRuta(r) {
        const detalle = r ? {
            origen: Object.assign({}, st.origen), destino: Object.assign({}, st.destino),
            modo: st.modo, emerg: st.emerg && st.modo !== 'pie', opc: Object.assign({}, st.opc), ruta: r,
        } : null;
        document.dispatchEvent(new CustomEvent('v3:ruta', { detail: detalle }));
    }

    // Repetir una ruta (historial): mismos puntos, vehículo y emergencia; sale ahora
    // (o a la hora de Momento si la simulación está activa) con los obstáculos actuales
    window.v3RutaCargar = function (cfg) {
        if (!cfg || !cfg.origen || !cfg.destino) return;
        st.modo = ['coche', 'camion', 'pie'].includes(cfg.modo) ? cfg.modo : 'coche';
        st.emerg = !!cfg.emerg && st.modo !== 'pie';
        if (cfg.opc) st.opc = { vel: cfg.opc.vel !== false, giros: cfg.opc.giros !== false, sentido: cfg.opc.sentido !== false };
        if (!window.estadoTemporal?.activo) { st.tiempo = 'ahora'; st.salidaEstimada = null; }
        st.origen = null; st.destino = null;
        if (marcaO) { grupo.removeLayer(marcaO); marcaO = null; }
        if (marcaD) { grupo.removeLayer(marcaD); marcaD = null; }
        if (window.v3Estado?.panel !== 'ruta') window.v3AbrirPanel?.('ruta');
        fijarPunto('origen', cfg.origen.lat, cfg.origen.lon, cfg.origen.texto);
        fijarPunto('destino', cfg.destino.lat, cfg.destino.lon, cfg.destino.texto);
        pintarControles();
        avisarReloj();
    };

    // ── Dibujo de las rutas ──────────────────────────────────────────────────
    function dibujar(encuadrar) {
        capaRutas.clearLayers();
        if (!st.rutas.length) return;
        const emerg = st.emerg && st.modo !== 'pie', pie = st.modo === 'pie';
        const coords = r => (r.ruta.geometry.coordinates || []).map(c => [c[1], c[0]]);
        st.rutas.forEach((r, i) => {
            if (i === st.sel) return;
            const linea = L.polyline(coords(r), { pane: 'v3Rutas', color: COLOR.alternativa, weight: 6, opacity: 0.9,
                className: 'v3-ruta-alt', dashArray: pie ? '2 10' : null, lineCap: 'round' });
            linea.on('click', ev => {
                if (window.v3CapturaClic?.()) return;                 // el clic es para colocar algo en el mapa
                L.DomEvent.stop(ev);
                seleccionar(i);
            });
            linea.bindTooltip(`${fmtTiempo(r.ruta.properties.tiempo_minutos)} · ${fmtKm(r.ruta.properties.distancia_km)}`, { sticky: true });
            linea.addTo(capaRutas);
        });
        const r = st.rutas[st.sel];
        if (r) {
            const c = coords(r);
            L.polyline(c, { pane: 'v3Rutas', color: emerg ? COLOR.bordeEmerg : COLOR.borde, weight: 9, opacity: 0.9, interactive: false,
                dashArray: pie ? '2 10' : null, lineCap: 'round' }).addTo(capaRutas);
            L.polyline(c, { pane: 'v3Rutas', color: emerg ? COLOR.emergencia : COLOR.ruta, weight: 6, opacity: 1,
                interactive: false, dashArray: pie ? '2 10' : null, lineCap: 'round' }).addTo(capaRutas);
            (r.segmentos_bloqueados || []).forEach(s => {
                L.polyline([[s.start.lat, s.start.lon], [s.end.lat, s.end.lon]],
                    { pane: 'v3Rutas', color: '#e74c3c', weight: 6, dashArray: '10, 10', interactive: false }).addTo(capaRutas);
            });
            if (encuadrar) {
                const limites = L.featureGroup(capaRutas.getLayers()).getBounds();
                if (limites.isValid()) map.fitBounds(limites, { padding: [60, 60], maxZoom: 18 });
            }
        }
    }

    function seleccionar(i) {
        if (i === st.sel || !st.rutas[i]) return;
        st.sel = i;
        dibujar();
        pintarResultados();
    }

    // ── Panel de resultados ──────────────────────────────────────────────────
    const res = $('#v3-ruta-res');

    function estado(texto, error) {
        res.innerHTML = `<div class="v3-ruta-estado${error ? ' error' : ''}" role="${error ? 'alert' : 'status'}">${escapar(texto)}</div>`;
    }

    function chips(r) {
        const out = [];
        if (r.mas_rapida && st.rutas.length > 1) out.push(['Más rápida', 'ok']);
        const nObs = r.incidencias?.obstaculos?.length || 0, nEv = r.incidencias?.eventos?.length || 0;
        if (nObs) out.push([nObs + (nObs === 1 ? ' obstáculo' : ' obstáculos'), 'obs']);
        if (nEv) out.push([nEv + (nEv === 1 ? ' evento' : ' eventos'), 'ev']);
        const ocultos = ocultosEn(r);
        if (ocultos) out.push([`incluye ${ocultos} ${ocultos === 1 ? 'oculto' : 'ocultos'}`, 'oculto']);
        return out.map(([t, k]) => `<span class="v3-ruta-chip ${k}">${escapar(t)}</span>`).join('');
    }

    // Obstáculos y eventos de la ruta (con penalización) cuyas capas están ocultas con su chip
    const infoObs = id => window.v3InfoObstaculo?.(id) || null;
    const infoEv = id => window.v3InfoEvento?.(id) || null;
    function ocultosEn(r) {
        const inc = r.incidencias || {};
        return (inc.obstaculos || []).filter(o => infoObs(o.id)?.oculto).length +
               (inc.eventos || []).filter(e => infoEv(e.id)?.oculto).length;
    }

    function salidaDe(r) {
        if (!st.llegada) return '';
        return 'Sal a las ' + fmtHora(new Date(st.llegada.getTime() - r.ruta.properties.tiempo_minutos * 60000));
    }

    function pintarResultados() {
        if (!st.origen || !st.destino) {
            estado(!st.origen && !st.destino
                ? 'Elige el punto de partida y el destino: escribe una dirección o haz clic en el mapa.'
                : (!st.origen ? 'Elige el punto de partida.' : 'Elige el destino.'));
            return;
        }
        if (!st.rutas.length) return;
        if (st.detalle) { pintarDetalle(); return; }
        const cab = st.llegada ? `<div class="v3-ruta-llegada">Para llegar a las <strong>${fmtHora(st.llegada)}</strong></div>` : '';
        res.innerHTML = cab + st.rutas.map((r, i) => {
            const p = r.ruta.properties, sel = i === st.sel;
            return `<div class="v3-tarjeta-ruta${sel ? ' sel' : ''}">
                <button type="button" data-ruta="${i}" aria-pressed="${sel}">
                    <div style="flex: 1; min-width: 0">
                        <div class="v3-tarjeta-via">por <strong>${escapar(r.via_principal || 'vías sin nombre')}</strong></div>
                        <div class="v3-tarjeta-chips">${chips(r)}</div>
                    </div>
                    <div class="v3-tarjeta-cifras">
                        <div class="v3-tarjeta-tiempo${r.mas_rapida ? ' rapida' : ''}">${fmtTiempo(p.tiempo_minutos)}</div>
                        <div class="v3-tarjeta-km">${fmtKm(p.distancia_km)}</div>
                        ${st.llegada ? `<div class="v3-tarjeta-sal">${salidaDe(r)}</div>` : ''}
                    </div>
                </button>
                ${sel ? '<button type="button" class="v3-detalles-btn" data-accion="detalles">Detalles</button>' : ''}
            </div>`;
        }).join('');
    }

    function pintarDetalle() {
        const r = st.rutas[st.sel];
        if (!r) { st.detalle = false; pintarResultados(); return; }
        const p = r.ruta.properties, inc = r.incidencias || {}, pen = inc.penalizacion || {};
        const filas = [];
        // Con `ver` (obstáculo o evento que sigue en el mapa) la fila es un botón que lo centra
        const fila = (clase, titulo, lugar, efecto, ver) => filas.push(ver
            ? `<button type="button" class="v3-incid ${clase}" data-incid="${filas.length}"><i></i><div><strong>${escapar(titulo)}</strong>${lugar ? `<span>${escapar(lugar)}</span>` : ''}</div><b>${escapar(efecto)}</b></button>`
            : `<div class="v3-incid ${clase}"><i></i><div><strong>${escapar(titulo)}</strong>${lugar ? `<span>${escapar(lugar)}</span>` : ''}</div><b>${escapar(efecto)}</b></div>`);
        verIncid = [];
        const obs = (o, efecto) => {
            const info = infoObs(o.id);
            const nivel = info ? info.nombreNivel : `nivel ${o.nivel}`;
            verIncid[filas.length] = info && info.ver;
            fila('obs', `Obstáculo · ${nivel}`, [info ? info.etiqueta : (o.id != null ? `ID ${o.id}` : ''), info && info.calle,
                info && info.oculto ? 'oculto' : ''].filter(Boolean).join(' · '), efecto, info && info.ver);
        };
        const ev = (e, efecto) => {
            const info = infoEv(e.id);
            verIncid[filas.length] = info && info.ver;
            fila('ev', 'Evento' + (e.nombre ? ' · ' + e.nombre : ''), info ? [info.nombreNivel, info.cuando, info.oculto ? 'oculto' : ''].filter(Boolean).join(' · ') : '',
                efecto, info && info.ver);
        };
        (inc.obstaculos || []).forEach(o => obs(o, '+' + fmtSegundos(o.extra_s)));
        (inc.eventos || []).forEach(e => ev(e, '+' + fmtSegundos(e.extra_s)));
        (inc.evitados || []).forEach(e => (e.tipo === 'obstaculo' ? obs(e, 'Evitado') : ev(e, 'Evitado')));
        if (pen.anchura_s > 0) fila('otra', 'Vías estrechas para camión', 'Penalización por anchura', '+' + fmtSegundos(pen.anchura_s));
        if (pen.calendario_s > 0) fila('otra', 'Tráfico según el calendario', 'Día y hora de salida', '+' + fmtSegundos(pen.calendario_s));
        const pasos = (r.indicaciones || []).map((t, i) =>
            `<li><span>${i + 1}</span><span>${escapar(t.texto)}</span><span>${t.distancia_m ? fmtMetros(t.distancia_m) : ''}</span></li>`).join('');
        res.innerHTML = `
            <div class="v3-det-cab">
                <button type="button" class="v3-icono-btn v3-hov" data-accion="volver" aria-label="Volver a las rutas">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>
                </button>
                <div style="flex: 1; min-width: 0">
                    <div class="v3-tarjeta-via">por <strong>${escapar(r.via_principal || 'vías sin nombre')}</strong></div>
                    <div class="v3-det-sub">${fmtTiempo(p.tiempo_minutos)} · ${fmtKm(p.distancia_km)}${st.llegada ? ' · ' + salidaDe(r) : ''}</div>
                </div>
            </div>
            <div class="v3-det-titulo">Incidencias</div>
            ${filas.join('') || '<div class="v3-incid-vacio">Sin incidencias en esta ruta.</div>'}
            <div class="v3-det-total"><span>Penalización total</span><strong>${pen.total_s > 0 ? '+' + fmtSegundos(pen.total_s) : '0 s'}</strong></div>
            <div class="v3-det-titulo">Indicaciones</div>
            <ol class="v3-pasos">${pasos}</ol>`;
        res.scrollTop = 0;
    }

    let verIncid = [];
    res.addEventListener('click', e => {
        const b = e.target.closest('button');
        if (!b) return;
        if (b.dataset.incid !== undefined) { verIncid[Number(b.dataset.incid)]?.(); return; }
        if (b.dataset.ruta !== undefined) seleccionar(Number(b.dataset.ruta));
        else if (b.dataset.accion === 'detalles') { st.detalle = true; pintarResultados(); }
        else if (b.dataset.accion === 'volver') { st.detalle = false; pintarResultados(); }
    });

    // ── Compartir ────────────────────────────────────────────────────────────
    function enlace() {
        const f = n => n.toFixed(5);
        const q = [`o=${f(st.origen.lat)},${f(st.origen.lon)}`, `d=${f(st.destino.lat)},${f(st.destino.lon)}`, `v=${st.modo}`];
        if (st.emerg && st.modo !== 'pie') {
            q.push('e=1', 'eo=' + (st.opc.vel ? 'v' : '') + (st.opc.giros ? 'g' : '') + (st.opc.sentido ? 's' : ''));
        }
        const fecha = fechaElegida();
        if (st.tiempo !== 'ahora' && fecha) q.push('t=' + st.tiempo, 'h=' + textoFecha(fecha));
        return location.origin + '/v3?' + q.join('&');
    }

    const dlg = $('#v3-dlg-compartir');
    function pestana(tab) {
        $$('.v3-compartir-tab', dlg).forEach(b => b.setAttribute('aria-selected', String(b.dataset.tab === tab)));
        $$('[data-tabpanel]', dlg).forEach(p => { p.hidden = p.dataset.tabpanel !== tab; });
        if (tab === 'qr') pintarQr();
    }
    function pintarQr() {
        const caja = $('#v3-qr');
        if (typeof qrcode !== 'function') { caja.textContent = 'QR no disponible'; return; }
        try {
            const qr = qrcode(0, 'M');
            qr.addData($('#v3-compartir-url').value);
            qr.make();
            caja.innerHTML = qr.createSvgTag({ cellSize: 4, margin: 2, scalable: true });
        } catch (err) {
            caja.textContent = 'No se pudo generar el código QR';
        }
    }
    function abrirCompartir() {
        if (!st.origen || !st.destino) { aviso('Elige origen y destino para compartir la ruta', 'warning'); return; }
        $('#v3-compartir-url').value = enlace();
        $('#v3-compartir-resumen').textContent = `${st.origen.texto} → ${st.destino.texto}`;
        $('#v3-copiar').textContent = 'Copiar';
        pestana('enlace');
        dlg.hidden = false;
        $('#v3-copiar').focus();
    }
    function cerrarCompartir() { dlg.hidden = true; }
    window.v3CompartirRuta = abrirCompartir;
    $('[data-accion="compartir-ruta"]').addEventListener('click', abrirCompartir);
    $('[data-accion="cerrar-compartir"]').addEventListener('click', cerrarCompartir);
    dlg.addEventListener('click', e => { if (e.target === dlg) cerrarCompartir(); });
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && !dlg.hidden) cerrarCompartir(); });
    $$('.v3-compartir-tab', dlg).forEach(b => b.addEventListener('click', () => pestana(b.dataset.tab)));
    $('#v3-copiar').addEventListener('click', async () => {
        const campo = $('#v3-compartir-url');
        try {
            await navigator.clipboard.writeText(campo.value);
        } catch (_) {
            campo.select();
            try { document.execCommand('copy'); } catch (__) { /* el usuario puede copiarlo a mano */ }
        }
        $('#v3-copiar').textContent = 'Copiado';
    });

    // ── Abrir y cerrar el panel ──────────────────────────────────────────────
    // La ✕ de Cómo llegar quita la ruta (origen, destino y líneas) y cierra el panel
    $('[data-accion="cerrar-ruta"]').addEventListener('click', () => {
        st.origen = null; st.destino = null;
        if (marcaO) { grupo.removeLayer(marcaO); marcaO = null; }
        if (marcaD) { grupo.removeLayer(marcaD); marcaD = null; }
        pintarCampo('origen'); pintarCampo('destino');
        clearTimeout(temporizador);
        calcular();                              // sin puntos: limpia rutas, tarjetas y avisa 'v3:ruta' null
        window.v3AbrirPanel?.(null);
    });
    document.addEventListener('v3:panel', e => {
        if (e.detail === 'ruta') {
            // «Cómo llegar» tras buscar un lugar: ese lugar es el destino
            const lugar = window.v3Estado?.ultimoLugar;
            if (lugar && !st.destino) {
                window.v3Estado.ultimoLugar = null;
                window.v3QuitarMarcaBusqueda?.();
                fijarPunto('destino', lugar.lat, lugar.lon, lugar.titulo);
            }
            pintarControles();
            pintarResultados();
            programar();                         // por si cambiaron obstáculos o eventos con el panel cerrado
            if (!st.origen && !window.v3Modos?.actual) setTimeout(() => inputs.origen.focus(), 0);
        }
        aplicarAcento();
    });

    // ── Obstáculos y eventos (fase 3) ────────────────────────────────────────
    document.addEventListener('v3:incidencias', e => {
        if (e.detail && e.detail.tipo === 'visibilidad') { if (st.rutas.length) pintarResultados(); return; }
        // Con o sin panel: si hay ruta, se rehace (misma petición que la última → no se repite, ultimaClave)
        if (st.origen && st.destino) programar();
    });
    document.addEventListener('v3:modo', aplicarAcento);

    // ── Enlace compartido: /v3?o=…&d=…&v=…&e=…&eo=…&t=…&h=… ───────────────────
    const params = (window.GEORUTA_V3 && window.GEORUTA_V3.params) || {};
    const compartida = params.ruta || {};
    if ((params.ruta_invalidos || []).length) {
        setTimeout(() => aviso('El enlace tiene parámetros no válidos que se han ignorado: ' + params.ruta_invalidos.join(', '), 'warning'), 600);
    }
    if (compartida.o || compartida.d) {
        if (compartida.v) st.modo = compartida.v;
        st.emerg = compartida.e === '1' && st.modo !== 'pie';
        if (compartida.eo !== undefined) {
            st.opc = { vel: compartida.eo.includes('v'), giros: compartida.eo.includes('g'), sentido: compartida.eo.includes('s') };
        }
        if (compartida.t && compartida.t !== 'ahora' && compartida.h) {
            st.tiempo = compartida.t;
            [st.fecha, st.hora] = compartida.h.split('T');
        }
        if (compartida.o) fijarPunto('origen', compartida.o[0], compartida.o[1]);
        if (compartida.d) fijarPunto('destino', compartida.d[0], compartida.d[1]);
        window.v3AbrirPanel?.('ruta');
    }

    pintarControles();
    console.info('[v3] Cómo llegar listo');
})();
