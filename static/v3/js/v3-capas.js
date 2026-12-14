/**
 * v3-capas.js — Panel Capas de la v3 (fase 4).
 *
 * · Filas Vías, Puntos de interés, Obstáculos y Eventos con casilla, recuento y
 *   «Tabla» (/tabla?capa=…). Las casillas de Obstáculos y Eventos son sus chips
 *   (window.v3PonerChip / evento 'v3:chips'): ocultos siguen contando en las rutas.
 * · Categorías de puntos de interés con el color del mapa (mismo cálculo que
 *   layer-manager.js) y leyenda de vías con los colores reales de symbology.js,
 *   agrupados y solo los tipos presentes en la capa cargada.
 * · «Colorear por atributo» (como la leyenda de v1: recolorViasByAttribute).
 * · Admin: Cargar vías (/api/cargar-vias) y Configurar campos (window.camposRuta,
 *   mismas validaciones que route-manager.js).
 * · Registrados y admin: Colocar POI (modo 'poi', /api/añadir-poi) y popups de
 *   los puntos; los añadidos a mano se pueden eliminar (/api/eliminar-poi).
 *
 * Expone window.v3CapasMomento(activo) para que Momento cambie la leyenda.
 */
(function () {
    'use strict';
    if (typeof map === 'undefined' || typeof L === 'undefined') return;

    const $ = (sel, raiz) => (raiz || document).querySelector(sel);
    const $$ = (sel, raiz) => Array.from((raiz || document).querySelectorAll(sel));
    const aviso = (t, tipo) => window.v3Aviso?.(t, tipo);
    const escapar = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    // «CALLE JUAN CARRILLO, 28» → «Calle Juan Carrillo, 28» (solo si viene todo en mayúsculas)
    const MINUSCULAS = new Set(['de', 'del', 'la', 'las', 'los', 'el', 'y']);
    const suavizar = s => (!s || s !== s.toUpperCase() || !/[A-ZÁÉÍÓÚÑ]/.test(s)) ? s
        : s.toLowerCase().replace(/[a-záéíóúñü]+/g, (w, i) => (i > 0 && MINUSCULAS.has(w)) ? w : w[0].toUpperCase() + w.slice(1));
    const valido = v => v !== undefined && v !== null && String(v).trim() !== '' && !['None', 'nan', 'null'].includes(String(v).trim());
    const num = n => Number(n).toLocaleString('es-ES');
    const rol = () => (window.v3Sesion && window.v3Sesion.rol) || 'invitado';
    const esAdmin = () => rol() === 'admin';
    const esRegistrado = () => rol() === 'registrado' || rol() === 'admin';
    const vias = () => (typeof viasLayer !== 'undefined' ? viasLayer : null);

    // ── Visibilidad por rol dentro del panel (el servidor también lo comprueba) ──
    function aplicarRol() {
        $$('#v3-panel [data-solo-admin]').forEach(el => { el.hidden = !esAdmin(); });
        $$('#v3-panel [data-con-registro]').forEach(el => { el.hidden = !esRegistrado(); });
    }
    document.addEventListener('v3:sesion', () => {
        aplicarRol();
        if (!esRegistrado() && window.v3Modos?.actual === 'poi') window.v3Modos.salir();
    });
    aplicarRol();

    // ── Filas de capas ───────────────────────────────────────────────────────
    const fila = c => $(`.v3-capa[data-capa="${c}"]`);
    const ponerN = (c, t) => { const el = fila(c)?.querySelector('[data-n]'); if (el) el.textContent = t; };

    function contar() {
        const gv = window.currentViasGeoJSON, gp = window.currentPuntosGeoJSON;
        ponerN('vias', gv && gv.features ? `${num(gv.features.length)} tramos` : 'Sin cargar');
        ponerN('puntos', gp && gp.features
            ? `${num(gp.features.length)} puntos · ${Object.keys(gp.capas || {}).length} categorías` : 'Sin cargar');
        const o = window.v3Obstaculos;
        if (o) {
            const n = o.compartida ? o.compartidos.size : o.privados.length;
            ponerN('obstaculos', `${n} ${o.compartida ? 'en la capa compartida' : (n === 1 ? 'privado' : 'privados')}`);
        }
        const ev = window.v3EventosEstado;
        if (ev) ponerN('eventos', `${ev.eventos.length} ${ev.eventos.length === 1 ? 'evento' : 'eventos'}`);
    }

    $('#v3-capa-vias').addEventListener('change', e => {
        const capa = vias();
        if (!capa) return;
        if (e.target.checked) capa.addTo(map); else map.removeLayer(capa);
    });
    $('#v3-capa-puntos').addEventListener('change', e => {
        const g = window.puntosLayer;
        if (!g) return;
        if (e.target.checked) g.addTo(map); else map.removeLayer(g);
    });
    $$('[data-chip-capa]').forEach(c => c.addEventListener('change', () => window.v3PonerChip?.(c.dataset.chipCapa, c.checked)));
    function sincronizarChips(chips) {
        $$('[data-chip-capa]').forEach(c => { c.checked = chips[c.dataset.chipCapa] !== false; });
    }
    document.addEventListener('v3:chips', e => sincronizarChips(e.detail || {}));
    sincronizarChips(window.v3Estado?.chips || {});
    document.addEventListener('v3:incidencias', contar);

    // ── Categorías de puntos de interés (mismo color que en el mapa) ─────────
    function coloresPorCapa(capas) {
        // Igual que cargarEnMapa('puntos') de layer-manager.js
        const colores = ['#e74c3c', '#3498db', '#2ecc71', '#f39c12', '#9b59b6', '#1abc9c', '#e67e22', '#34495e'];
        const fijos = (typeof simbologiaPuntos !== 'undefined') ? simbologiaPuntos : {};
        let libre = Object.keys(capas).some(n => fijos[n]) && typeof PUNTOS_COLOR_LIBRE !== 'undefined' ? PUNTOS_COLOR_LIBRE : 0;
        const out = {};
        Object.keys(capas).forEach(n => { out[n] = fijos[n] || colores[libre++ % colores.length]; });
        return out;
    }
    function pintarCategorias() {
        const geo = window.currentPuntosGeoJSON, caja = $('#v3-poi-cats');
        const capas = (geo && geo.capas) || {};
        const colores = coloresPorCapa(capas);
        caja.innerHTML = Object.keys(capas).sort((a, b) => a.localeCompare(b, 'es')).map(n => `
            <div class="v3-poi-cat"><i style="background:${colores[n]}"></i>
                <span>${escapar(n === '_manual' ? 'Añadidos a mano' : n)}</span><small>${num(capas[n].total || 0)}</small></div>`).join('');
    }

    // ── Leyenda de vías: colores reales del mapa (symbology.js) ──────────────
    const GRUPOS = [
        ['Autovía', ['motorway', 'motorway_link']],
        ['Carretera principal', ['trunk', 'trunk_link', 'primary', 'primary_link']],
        ['Carretera secundaria', ['secondary', 'secondary_link']],
        ['Carretera terciaria', ['tertiary', 'tertiary_link']],
        ['Calle', ['residential', 'unclassified', 'road', 'living_street', 'service', 'services']],
        ['En obras', ['construction']],
        ['Peatonal', ['footway', 'pedestrian', 'steps']],
        ['Camino o pista', ['path', 'track']],
        ['Carril bici', ['cycleway']],
    ];
    function muestra(estilo) {
        const grosor = Math.max(2, Math.min(7, estilo.weight * 1.4));
        const guiones = estilo.dashArray ? estilo.dashArray.split(',').map(x => (parseFloat(x) * 1.6).toFixed(1)).join(' ') : '';
        return `<svg width="34" height="12" viewBox="0 0 34 12" aria-hidden="true"><line x1="2" y1="6" x2="32" y2="6" stroke="${estilo.color}" stroke-width="${grosor}"${guiones ? ` stroke-dasharray="${guiones}"` : ' stroke-linecap="round"'}/></svg>`;
    }
    function pintarLeyendaVias() {
        const caja = $('#v3-leyenda-vias');
        const geo = window.currentViasGeoJSON;
        if (!geo || !geo.features || typeof simbologiaVias === 'undefined') { caja.innerHTML = '<div class="v3-sec-nota">Capa de vías sin cargar.</div>'; return; }
        const presentes = new Set(geo.features.map(f => f.properties && f.properties.highway).filter(Boolean));
        const conocidas = new Set(GRUPOS.flatMap(g => g[1]));
        const filas = GRUPOS.filter(([, claves]) => claves.some(k => presentes.has(k))).map(([nombre, claves]) => {
            // Estilo del tipo principal presente del grupo (p. ej. primary antes que primary_link)
            const k = claves.find(x => presentes.has(x) && !x.endsWith('_link')) || claves.find(x => presentes.has(x));
            return [nombre, simbologiaVias[k]];
        });
        if ([...presentes].some(k => !conocidas.has(k))) filas.push(['Otras', simbologiaVias['default']]);
        caja.innerHTML = filas.map(([n, e]) => `<div class="v3-leyenda-fila">${muestra(e)}<span>${escapar(n)}</span></div>`).join('');
    }

    // ── Colorear por atributo (como la leyenda de v1) ────────────────────────
    const selAttr = $('#v3-colorear-attr');
    function opcionesAtributos() {
        const geo = window.currentViasGeoJSON;
        const actual = selAttr.value;
        const cols = new Set();
        (geo && geo.features || []).forEach(f => Object.keys(f.properties || {}).forEach(k => { if (!k.startsWith('_')) cols.add(k); }));
        selAttr.innerHTML = '<option value="">— Elige un atributo —</option>' +
            [...cols].sort((a, b) => a.localeCompare(b, 'es')).map(c => `<option value="${escapar(c)}">${escapar(c)}</option>`).join('');
        if (cols.has(actual)) selAttr.value = actual;
    }
    function colorear(attr) {
        const caja = $('#v3-colorear-leyenda');
        if (typeof recolorViasByAttribute !== 'function') return;
        if (!attr) { recolorViasByAttribute(null); caja.innerHTML = ''; return; }
        try { viasAttrColors = {}; _viasAttrIndex = 0; } catch (_) { /* symbology.js sin esas variables */ }
        const valores = typeof _getUniqueValues === 'function' ? _getUniqueValues(window.currentViasGeoJSON.features, attr) : [];
        recolorViasByAttribute(attr);
        const max = 40;
        caja.innerHTML = valores.slice(0, max).map(v =>
            `<div class="v3-leyenda-fila"><i class="v3-leyenda-color" style="background:${assignColorForVia(v)}"></i><span>${escapar(v)}</span></div>`).join('') +
            (valores.length > max ? `<div class="v3-sec-nota">y ${valores.length - max} valores más</div>` : '');
    }
    selAttr.addEventListener('change', () => colorear(selAttr.value));
    $('[data-accion="restablecer-colores"]').addEventListener('click', () => { selAttr.value = ''; colorear(''); });

    // Momento recolorea las vías: mientras esté activo, su leyenda sustituye a la normal
    window.v3CapasMomento = function (activo) {
        $('#v3-leyenda-momento').hidden = !activo;
        $('#v3-leyenda-vias').hidden = !!activo;
        $('#v3-colorear').hidden = !!activo;
        if (activo) { selAttr.value = ''; $('#v3-colorear-leyenda').innerHTML = ''; }
    };
    (function leyendaMomento() {
        const filas = [['#27ae60', 'Fluido'], ['#f1c40f', 'Moderado (×1,25)'], ['#e67e22', 'Denso (×1,45)'], ['#e74c3c', 'Congestionado (×1,55 o más)']];
        $('#v3-leyenda-momento').insertAdjacentHTML('beforeend', filas.map(([c, t]) =>
            `<div class="v3-leyenda-fila">${muestra({ color: c, weight: 3 })}<span>${t}</span></div>`).join('') +
            '<div class="v3-sec-nota">Las vías sin congestión se atenúan; el grosor crece con el factor.</div>');
    })();

    function pintarTodo() {
        contar();
        pintarCategorias();
        pintarLeyendaVias();
        opcionesAtributos();
    }
    document.addEventListener('v3:panel', e => { if (e.detail === 'capas') pintarTodo(); });
    // Primera carga de las vías (layer-manager.js no avisa): se espera a que estén
    (function esperarVias(n) {
        if (window.currentViasGeoJSON && window.currentViasGeoJSON.features) { pintarTodo(); return; }
        if (n < 240) setTimeout(() => esperarVias(n + 1), 250);
        else contar();
    })(0);

    // ── Cargar vías (admin) ──────────────────────────────────────────────────
    const archivoVias = $('#v3-archivo-vias');
    function pedirArchivoVias() {
        if (!esAdmin()) { aviso('Solo el administrador puede cargar la red de vías', 'warning'); return; }
        archivoVias.value = '';
        archivoVias.click();
    }
    archivoVias.addEventListener('change', async () => {
        const f = archivoVias.files && archivoVias.files[0];
        if (!f) return;
        const r = await window.v3Confirmar('Cargar vías',
            `«${f.name}» sustituirá la red de vías del servidor para todos los usuarios y se reconstruirá el grafo de rutas. ¿Continuar?`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Cargar', tipo: 'principal' }]);
        if (r !== 'si') return;
        const btns = $$('[data-accion="cargar-vias"]');
        btns.forEach(b => { b.disabled = true; b.textContent = 'Cargando…'; });
        aviso('Cargando la red de vías…', 'info');
        try {
            const datos = new FormData();
            datos.append('file', f);
            const resp = await fetch('/api/cargar-vias', { method: 'POST', body: datos, credentials: 'same-origin' });
            let d = {};
            try { d = await resp.json(); } catch (_) { /* sin JSON */ }
            if (!resp.ok || d.error) throw new Error(d.error || (resp.status === 403 ? 'Solo el administrador puede cargar la red de vías' : `Error ${resp.status}`));
            window.camposRutaConfigurados = false;
            await cargarEnMapa('vias');
            if (!$('#v3-capa-vias').checked && vias()) map.removeLayer(vias());
            if (Array.isArray(d.bounds) && d.bounds.length === 4) map.fitBounds([[d.bounds[1], d.bounds[0]], [d.bounds[3], d.bounds[2]]]);
            pintarTodo();
            document.dispatchEvent(new CustomEvent('v3:vias'));
            aviso(d.mensaje || `Red de vías cargada (${num(d.total_vias || 0)} tramos)`, 'info');
        } catch (err) {
            aviso(err.message || 'No se pudo cargar la red de vías', 'error');
        } finally {
            btns.forEach(b => { b.disabled = false; b.textContent = 'Cargar vías'; });
        }
    });

    // ── Configurar campos (admin) ────────────────────────────────────────────
    const dlgCampos = $('#v3-dlg-campos'), formCampos = $('#v3-campos-form');
    function abrirCampos() {
        if (!esAdmin()) { aviso('Solo el administrador puede configurar los campos', 'warning'); return; }
        const geo = window.currentViasGeoJSON;
        if (!geo || !geo.features || !geo.features.length) { aviso('Carga la capa de vías antes de configurar los campos', 'warning'); return; }
        const cols = new Set();
        geo.features.forEach(f => Object.keys(f.properties || {}).forEach(k => cols.add(k)));
        const opciones = '<option value="">(valor por defecto)</option>' +
            [...cols].sort().map(c => `<option value="${escapar(c)}">${escapar(c)}</option>`).join('');
        const actual = window.camposRuta || {};
        ['velocidad', 'carriles', 'tipo'].forEach(c => {
            const sel = formCampos.elements[c];
            sel.innerHTML = opciones;
            sel.value = actual[c] || '';
        });
        $('#v3-campos-error').hidden = true;
        dlgCampos.hidden = false;
        formCampos.elements.velocidad.focus();
    }
    const cerrarCampos = () => { dlgCampos.hidden = true; };
    formCampos.addEventListener('submit', e => {
        e.preventDefault();
        const vel = formCampos.elements.velocidad.value || null, carr = formCampos.elements.carriles.value || null,
            tipo = formCampos.elements.tipo.value || null;
        const muestraF = (window.currentViasGeoJSON?.features || []).slice(0, 20);
        const error = !vel ? 'La velocidad máxima es obligatoria.'
            : !carr ? 'El número de carriles es obligatorio.'
            : (typeof _validarCampoNumerico === 'function' && _validarCampoNumerico(muestraF, vel) && `Velocidad máxima: ${_validarCampoNumerico(muestraF, vel)}`)
            || (typeof _validarCampoNumerico === 'function' && _validarCampoNumerico(muestraF, carr) && `Carriles: ${_validarCampoNumerico(muestraF, carr)}`)
            || (tipo && typeof _validarCampoTexto === 'function' && _validarCampoTexto(muestraF, tipo) && `Tipo de vía: ${_validarCampoTexto(muestraF, tipo)}`)
            || '';
        if (error) { const el = $('#v3-campos-error'); el.textContent = error; el.hidden = false; return; }
        window.camposRuta = { velocidad: vel, carriles: carr, tipo };
        window.camposRutaConfigurados = true;
        window.invalidarPesosCache?.();
        cerrarCampos();
        aviso(`Campos guardados: velocidad → ${vel}, carriles → ${carr}${tipo ? `, tipo → ${tipo}` : ''}`, 'info');
        document.dispatchEvent(new CustomEvent('v3:incidencias', { detail: { tipo: 'campos' } }));
    });
    $$('[data-accion="cerrar-campos"]', dlgCampos).forEach(b => b.addEventListener('click', cerrarCampos));
    dlgCampos.addEventListener('mousedown', e => { if (e.target === dlgCampos) cerrarCampos(); });
    dlgCampos.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); cerrarCampos(); } });

    // ── Colocar POI (registrados y admin, como v1) ───────────────────────────
    const TIPOS_BASE = [      // los de poi-manager.js (v1)
        'Centros Escolares', 'Iglesia / Templo', 'Oficina / Servicio público', 'Restaurantes', 'Farmacia',
        'Gasolinera', 'Monumento', 'Ocio / Entretenimiento', 'Comercio', 'Sanitario / Hospital',
        'Deportivo', 'Transporte', 'Otro',
    ];
    const CLAVE_TIPOS = 'poi_tipos_extra';               // misma clave que v1
    const tiposExtra = () => { try { return JSON.parse(localStorage.getItem(CLAVE_TIPOS) || '[]'); } catch (_) { return []; } };
    function recordarTipo(t) {
        const todos = TIPOS_BASE.concat(tiposExtra());
        if (todos.some(x => x.toLowerCase() === t.toLowerCase())) return;
        try { localStorage.setItem(CLAVE_TIPOS, JSON.stringify(tiposExtra().concat([t]))); } catch (_) { /* sin almacenamiento */ }
    }
    const tarjetaPoi = $('#v3-nuevo-poi'), formPoi = $('#v3-np-form');
    const ICONO_POI = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s-8-7-8-12a8 8 0 0 1 16 0c0 5-8 12-8 12z"/><circle cx="12" cy="10" r="3"/></svg>';
    const marcaPoi = L.circleMarker([0, 0], { radius: 7, color: '#fff', weight: 2, fillColor: '#2563eb', fillOpacity: 1, interactive: false });
    const poi = { enModo: false, pendiente: null, direccion: '', cp: '' };

    function entrarPoi() {
        if (!esRegistrado()) { window.v3Modos.salir(); aviso('Inicia sesión para colocar puntos de interés', 'warning'); window.v3AbrirAcceso?.('entrar'); return; }
        poi.enModo = true;
        map.getContainer().classList.add('v3-cursor-cruz');
        $('#v3-banda-icono').innerHTML = ICONO_POI;
        $('#v3-banda-texto').textContent = 'Haz clic en el mapa para colocar un punto de interés';
        $('#v3-cerrar-zona').hidden = true;
        $('#v3-banda-modo').hidden = false;
        if (!$('#v3-capa-puntos').checked) { $('#v3-capa-puntos').checked = true; window.puntosLayer?.addTo(map); }
    }
    function cancelarPoi() {
        poi.pendiente = null;
        tarjetaPoi.hidden = true;
        if (map.hasLayer(marcaPoi)) map.removeLayer(marcaPoi);
    }
    function salirPoi() {
        poi.enModo = false;
        cancelarPoi();
        map.getContainer().classList.remove('v3-cursor-cruz');
        $('#v3-banda-modo').hidden = true;
        return true;
    }
    window.v3Modos?.registrar('poi', async () => salirPoi());
    document.addEventListener('v3:modo', e => { if (e.detail === 'poi' && !poi.enModo) entrarPoi(); });
    $('#v3-terminar-modo').addEventListener('click', () => { if (poi.enModo) window.v3Modos.salir(); });
    $$('[data-accion="colocar-poi"]').forEach(b => b.addEventListener('click', () => window.v3Modos.alternar('poi')));

    function posicionarPoi() {
        if (!poi.pendiente || tarjetaPoi.hidden) return;
        const p = map.latLngToContainerPoint(poi.pendiente);
        const tam = map.getSize(), w = tarjetaPoi.offsetWidth, h = tarjetaPoi.offsetHeight;
        let x = p.x + 22, y = p.y - 40;
        if (x + w > tam.x - 8) x = p.x - 22 - w;
        tarjetaPoi.style.left = Math.max(8, Math.min(x, tam.x - w - 8)) + 'px';
        tarjetaPoi.style.top = Math.max(8, Math.min(y, tam.y - h - 8)) + 'px';
    }
    map.on('move zoom resize', posicionarPoi);
    map.on('click', e => {
        if (!poi.enModo) return;
        poi.pendiente = e.latlng;
        poi.direccion = ''; poi.cp = '';
        marcaPoi.setLatLng(e.latlng).addTo(map);
        formPoi.reset();
        $('#v3-np-error').hidden = true;
        $('#v3-np-dir').textContent = 'Buscando la dirección…';
        $('#v3-np-tipos').innerHTML = TIPOS_BASE.concat(tiposExtra()).map(t => `<option value="${escapar(t)}"></option>`).join('');
        tarjetaPoi.hidden = false;
        posicionarPoi();
        formPoi.elements.nombre.focus();
        const pedido = e.latlng;
        fetch(`/api/portal-por-coordenadas?lat=${pedido.lat}&lon=${pedido.lng}&radio=100`)
            .then(r => (r.ok ? r.json() : null))
            .then(d => {
                if (poi.pendiente !== pedido) return;
                const res = d && d.resultado;
                const via = res ? [res.tipo_vial, res.nombre_via].filter(valido).join(' ') : '';
                const n = res && valido(res.numero) ? String(res.numero).replace(/\.0$/, '') : '';
                poi.direccion = via ? via.toUpperCase() + (n ? `, ${n}` : '') : `${pedido.lat.toFixed(5)}, ${pedido.lng.toFixed(5)}`;
                poi.cp = res && valido(res.cod_postal) ? String(res.cod_postal).replace(/\.0$/, '') : '';
                $('#v3-np-dir').textContent = via ? poi.direccion.toLowerCase().replace(/(^|[\s(/-])(\p{L})/gu, (m, a, b) => a + b.toUpperCase()) : 'Sin portal cercano';
            })
            .catch(() => { if (poi.pendiente === pedido) $('#v3-np-dir').textContent = ''; });
    });
    formPoi.addEventListener('submit', async e => {
        e.preventDefault();
        if (!poi.pendiente) return;
        const nombre = formPoi.elements.nombre.value.trim(), tipo = formPoi.elements.tipo.value.trim();
        const error = !nombre ? 'El nombre es obligatorio.' : (!tipo ? 'El tipo es obligatorio.' : '');
        const errEl = $('#v3-np-error');
        if (error) { errEl.textContent = error; errEl.hidden = false; (nombre ? formPoi.elements.tipo : formPoi.elements.nombre).focus(); return; }
        const p = poi.pendiente, btn = $('button[type=submit]', formPoi);
        btn.disabled = true;
        try {
            const r = await fetch('/api/añadir-poi', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin',
                body: JSON.stringify({ lat: p.lat, lon: p.lng, nombre, tipo, telefono: formPoi.elements.telefono.value.trim(),
                    direccion: poi.direccion || `${p.lat.toFixed(5)}, ${p.lng.toFixed(5)}`, cp: poi.cp }),
            });
            let d = {};
            try { d = await r.json(); } catch (_) { /* sin JSON */ }
            if (!r.ok || d.error) throw new Error(d.error || (r.status === 401 || r.status === 403 ? 'Inicia sesión para colocar puntos de interés' : `Error ${r.status}`));
            recordarTipo(tipo);
            cancelarPoi();
            await recargarPuntos();
            aviso(`«${nombre}» añadido a los puntos de interés`, 'info');
        } catch (err) {
            errEl.textContent = err.message || 'No se pudo guardar el punto';
            errEl.hidden = false;
        } finally {
            btn.disabled = false;
        }
    });
    tarjetaPoi.addEventListener('click', e => { if (e.target.closest('[data-accion="cancelar-poi"]')) cancelarPoi(); });
    tarjetaPoi.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); cancelarPoi(); } });
    formPoi.addEventListener('input', () => { $('#v3-np-error').hidden = true; });
    L.DomEvent.disableClickPropagation(tarjetaPoi);
    L.DomEvent.disableScrollPropagation(tarjetaPoi);
    document.addEventListener('keydown', e => {
        if (e.key !== 'Escape' || !poi.enModo || window.v3ConfirmarAbierto?.()) return;
        if (poi.pendiente) { cancelarPoi(); return; }
        if (!e.target.closest?.('input, select, textarea')) window.v3Modos.salir();
    });

    async function recargarPuntos() {
        await cargarEnMapa('puntos');
        if (!$('#v3-capa-puntos').checked && window.puntosLayer) map.removeLayer(window.puntosLayer);
        window.v3RefrescarPois?.();
    }

    // ── Popups de los puntos de interés ──────────────────────────────────────
    function datosPunto(p) {
        const primero = (...k) => { for (const c of k) if (valido(p[c])) return String(p[c]); return ''; };
        return {
            nombre: primero('Nombre', 'nombre', 'denLarga', 'name', 'denominacion') || 'Sin nombre',
            tipo: primero('tipo', 'Tipo', 'tipo_centr', 'denCorta', 'amenity') || (p._capa === '_manual' ? 'Añadido a mano' : p._capa || 'Punto de interés'),
            direccion: suavizar(primero('Dirección', 'direccion', 'Direccion', 'DIRECCION', 'domicilio')),
            telefono: primero('Teléfono', 'telefono', 'Telefono', 'TELEFONO'),
        };
    }
    function contenidoPopup(marcador) {
        const f = marcador.feature, p = (f && f.properties) || {};
        const d = datosPunto(p);
        const caja = document.createElement('div');
        caja.className = 'v3-pop v3-pop-poi';
        caja.innerHTML = `<div class="v3-pop-tit">${escapar(d.nombre)}</div>
            <div class="v3-pop-sub">${escapar(d.tipo)}${p._capa && p._capa !== '_manual' && p._capa !== d.tipo ? ` · ${escapar(p._capa)}` : ''}</div>
            ${d.direccion ? `<div class="v3-pop-calle">${escapar(d.direccion)}</div>` : ''}
            ${d.telefono ? `<div class="v3-pop-calle">Tel. ${escapar(d.telefono)}</div>` : ''}`;
        if (p._capa === '_manual' && esRegistrado()) {
            const acc = document.createElement('div');
            acc.className = 'v3-pop-acciones';
            acc.innerHTML = '<button type="button" class="v3-pop-btn peligro">Eliminar</button>';
            acc.firstChild.addEventListener('click', () => eliminarPoi(marcador));
            caja.appendChild(acc);
        }
        return caja;
    }
    async function eliminarPoi(marcador) {
        const f = marcador.feature, p = f.properties || {};
        const r = await window.v3Confirmar('Eliminar punto de interés',
            `¿Eliminar «${datosPunto(p).nombre}»? Lo quita para todos los usuarios.`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Eliminar', tipo: 'peligro' }]);
        if (r !== 'si') return;
        const manuales = (window.currentPuntosGeoJSON?.features || []).filter(x => x.properties && x.properties._capa === '_manual');
        const cuerpo = valido(p.poi_id) ? { poi_id: p.poi_id } : { idx: manuales.indexOf(f) };
        try {
            const resp = await fetch('/api/eliminar-poi', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                credentials: 'same-origin', body: JSON.stringify(cuerpo) });
            let d = {};
            try { d = await resp.json(); } catch (_) { /* sin JSON */ }
            if (!resp.ok || d.error) throw new Error(d.error || `Error ${resp.status}`);
            map.closePopup();
            await recargarPuntos();
            aviso('Punto de interés eliminado', 'info');
        } catch (err) {
            aviso(err.message || 'No se pudo eliminar el punto', 'error');
        }
    }
    function popups() {
        const g = window.puntosLayer;
        if (!g) return;
        g.eachLayer(m => {
            if (m._v3Popup) return;
            m._v3Popup = true;
            m.unbindPopup();
            m.bindPopup(() => contenidoPopup(m), { className: 'v3-popup', maxWidth: 280, autoPanPaddingTopLeft: [20, 80], autoPanPaddingBottomRight: [20, 20] });
            m.on('click', ev => { if (window.v3CapturaClic?.()) { m.closePopup(); map.fire('click', { latlng: ev.latlng }); } });
        });
    }
    document.addEventListener('v3:pois', () => { popups(); pintarTodo(); });

    // ── Menú ☰ (Administración) ──────────────────────────────────────────────
    document.addEventListener('v3:menu', e => {
        if (e.detail === 'cargar-vias') pedirArchivoVias();
        else if (e.detail === 'configurar-campos') abrirCampos();
    });
    $$('[data-accion="cargar-vias"]').forEach(b => b.addEventListener('click', pedirArchivoVias));
    $$('[data-accion="configurar-campos"]').forEach(b => b.addEventListener('click', abrirCampos));

    // ── Cambios guardados en /tabla (fase 6b): vías y POIs del servidor ───────
    async function cambioEnTabla(d) {
        if (!d || !['vias', 'pois'].includes(d.capa) || !['edicion', 'calculo', 'deshacer', 'original'].includes(d.accion)) return;
        const quien = d.autor || 'El administrador';
        try {
            if (d.capa === 'vias') {
                await cargarEnMapa('vias');
                if (!$('#v3-capa-vias').checked && vias()) map.removeLayer(vias());
                pintarTodo();
                document.dispatchEvent(new CustomEvent('v3:vias'));
                aviso(`${quien} ha cambiado la red de vías: las rutas ya usan los datos nuevos`, 'info');
            } else {
                await recargarPuntos();
                aviso(`${quien} ha cambiado los puntos de interés`, 'info');
            }
        } catch (_) { /* se verá al recargar la página */ }
    }
    (function engancharSocket(n) {
        const s = window.v3Socket;
        if (s) { s.on('tabla_capa_actualizada', cambioEnTabla); return; }
        if (n < 120) setTimeout(() => engancharSocket(n + 1), 500);
    })(0);

    console.info('[v3] Capas listo');
})();
