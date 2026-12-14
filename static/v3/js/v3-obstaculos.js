/**
 * v3-obstaculos.js — Obstáculos de la v3 (fase 3): privados y capa compartida.
 *
 * Dos listas que no se mezclan nunca:
 *   · privados   → solo en este navegador; para registrados/admin se guardan en
 *                  su sesión del servidor (/api/sesion/*, el mismo registro que
 *                  usa v1) y al volver se ofrece recuperarlos.
 *   · compartidos → tabla obstaculos_compartidos del servidor; se leen con
 *                  GET /api/obstaculos-compartidos y se cambian por socket
 *                  (obs_compartido_crear/mover/eliminar, con confirmación) y
 *                  los cambios de otros llegan en tiempo real. Solo registrados.
 * El mapa y las rutas usan solo la lista activa (la compartida si está abierta).
 *
 * Como en v1: crear con ID opcional y nivel (Amarillo/Naranja/Rojo = 1-3, mismos
 * valores que NIVELES_OBS de route-manager.js), popup con nivel, Mover (el
 * siguiente clic lo recoloca) y Eliminar. Modo Obstáculos (acento naranja):
 * banda, tarjeta «Nueva barrera» y panel «Mis obstáculos» / «Capa compartida».
 *
 * Expone para v3-ruta.js: v3ObstaculosRuta() (obstáculos para la petición),
 * v3InfoObstaculo(id) (nombre, calle, oculto) y el evento 'v3:incidencias'.
 * No carga ni modifica realtime.js, session-persistence.js ni event-manager.js.
 */
(function () {
    'use strict';
    if (typeof map === 'undefined' || typeof L === 'undefined') return;

    const $ = (sel, raiz) => (raiz || document).querySelector(sel);
    const aviso = (t, tipo, ms) => window.v3Aviso?.(t, tipo, ms);
    const escapar = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const pad = n => String(n).padStart(2, '0');

    const RADIO_M = typeof RADIO_OBSTACULO_M === 'number' ? RADIO_OBSTACULO_M : 7;   // el de v1
    const OBSTR = { 1: 0.33, 2: 0.67, 3: 0.99 };          // = NIVELES_OBS (route-manager.js) y _NIVEL_A_OBS (sockets.py)
    const NIV = window.v3Niveles = {
        1: { nombre: 'Precaución', color: '#eab308', efecto: '×1,5 tiempo' },
        2: { nombre: 'Peligro', color: '#ea580c', efecto: '×3 tiempo' },
        3: { nombre: 'Bloqueado', color: '#dc2626', efecto: 'Tramo cortado' },
    };
    const RE_ID = /^[\p{L}\p{N}_-]{1,64}$/u;                // como _RE_OBS_ID de sockets.py
    const ZONA = { latMin: 37.35, latMax: 38.75, lonMin: -2.35, lonMax: -0.65 };   // la de sockets.py
    const CLAVE_COMPARTIDA = 'georuta.v3.compartida';      // distinta de la de v1

    const st = window.v3Obstaculos = {
        privados: [], compartidos: new Map(), compartida: false,
        visible: window.v3Estado?.chips?.obstaculos !== false,
        enModo: false, pendiente: null, mover: null, nivelNuevo: 1,
        restaurarListo: false, rol: (window.v3Sesion || {}).rol || 'invitado',
    };
    let contador = 0;

    const activa = () => (st.compartida ? Array.from(st.compartidos.values()) : st.privados);
    const nivelValido = n => Math.max(1, Math.min(3, Math.round(Number(n)) || 1));
    function nivelDeObstruccion(v) {
        let mejor = 1, dist = Infinity;
        for (const n of [1, 2, 3]) { const d = Math.abs(OBSTR[n] - Number(v)); if (d < dist) { dist = d; mejor = n; } }
        return mejor;
    }
    function esRegistrado() {
        const s = window.v3Sesion || {};
        return !!s.autenticado && !s.invitado && (s.rol === 'registrado' || s.rol === 'admin');
    }
    function etiqueta(o) {
        if (o.obsId) return o.obsId;
        const i = activa().indexOf(o);
        return 'Obstáculo ' + (i >= 0 ? i + 1 : '');
    }
    function fmtFechaHora(iso) {
        if (!iso) return '';
        const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + 'Z');    // el servidor guarda en UTC
        return isNaN(d) ? '' : `${pad(d.getDate())}/${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    }

    // ── Capas ────────────────────────────────────────────────────────────────
    map.createPane('v3ObsTramos');
    map.getPane('v3ObsTramos').style.zIndex = 460;        // sobre las rutas (450): el tramo afectado se ve
    map.getPane('v3ObsTramos').style.pointerEvents = 'none';
    const grupoPriv = L.layerGroup(), grupoComp = L.layerGroup();
    const marcaPendiente = L.marker([0, 0], { interactive: false, keyboard: false, zIndexOffset: 900,
        icon: L.divIcon({ className: 'v3-obs-pendiente', iconSize: [18, 18], iconAnchor: [9, 9], html: '<span></span>' }) });

    function pintarCapas() {
        const activo = st.compartida ? grupoComp : grupoPriv, otro = st.compartida ? grupoPriv : grupoComp;
        if (map.hasLayer(otro)) map.removeLayer(otro);
        if (st.visible && !map.hasLayer(activo)) activo.addTo(map);
        if (!st.visible && map.hasLayer(activo)) map.removeLayer(activo);
    }

    // Vías a menos de `radio` metros: tramos (para pintarlos) y nombres (calle)
    function viasCerca(lat, lon, radio) {
        const geo = window.currentViasGeoJSON, nombres = new Set(), segs = [];
        if (!geo || !Array.isArray(geo.features)) return { nombres: [], segs, hayVias: false };
        const kx = 111320 * Math.cos(lat * Math.PI / 180), ky = 110540;
        const mLat = radio / ky * 1.5, mLon = radio / kx * 1.5;
        function distancia(a, b) {
            const x1 = (a[0] - lon) * kx, y1 = (a[1] - lat) * ky, x2 = (b[0] - lon) * kx, y2 = (b[1] - lat) * ky;
            const dx = x2 - x1, dy = y2 - y1, l2 = dx * dx + dy * dy;
            const t = l2 ? Math.max(0, Math.min(1, -(x1 * dx + y1 * dy) / l2)) : 0;
            return Math.hypot(x1 + t * dx, y1 + t * dy);
        }
        for (const f of geo.features) {
            const g = f && f.geometry;
            if (!g) continue;
            const lineas = g.type === 'LineString' ? [g.coordinates] : (g.type === 'MultiLineString' ? g.coordinates : []);
            let toca = false;
            for (const c of lineas) {
                for (let i = 0; i < c.length - 1; i++) {
                    const a = c[i], b = c[i + 1];
                    if (Math.max(a[1], b[1]) < lat - mLat || Math.min(a[1], b[1]) > lat + mLat ||
                        Math.max(a[0], b[0]) < lon - mLon || Math.min(a[0], b[0]) > lon + mLon) continue;
                    if (distancia(a, b) <= radio) { segs.push([[a[1], a[0]], [b[1], b[0]]]); toca = true; }
                }
            }
            if (toca) {
                const p = f.properties || {}, n = p.name || p.nombre || p.NOMBRE;
                if (n && n !== 'None' && n !== 'nan') nombres.add(String(n));
            }
        }
        return { nombres: Array.from(nombres), segs, hayVias: true };
    }
    function calleDe(v) {
        if (v.nombres.length > 1) return 'Cruce: ' + v.nombres.join(' / ');
        if (v.nombres.length === 1) return v.nombres[0];
        return v.segs.length ? 'Vía sin nombre' : '';
    }

    function icono(nivel) {
        return L.divIcon({ className: 'v3-icono-obs', iconSize: [26, 26], iconAnchor: [13, 13], popupAnchor: [0, -12],
            html: `<span style="background:${NIV[nivel].color}"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M3 9h18v6H3zM7 9l4 6M13 9l4 6"/></svg></span>` });
    }

    function nuevoObs(datos) {
        const o = Object.assign({ uid: datos.bdId != null ? 'c' + datos.bdId : 'p' + (++contador) }, datos);
        o.capa = L.layerGroup();
        dibujarObs(o);
        (o.bdId != null ? grupoComp : grupoPriv).addLayer(o.capa);
        return o;
    }
    function dibujarObs(o) {
        const abierto = o.marca && o.marca.isPopupOpen();
        o.capa.clearLayers();
        const color = NIV[o.nivel].color;
        viasCerca(o.lat, o.lon, RADIO_M).segs.forEach(s => L.polyline(s, {
            pane: 'v3ObsTramos', color, weight: 6, opacity: 0.95, dashArray: '10, 8', interactive: false }).addTo(o.capa));
        L.circle([o.lat, o.lon], { radius: RADIO_M, color, weight: 2, fillColor: color, fillOpacity: 0.2, interactive: false }).addTo(o.capa);
        o.marca = L.marker([o.lat, o.lon], { icon: icono(o.nivel), title: `${etiqueta(o)} · ${NIV[o.nivel].nombre}`, riseOnHover: true }).addTo(o.capa);
        o.marca.bindPopup(() => popup(o), { className: 'v3-popup', autoPanPaddingTopLeft: [20, 80], autoPanPaddingBottomRight: [390, 20], minWidth: 240, maxWidth: 280 });
        if (abierto) setTimeout(() => o.marca.openPopup(), 0);
    }

    // ── Popup (como en v1: nivel, Mover, Eliminar; en la compartida, autor) ──
    function popup(o) {
        const div = document.createElement('div');
        div.className = 'v3-pop';
        const comp = o.bdId != null;
        let autor = '';
        if (comp) {
            autor = `Creado por <b>${escapar(o.autor || '—')}</b>` + (o.creado_en ? ` el ${fmtFechaHora(o.creado_en)}` : '');
            if (o.modificado_por) autor += `<br>Último cambio: <b>${escapar(o.modificado_por)}</b>, ${fmtFechaHora(o.modificado_en)}`;
        }
        div.innerHTML = `
            <div class="v3-pop-cab"><strong>${escapar(etiqueta(o))}</strong><span>${comp ? 'Capa compartida' : 'Privado'}</span></div>
            <div class="v3-pop-calle">${escapar(o.calle || 'Sin vía cercana')}</div>
            <div class="v3-pop-niveles" role="radiogroup" aria-label="Nivel">${[1, 2, 3].map(n =>
                `<button type="button" role="radio" data-nivel="${n}" aria-checked="${n === o.nivel}" style="--c:${NIV[n].color}">${NIV[n].nombre}</button>`).join('')}</div>
            <div class="v3-pop-efecto">${NIV[o.nivel].efecto}</div>
            ${comp ? `<div class="v3-pop-autor">${autor}</div>` : ''}
            <div class="v3-pop-acciones">
                <button type="button" data-accion="mover">Mover</button>
                <button type="button" class="peligro" data-accion="eliminar">Eliminar</button>
            </div>`;
        div.addEventListener('click', e => {
            const b = e.target.closest('button');
            if (!b) return;
            if (b.dataset.nivel) cambiarNivel(o, Number(b.dataset.nivel));
            else if (b.dataset.accion === 'mover') empezarMover(o);
            else if (b.dataset.accion === 'eliminar') eliminar(o);
        });
        return div;
    }

    // ── Socket (capa compartida) ─────────────────────────────────────────────
    function socket() {
        const s = window.v3Socket;
        if (s && !s._v3Obstaculos) {
            s._v3Obstaculos = true;
            s.on('obs_compartido_nuevo', d => { if (st.compartida) recibir(d); });
            s.on('obs_compartido_actualizado', d => { if (st.compartida) recibir(d); });
            s.on('obs_compartido_eliminado', d => { if (st.compartida && d) quitarCompartido(d.id); });
            s.on('connect', () => { if (st.compartida) cargarCompartida(); });   // tras reconectar: estado al día
        }
        return s;
    }
    function emitir(evento, datos) {
        return new Promise(resolver => {
            const s = socket();
            if (!s || !s.connected) {
                resolver({ ok: false, error: 'Sin conexión en tiempo real: ahora no se puede cambiar la capa compartida' });
                return;
            }
            s.timeout(8000).emit(evento, datos, (err, r) => resolver(err
                ? { ok: false, error: 'El servidor no ha respondido. Inténtalo de nuevo.' }
                : (r || { ok: false, error: 'Sin respuesta del servidor' })));
        });
    }
    function datosDeServidor(d) {
        return { bdId: d.id, lat: Number(d.lat), lon: Number(d.lng), nivel: nivelValido(d.nivel), obsId: d.obs_id || null,
            calle: d.portal || '', autor: d.autor || '', creado_en: d.creado_en || null,
            modificado_por: d.modificado_por || null, modificado_en: d.modificado_en || null };
    }
    function recibir(d, silencioso) {
        if (!d || d.id == null) return;
        const datos = datosDeServidor(d), ex = st.compartidos.get(d.id);
        if (ex) {
            const cambio = ex.lat !== datos.lat || ex.lon !== datos.lon || ex.nivel !== datos.nivel || ex.obsId !== datos.obsId;
            Object.assign(ex, datos);
            if (cambio) dibujarObs(ex);
            else if (ex.marca.isPopupOpen()) ex.marca.setPopupContent(popup(ex));
        } else {
            st.compartidos.set(d.id, nuevoObs(datos));
        }
        if (!silencioso) cambiado(false);
    }
    function quitarCompartido(id) {
        const o = st.compartidos.get(id);
        if (!o) return;
        if (st.mover === o) cancelarMover();
        grupoComp.removeLayer(o.capa);
        st.compartidos.delete(id);
        cambiado(false);
    }
    async function cargarCompartida() {
        let r, d;
        try {
            r = await fetch('/api/obstaculos-compartidos', { credentials: 'same-origin' });
            d = await r.json();
        } catch (_) { r = null; }
        if (!r || !r.ok || !d || !Array.isArray(d.obstaculos)) {
            aviso(r && r.status === 401 ? 'La capa compartida es solo para usuarios registrados'
                : 'No se pudo cargar la capa compartida', 'error');
            return false;
        }
        const vistos = new Set(d.obstaculos.map(o => o.id));
        Array.from(st.compartidos.keys()).forEach(id => { if (!vistos.has(id)) { grupoComp.removeLayer(st.compartidos.get(id).capa); st.compartidos.delete(id); } });
        d.obstaculos.forEach(o => recibir(o, true));
        cambiado(false);
        return true;
    }

    async function activarCompartida(on) {
        if (on === st.compartida) return;
        if (on && !esRegistrado()) {
            aviso('Inicia sesión para usar la capa compartida de obstáculos', 'warning', 3500);
            window.v3AbrirAcceso?.('entrar');
            return;
        }
        cancelarTarjeta();
        cancelarMover();
        if (on) {
            st.compartida = true;                 // antes de cargar: los avisos del socket ya cuentan
            if (!(await cargarCompartida())) { st.compartida = false; return; }
        } else {
            st.compartida = false;
            grupoComp.clearLayers();
            st.compartidos.clear();
        }
        try { if (on) localStorage.setItem(CLAVE_COMPARTIDA, '1'); else localStorage.removeItem(CLAVE_COMPARTIDA); } catch (_) { /* sin almacenamiento */ }
        $('#v3-compartida').setAttribute('aria-pressed', String(on));
        if (window.v3Estado) window.v3Estado.compartida = on;
        pintarCapas();
        cambiado(false);
        aviso(on ? `Capa compartida: ${st.compartidos.size} obstáculo(s). Tus obstáculos privados quedan aparte.`
            : 'Capa compartida cerrada: vuelven tus obstáculos privados', 'info', 3200);
    }
    window.v3AlternarCompartida = () => activarCompartida(!st.compartida);

    // ── Operaciones ──────────────────────────────────────────────────────────
    function idEnUso(id, excepto) { return !!id && activa().some(o => o !== excepto && o.obsId === id); }

    async function crear(datos, lote) {
        if (st.compartida) {
            const r = await emitir('obs_compartido_crear', { obs_id: datos.obsId || null, lat: datos.lat, lng: datos.lon,
                nivel: datos.nivel, portal: (datos.calle || '').slice(0, 256) });
            if (!r.ok) { aviso(r.error, 'error', 4000); return false; }
            recibir(r.obstaculo, lote);
            return true;
        }
        st.privados.push(nuevoObs({ lat: datos.lat, lon: datos.lon, nivel: datos.nivel, obsId: datos.obsId || null, calle: datos.calle || '' }));
        if (!lote) cambiado(true);
        return true;
    }

    async function cambiarNivel(o, nivel) {
        nivel = nivelValido(nivel);
        if (o.nivel === nivel) return;
        if (o.bdId != null) {
            const r = await emitir('obs_compartido_mover', { id: o.bdId, lat: o.lat, lng: o.lon, nivel, portal: o.calle || '' });
            if (!r.ok) { aviso(r.error, 'error', 4000); return; }
            recibir(r.obstaculo);
        } else {
            o.nivel = nivel;
            dibujarObs(o);
            cambiado(true);
        }
        aviso(`${etiqueta(o)}: ${NIV[nivel].nombre}`);
    }

    async function moverA(o, lat, lon) {
        const calle = calleDe(viasCerca(lat, lon, RADIO_M));
        if (o.bdId != null) {
            const r = await emitir('obs_compartido_mover', { id: o.bdId, lat, lng: lon, nivel: o.nivel, portal: calle });
            if (!r.ok) { aviso(r.error, 'error', 4000); return; }
            recibir(r.obstaculo);
        } else {
            Object.assign(o, { lat, lon, calle });
            dibujarObs(o);
            cambiado(true);
        }
        aviso(`${etiqueta(o)} movido`, 'info');
    }

    async function eliminar(o) {
        map.closePopup();
        if (st.mover === o) cancelarMover();
        if (o.bdId != null) {
            const r = await emitir('obs_compartido_eliminar', { id: o.bdId });
            if (!r.ok) { aviso(r.error, 'error', 4000); return; }
            quitarCompartido(o.bdId);
        } else {
            const i = st.privados.indexOf(o);
            if (i < 0) return;
            st.privados.splice(i, 1);
            grupoPriv.removeLayer(o.capa);
            cambiado(true);
        }
        aviso(`${etiqueta(o)} eliminado`);
    }

    async function limpiar() {
        const lista = activa();
        if (!lista.length) return;
        const r = await window.v3Confirmar(
            st.compartida ? 'Vaciar la capa compartida' : 'Borrar tus obstáculos',
            st.compartida ? `Se borrarán los ${lista.length} obstáculos de la capa compartida para todos los usuarios.`
                : `Se borrarán tus ${lista.length} obstáculos privados.`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Borrar', tipo: 'peligro' }]);
        if (r !== 'si') return;
        map.closePopup();
        cancelarMover();
        if (st.compartida) {
            const res = await Promise.all(lista.map(o => emitir('obs_compartido_eliminar', { id: o.bdId })));
            res.forEach((x, i) => { if (x.ok) quitarCompartido(lista[i].bdId); });
            const fallos = res.filter(x => !x.ok).length;
            if (fallos) aviso(`No se pudieron borrar ${fallos} obstáculo(s): ${res.find(x => !x.ok).error}`, 'error', 4000);
        } else {
            grupoPriv.clearLayers();
            st.privados = [];
            cambiado(true);
        }
    }

    // Tras cada cambio: lista, rutas (v3-ruta.js recalcula) y sesión privada
    function cambiado(privado) {
        pintarLista();
        document.dispatchEvent(new CustomEvent('v3:incidencias', { detail: { tipo: 'obstaculos' } }));
        if (privado) programarGuardado();
    }

    // ── Mover (como en v1: el siguiente clic en el mapa lo recoloca) ─────────
    function empezarMover(o) {
        cancelarTarjeta();
        st.mover = o;
        map.closePopup();
        map.getContainer().classList.add('v3-cursor-cruz');
        if (st.enModo) pintarBanda();
        else aviso(`Haz clic en el mapa para colocar ${etiqueta(o)} en su nueva posición (Esc para cancelar)`, 'info', 4000);
    }
    function cancelarMover() {
        if (!st.mover) return;
        st.mover = null;
        if (!st.enModo) map.getContainer().classList.remove('v3-cursor-cruz');
        if (st.enModo) pintarBanda();
    }

    // ── Tarjeta «Nueva barrera» ──────────────────────────────────────────────
    const tarjeta = $('#v3-nueva-barrera'), inputId = $('#v3-nb-id'), errorId = $('#v3-nb-error');

    function pintarNiveles(caja, sel, alElegir) {
        caja.innerHTML = [1, 2, 3].map(n => `
            <button type="button" role="radio" class="v3-nivel" data-nivel="${n}" aria-checked="${n === sel}" tabindex="${n === sel ? 0 : -1}" style="--c:${NIV[n].color}">
                <i style="background:${NIV[n].color}"></i><span><strong>${NIV[n].nombre}</strong> · +${n}</span><small>${NIV[n].efecto}</small>
            </button>`).join('');
        const elegir = n => { alElegir(n); pintarNiveles(caja, n, alElegir); caja.querySelector('[aria-checked="true"]').focus(); };
        caja.onclick = e => { const b = e.target.closest('[data-nivel]'); if (b) elegir(Number(b.dataset.nivel)); };
        caja.onkeydown = e => {
            const d = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
            if (!d) return;
            e.preventDefault();
            elegir(((sel - 1 + d + 3) % 3) + 1);
        };
    }
    window.v3PintarNiveles = pintarNiveles;

    function abrirTarjeta(latlng) {
        const v = viasCerca(latlng.lat, latlng.lng, RADIO_M);
        st.pendiente = { lat: latlng.lat, lon: latlng.lng, calle: calleDe(v) };
        marcaPendiente.setLatLng(latlng).addTo(map);
        $('#v3-nb-calle').textContent = st.pendiente.calle;
        $('#v3-nb-aviso').hidden = !(v.hayVias && !v.segs.length);
        $('#v3-nb-titulo').textContent = st.compartida ? 'Nueva barrera compartida' : 'Nueva barrera';
        inputId.value = '';
        errorId.hidden = true;
        pintarNiveles($('#v3-nb-niveles'), st.nivelNuevo, n => { st.nivelNuevo = n; });
        tarjeta.hidden = false;
        posicionarTarjeta();
        inputId.focus();
    }
    function posicionarTarjeta() {
        if (!st.pendiente || tarjeta.hidden) return;
        const p = map.latLngToContainerPoint([st.pendiente.lat, st.pendiente.lon]);
        const tam = map.getSize(), w = tarjeta.offsetWidth, h = tarjeta.offsetHeight;
        let x = p.x + 22, y = p.y - 40;
        if (x + w > tam.x - 8) x = p.x - 22 - w;
        x = Math.max(8, Math.min(x, tam.x - w - 8));
        y = Math.max(8, Math.min(y, tam.y - h - 8));
        tarjeta.style.left = x + 'px';
        tarjeta.style.top = y + 'px';
    }
    map.on('move zoom resize', posicionarTarjeta);
    function cancelarTarjeta() {
        st.pendiente = null;
        tarjeta.hidden = true;
        if (map.hasLayer(marcaPendiente)) map.removeLayer(marcaPendiente);
    }
    async function colocar() {
        if (!st.pendiente) return;
        const id = inputId.value.trim();
        const error = id && !RE_ID.test(id) ? 'El ID solo puede tener letras, números, - y _ (máximo 64).'
            : (idEnUso(id) ? `Ya hay un obstáculo con el ID «${id}» en ${st.compartida ? 'la capa compartida' : 'tus obstáculos'}.` : '');
        if (error) { errorId.textContent = error; errorId.hidden = false; inputId.focus(); return; }
        const btn = $('[data-accion="colocar-barrera"]', tarjeta);
        btn.disabled = true;
        const p = st.pendiente;
        const ok = await crear({ lat: p.lat, lon: p.lon, nivel: st.nivelNuevo, obsId: id || null, calle: p.calle });
        btn.disabled = false;
        if (ok && st.pendiente === p) cancelarTarjeta();
    }
    tarjeta.addEventListener('click', e => {
        const b = e.target.closest('[data-accion]');
        if (!b) return;
        if (b.dataset.accion === 'cancelar-barrera') cancelarTarjeta();
        else if (b.dataset.accion === 'colocar-barrera') colocar();
    });
    tarjeta.addEventListener('keydown', e => {
        if (e.key === 'Enter' && e.target === inputId) { e.preventDefault(); colocar(); }
        if (e.key === 'Escape') { e.stopPropagation(); cancelarTarjeta(); }
    });
    inputId.addEventListener('input', () => { errorId.hidden = true; });
    L.DomEvent.disableClickPropagation(tarjeta);
    L.DomEvent.disableScrollPropagation(tarjeta);

    // ── Modo Obstáculos ──────────────────────────────────────────────────────
    const ICONO_BANDA = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="7" width="20" height="6" rx="1"/><path d="M6 7l4 6M12 7l4 6M5 13v7M19 13v7"/></svg>';
    function pintarBanda() {
        $('#v3-banda-icono').innerHTML = ICONO_BANDA;
        $('#v3-banda-texto').textContent = st.mover
            ? `Haz clic en la nueva posición de ${etiqueta(st.mover)}`
            : (st.compartida ? 'Capa compartida: haz clic en una vía para colocar una barrera'
                : 'Haz clic en una vía para colocar una barrera');
        $('#v3-cerrar-zona').hidden = true;
        $('#v3-banda-modo').hidden = false;
    }
    function entrarModo() {
        st.enModo = true;
        window.v3ActivarChip?.('obstaculos');
        map.getContainer().classList.add('v3-cursor-cruz');
        pintarBanda();
        $('#v3-flot-obs').hidden = false;
        pintarLista();
    }
    function salirModo() {
        st.enModo = false;
        cancelarTarjeta();
        cancelarMover();                          // lo que estaba a medias se descarta
        map.getContainer().classList.remove('v3-cursor-cruz');
        $('#v3-banda-modo').hidden = true;
        $('#v3-flot-obs').hidden = true;
        return true;
    }
    window.v3Modos?.registrar('obstaculos', async () => salirModo());
    document.addEventListener('v3:modo', e => { if (e.detail === 'obstaculos' && !st.enModo) entrarModo(); });
    $('#v3-terminar-modo').addEventListener('click', () => { if (st.enModo) window.v3Modos.salir(); });

    map.on('click', e => {
        if (st.mover) {
            const o = st.mover;
            cancelarMover();
            if (!st.enModo) map.getContainer().classList.remove('v3-cursor-cruz');
            moverA(o, e.latlng.lat, e.latlng.lng);
            return;
        }
        if (st.enModo) abrirTarjeta(e.latlng);
    });
    // v3-ruta.js no fija origen/destino mientras haya un modo o un «Mover» pendiente
    window.v3CapturaClic = () => !!(window.v3Modos && window.v3Modos.actual) || !!st.mover;

    document.addEventListener('keydown', e => {
        if (e.key !== 'Escape') return;
        if (st.pendiente) { cancelarTarjeta(); return; }
        if (st.mover) { cancelarMover(); map.getContainer().classList.toggle('v3-cursor-cruz', st.enModo); return; }
        if (st.enModo && !e.target.closest?.('input, select, textarea')) window.v3Modos.salir();
    });

    // ── Panel «Mis obstáculos» / «Capa compartida» ──────────────────────────
    const panel = $('#v3-flot-obs'), listaEl = $('#v3-flot-obs-lista');
    const SVG_MOVER = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v18M3 12h18M9 6l3-3 3 3M9 18l3 3 3-3M6 9l-3 3 3 3M18 9l3 3-3 3"/></svg>';
    const SVG_BORRAR = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>';
    window.v3SvgMover = SVG_MOVER;
    window.v3SvgBorrar = SVG_BORRAR;

    function pintarLista() {
        const lista = activa();
        $('#v3-flot-obs-titulo').textContent = st.compartida ? 'Capa compartida' : 'Mis obstáculos';
        $('#v3-flot-obs-n').textContent = lista.length;
        panel.dataset.capa = st.compartida ? 'compartida' : 'privada';
        listaEl.innerHTML = lista.length ? lista.map(o => {
            const e = escapar(etiqueta(o));
            return `<div class="v3-flot-fila" data-uid="${o.uid}">
                <button type="button" class="v3-flot-item" data-accion="ver"><i style="background:${NIV[o.nivel].color}"></i>
                    <span><strong>${e}</strong><small>${escapar(o.calle || 'Sin vía cercana')} · ${NIV[o.nivel].nombre}</small></span></button>
                <button type="button" class="v3-flot-ico v3-hov" data-accion="mover" aria-label="Mover ${e}" title="Mover">${SVG_MOVER}</button>
                <button type="button" class="v3-flot-ico peligro v3-hov" data-accion="eliminar" aria-label="Eliminar ${e}" title="Eliminar">${SVG_BORRAR}</button>
            </div>`;
        }).join('') : `<div class="v3-flot-vacio">${st.compartida ? 'La capa compartida está vacía.' : 'Aún no has colocado obstáculos.'} Haz clic en una vía del mapa para colocar una barrera.</div>`;
    }
    function ver(o) {
        window.v3ActivarChip?.('obstaculos');
        map.setView([o.lat, o.lon], Math.max(map.getZoom(), 18));
        setTimeout(() => o.marca.openPopup(), 50);
    }
    listaEl.addEventListener('click', e => {
        const b = e.target.closest('[data-accion]'), fila = e.target.closest('[data-uid]');
        if (!b || !fila) return;
        const o = activa().find(x => x.uid === fila.dataset.uid);
        if (!o) return;
        if (b.dataset.accion === 'ver') ver(o);
        else if (b.dataset.accion === 'mover') empezarMover(o);
        else if (b.dataset.accion === 'eliminar') eliminar(o);
    });
    panel.addEventListener('click', e => {
        const b = e.target.closest('.v3-flot-pie [data-accion]');
        if (!b) return;
        if (b.dataset.accion === 'limpiar-obs') limpiar();
        else if (b.dataset.accion === 'exportar-obs') exportar();
        else if (b.dataset.accion === 'importar-obs') $('#v3-archivo-obs').click();
    });
    L.DomEvent.disableClickPropagation(panel);
    L.DomEvent.disableScrollPropagation(panel);

    // ── Para Cómo llegar (v3-ruta.js) ────────────────────────────────────────
    window.v3ObstaculosRuta = () => activa().map(o => ({
        id: o.uid, lat: o.lat, lon: o.lon, radio: RADIO_M, nivel: o.nivel, obstruccion: OBSTR[o.nivel] }));
    window.v3InfoObstaculo = id => {
        const o = activa().find(x => x.uid === id);
        return o ? { etiqueta: etiqueta(o), calle: o.calle, nivel: o.nivel, nombreNivel: NIV[o.nivel].nombre, oculto: !st.visible, ver: () => ver(o) } : null;
    };

    // ── Chip Obstáculos ──────────────────────────────────────────────────────
    document.addEventListener('v3:chips', e => {
        const v = e.detail.obstaculos !== false;
        if (v === st.visible) return;
        st.visible = v;
        if (!v) { map.closePopup(); cancelarMover(); }
        pintarCapas();
        document.dispatchEvent(new CustomEvent('v3:incidencias', { detail: { tipo: 'visibilidad' } }));
    });

    // ── Sesión privada (registrados): guardar y recuperar ────────────────────
    let tGuardar = null;
    const datosSesion = () => st.privados.map(o => ({ lat: o.lat, lng: o.lon, obstruccion: OBSTR[o.nivel], obsId: o.obsId, portal: o.calle || '' }));
    function programarGuardado() {
        if (!esRegistrado() || !st.restaurarListo) return;
        clearTimeout(tGuardar);
        tGuardar = setTimeout(guardarSesion, 1500);
    }
    async function guardarSesion() {
        tGuardar = null;
        if (!esRegistrado()) return;
        try {
            await fetch('/api/sesion/guardar-obstaculos', { method: 'POST', credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ obstaculos: datosSesion() }) });
        } catch (_) { /* se reintenta con el próximo cambio */ }
    }
    window.addEventListener('pagehide', () => {
        if (!tGuardar || !esRegistrado() || !navigator.sendBeacon) return;
        clearTimeout(tGuardar);
        tGuardar = null;
        navigator.sendBeacon('/api/sesion/guardar-obstaculos',
            new Blob([JSON.stringify({ obstaculos: datosSesion() })], { type: 'application/json' }));
    });

    function enZona(lat, lon) { return lat >= ZONA.latMin && lat <= ZONA.latMax && lon >= ZONA.lonMin && lon <= ZONA.lonMax; }

    async function comprobarRecuperacion() {
        st.restaurarListo = false;
        if (!esRegistrado()) { st.restaurarListo = true; return; }
        let d = null;
        try {
            const r = await fetch('/api/sesion/recuperar-obstaculos', { credentials: 'same-origin' });
            d = r.ok ? await r.json() : null;
        } catch (_) { d = null; }
        const lista = (d && d.pendiente && Array.isArray(d.obstaculos) ? d.obstaculos : [])
            .map(o => ({ lat: Number(o.lat), lon: Number(o.lng ?? o.lon), nivel: nivelDeObstruccion(o.obstruccion ?? 0.33),
                obsId: (o.obsId != null && RE_ID.test(String(o.obsId))) ? String(o.obsId) : null, calle: String(o.portal || '') }))
            .filter(o => isFinite(o.lat) && isFinite(o.lon) && enZona(o.lat, o.lon));
        if (!lista.length) { st.restaurarListo = true; if (st.privados.length) programarGuardado(); return; }
        const r = await window.v3Confirmar('Tus obstáculos guardados',
            `Tienes ${lista.length} obstáculo(s) privado(s) guardado(s) el ${fmtFechaHora(d.guardado_en)}. ¿Quieres recuperarlos?`,
            [{ id: 'descartar', texto: 'Descartar' }, { id: 'restaurar', texto: 'Recuperar', tipo: 'principal' }]);
        if (r === 'descartar') {
            await fetch('/api/sesion/confirmar-recuperado', { method: 'POST', credentials: 'same-origin' }).catch(() => {});
            aviso('Obstáculos guardados descartados');
        } else {                                   // Recuperar (o cerrar el diálogo: no se pierde nada)
            await esperarVias();
            let n = 0;
            for (const o of lista) {
                const repetido = st.privados.some(p => (o.obsId && p.obsId === o.obsId) || (Math.abs(p.lat - o.lat) < 1e-7 && Math.abs(p.lon - o.lon) < 1e-7));
                if (repetido) continue;
                if (!o.calle) o.calle = calleDe(viasCerca(o.lat, o.lon, RADIO_M));
                st.privados.push(nuevoObs(o));
                n++;
            }
            await fetch('/api/sesion/confirmar-recuperado', { method: 'POST', credentials: 'same-origin' }).catch(() => {});
            if (!st.compartida) cambiado(false); else pintarLista();
            aviso(`${n} obstáculo(s) recuperado(s)`, 'info');
        }
        st.restaurarListo = true;
        programarGuardado();
    }

    function esperarVias() {
        return new Promise(resolver => {
            let n = 0;
            const t = setInterval(() => {
                const g = window.currentViasGeoJSON;
                if ((g && g.features && g.features.length) || ++n > 60) { clearInterval(t); resolver(); }
            }, 250);
        });
    }

    // Entrar o salir de la cuenta: el socket reconecta (el servidor toma el rol al conectar)
    document.addEventListener('v3:sesion', async e => {
        const antes = st.rol, ahora = (e.detail && e.detail.rol) || 'invitado';
        st.rol = ahora;
        const s = socket();
        if (s) { s.disconnect(); s.connect(); }
        if (!esRegistrado()) {
            if (st.compartida) await activarCompartida(false);
            if (antes !== 'invitado' && antes !== ahora) {
                // Al cerrar sesión, los obstáculos privados de la cuenta (ya guardados) no se quedan a la vista
                clearTimeout(tGuardar); tGuardar = null;
                grupoPriv.clearLayers();
                st.privados = [];
                cambiado(false);
            }
            st.restaurarListo = true;
        } else if (antes !== ahora) {
            comprobarRecuperacion();
        }
    });

    // ── Exportar e importar (endpoints de v1; registrados y admin) ──────────
    async function descargar(url, cuerpo, nombre) {
        let r;
        try {
            r = await fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo) });
        } catch (_) { aviso('No se puede conectar con el servidor', 'error'); return; }
        if (!r.ok) {
            let d = {};
            try { d = await r.json(); } catch (_) { /* sin JSON */ }
            aviso(d.error || `Error ${r.status} al exportar`, 'error', 4000);
            return;
        }
        const blob = await r.blob();
        const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(r.headers.get('Content-Disposition') || '');
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = m ? decodeURIComponent(m[1]) : nombre;
        document.body.appendChild(a);
        a.click();
        setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    }
    window.v3Descargar = descargar;

    async function exportar() {
        const lista = activa();
        if (!lista.length) { aviso('No hay obstáculos que exportar'); return; }
        const f = await window.v3Confirmar('Exportar obstáculos',
            `${lista.length} obstáculo(s) de ${st.compartida ? 'la capa compartida' : 'tus obstáculos privados'}. Elige el formato:`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'csv', texto: 'CSV' }, { id: 'shp', texto: 'Shapefile (ZIP)' }, { id: 'gpkg', texto: 'GeoPackage', tipo: 'principal' }]);
        if (!f || f === 'no') return;
        if (f === 'csv') {
            await descargar('/api/exportar-obstaculos-csv', { obstaculos: lista.map(o => ({
                id: o.obsId || etiqueta(o), Nombre: etiqueta(o), coord_lat: o.lat, coord_lon: o.lon, Nivel: o.nivel,
                Cruce: (o.calle || '').startsWith('Cruce') ? 'Sí' : 'No', Calles: (o.calle || '').replace(/^Cruce: /, '').replace(/ \/ /g, ';') })) }, 'obstaculos.csv');
        } else {
            await descargar('/api/exportar-obstaculos', { formato: f, obstaculos: lista.map(o => ({
                id: o.obsId || etiqueta(o), lat: o.lat, lon: o.lon, nivel: o.nivel, vias_afectadas: o.calle || '',
                fecha_creacion: o.creado_en || '' })) }, f === 'shp' ? 'obstaculos.zip' : 'obstaculos.gpkg');
        }
    }

    // «Renombrar / Saltar» se pregunta una sola vez por archivo
    function idLibre(base, usados) {
        const raiz = base.slice(0, 58);
        for (let i = 2; ; i++) { const c = `${raiz}-${i}`; if (!usados.has(c)) return c; }
    }
    window.v3IdLibre = idLibre;

    $('#v3-archivo-obs').addEventListener('change', async e => {
        const archivo = e.target.files && e.target.files[0];
        e.target.value = '';
        if (!archivo) return;
        const csv = /\.csv$/i.test(archivo.name);
        const fd = new FormData();
        fd.append('file', archivo);
        let r, d = {};
        try {
            r = await fetch(csv ? '/api/importar-obstaculos-csv' : '/api/importar-obstaculos', { method: 'POST', body: fd, credentials: 'same-origin' });
            d = await r.json();
        } catch (_) { r = null; }
        if (!r || !r.ok || !Array.isArray(d.obstaculos)) { aviso((d && d.error) || 'No se pudo leer el archivo', 'error', 4500); return; }
        const items = d.obstaculos.map(o => ({
            lat: Number(o.lat), lon: Number(o.lon), nivel: nivelValido(o.nivel),
            obsId: o.id != null && RE_ID.test(String(o.id).trim()) ? String(o.id).trim() : null,
            calle: String(o.Calles || o.vias_afectadas || '').replace(/^(None|nan)$/, '') }))
            .filter(o => isFinite(o.lat) && isFinite(o.lon) && enZona(o.lat, o.lon));
        const fuera = d.obstaculos.length - items.length;
        if (!items.length) { aviso('El archivo no tiene obstáculos dentro de la zona de trabajo', 'warning', 4000); return; }
        const usados = new Set(activa().map(o => o.obsId).filter(Boolean));
        const repetidos = new Set(), vistos = new Set();
        items.forEach(o => { if (o.obsId && (usados.has(o.obsId) || vistos.has(o.obsId))) repetidos.add(o); if (o.obsId) vistos.add(o.obsId); });
        let decision = 'renombrar';
        if (repetidos.size) {
            decision = await window.v3Confirmar('IDs repetidos',
                `${repetidos.size} de los ${items.length} obstáculos del archivo tienen un ID que ya existe en ${st.compartida ? 'la capa compartida' : 'tus obstáculos'} (o se repite en el archivo).`,
                [{ id: 'cancelar', texto: 'Cancelar' }, { id: 'saltar', texto: 'Saltar' }, { id: 'renombrar', texto: 'Renombrar', tipo: 'principal' }]);
            if (decision !== 'saltar' && decision !== 'renombrar') return;
        }
        if (st.compartida && !(await window.v3Confirmar('Importar a la capa compartida',
            `Los obstáculos se añadirán a la capa compartida y los verán todos los usuarios registrados.`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Importar', tipo: 'principal' }]) === 'si')) return;
        await esperarVias();
        let creados = 0, saltados = 0, fallos = 0;
        for (const o of items) {
            if (o.obsId && usados.has(o.obsId)) {
                if (decision === 'saltar') { saltados++; continue; }
                o.obsId = idLibre(o.obsId, usados);
            }
            if (o.obsId) usados.add(o.obsId);
            if (!o.calle) o.calle = calleDe(viasCerca(o.lat, o.lon, RADIO_M));
            if (await crear(o, true)) creados++; else fallos++;
        }
        cambiado(!st.compartida);
        const partes = [`${creados} obstáculo(s) importado(s)`];
        if (saltados) partes.push(`${saltados} saltado(s) por ID repetido`);
        if (fuera) partes.push(`${fuera} fuera de la zona`);
        if (fallos) partes.push(`${fallos} con error`);
        if (d.avisos && d.avisos.length) partes.push(`${d.avisos.length} aviso(s) del archivo`);
        aviso(partes.join(' · '), fallos ? 'warning' : 'info', 4500);
    });

    // ── Arranque ─────────────────────────────────────────────────────────────
    function iniciar() {
        socket();
        pintarCapas();
        pintarLista();
        esperarVias().then(() => {
            comprobarRecuperacion();
            let recordada = false;
            try { recordada = localStorage.getItem(CLAVE_COMPARTIDA) === '1'; } catch (_) { /* sin almacenamiento */ }
            if (recordada && esRegistrado()) activarCompartida(true);
        });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', iniciar, { once: true });
    else iniciar();
})();
