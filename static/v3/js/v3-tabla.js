/**
 * v3-tabla.js — /tabla (fases 6a y 6b): un QGIS reducido; esta parte es la consulta.
 *
 * Datos: /api/tabla/capas (lista según el rol) y /api/tabla/capas/<id> (GeoJSON en
 * EPSG:4258; el id de cada objeto es su fid). Selección: un único conjunto de fids por
 * capa que cambian el clic en el mapa, el clic en la tabla (Ctrl: añadir o quitar;
 * Mayús: rango) y el diálogo Seleccionar (expresión o localización, que resuelve el
 * servidor con /api/tabla/seleccionar). El filtro avanzado usa el mismo endpoint, así
 * que hay un solo intérprete de expresiones (el del servidor). Lo seleccionado se ve en
 * amarillo en el mapa y en la tabla.
 *
 * Exportar: /api/tabla/exportar con alcance Todo / Filtrado / Selección (el proyecto
 * para QGIS con el nombre de archivo que se elija). Compartir: /tabla?capa=…&filtro=…
 * y /v3?capa=…&sel=fid,fid… (hasta 200).
 *
 * La edición, importar y los procesos (solo admin) están en v3-tabla-edicion.js, que
 * se engancha con window.v3Tabla.ganchos (clics en el mapa y en la tabla, clases de
 * las filas y celdas) y usa las funciones de window.v3Tabla.
 */
(function () {
    'use strict';
    if (typeof L === 'undefined') return;

    const $ = (s, r) => (r || document).querySelector(s);
    const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
    const aviso = (t, tipo, ms) => window.v3Aviso?.(t, tipo, ms);
    const escapar = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const fmtNum = n => Number(n).toLocaleString('es-ES');
    const AMARILLO = '#facc15', HALO = '#121417';
    const NIVELES = { 1: '#eab308', 2: '#ea580c', 3: '#dc2626' };          // window.v3Niveles de /v3
    const ALTO_FILA = 26;
    const MAX_SEL_ENLACE = 200;
    const GEOM = { punto: 'Puntos', linea: 'Líneas', poligono: 'Polígonos' };

    const sesion = (window.GEORUTA_V3 && window.GEORUTA_V3.sesion) || {};
    const params = (window.GEORUTA_V3 && window.GEORUTA_V3.params) || {};
    const st = {
        capas: [], datos: {}, visibles: new Set(), activa: null, sel: {},
        herr: 'seleccionar', filtro: { modo: 'todos', expresion: '', fids: null },
        orden: { campo: null, asc: true }, arriba: false, ancla: null,
        filas: [], alcance: 'filtrado',
    };
    // Los rellena v3-tabla-edicion.js (modo edición del admin)
    const ganchos = {};

    // ── Peticiones ───────────────────────────────────────────────────────────
    async function pedir(url, cuerpo) {
        let r, d = {};
        try {
            r = await fetch(url, cuerpo === undefined ? { credentials: 'same-origin' }
                : { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo) });
            d = await r.json().catch(() => ({}));
        } catch (_) { return { ok: false, error: 'Sin conexión con el servidor' }; }
        if (!r.ok) return Object.assign({ ok: false }, d, { error: d.error || `Error ${r.status}`, estado: r.status });
        return Object.assign({ ok: true }, d);
    }

    // ── Mapa ─────────────────────────────────────────────────────────────────
    const map = L.map('v3-tb-mapa', { zoomControl: false, boxZoom: false, preferCanvas: true })
        .setView([37.5615, -1.8100], 14);
    L.control.zoom({ position: 'topright', zoomInTitle: 'Acercar', zoomOutTitle: 'Alejar' }).addTo(map);
    L.control.scale({ imperial: false, position: 'bottomleft' }).addTo(map);
    const lienzo = L.canvas({ tolerance: 6 });
    map.createPane('tbSel').style.zIndex = 450;
    const svgSel = L.svg({ pane: 'tbSel' });
    const grupoSel = L.layerGroup().addTo(map);

    const BASES = {
        osm: L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
            { attribution: '© OpenStreetMap contributors', maxZoom: 19 }),
        pnoa: L.tileLayer('https://www.ign.es/wmts/pnoa-ma?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0' +
            '&LAYER=OI.OrthoimageCoverage&STYLE=default&TILEMATRIXSET=GoogleMapsCompatible' +
            '&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&FORMAT=image/jpeg',
            { attribution: '© Instituto Geográfico Nacional de España', maxZoom: 19 }),
        ninguno: null,
    };
    let baseActual = null;
    function ponerBase(clave) {
        if (baseActual) map.removeLayer(baseActual);
        baseActual = BASES[clave] || null;
        if (baseActual) baseActual.addTo(map);
        $$('[data-base]').forEach(b => b.setAttribute('aria-checked', String(b.dataset.base === clave)));
        try { localStorage.setItem('georuta.v3.tabla.base', clave); } catch (_) { /* sin almacenamiento */ }
    }
    let baseGuardada = 'osm';
    try { baseGuardada = localStorage.getItem('georuta.v3.tabla.base') || 'osm'; } catch (_) { /* sin almacenamiento */ }
    ponerBase(baseGuardada in BASES ? baseGuardada : 'osm');

    // ── Estilos ──────────────────────────────────────────────────────────────
    const coloresPoi = {};
    let siguienteLibre = typeof PUNTOS_COLOR_LIBRE === 'number' ? PUNTOS_COLOR_LIBRE : 5;
    function colorPoi(tipo) {
        const t = tipo == null ? '' : String(tipo);
        if (typeof simbologiaPuntos !== 'undefined' && simbologiaPuntos[t]) return simbologiaPuntos[t];
        if (!coloresPoi[t]) {
            const paleta = typeof puntosAttrPalette !== 'undefined' ? puntosAttrPalette : ['#2563eb'];
            coloresPoi[t] = paleta[siguienteLibre++ % paleta.length];
        }
        return coloresPoi[t];
    }
    // Estilo QML importado, en lo que entiende el mapa: un color, por categorías o por rangos
    function colorWeb(capaId, p) {
        const info = st.capas.find(c => c.id === capaId), e = info && info.estilo_web;
        if (!e) return null;
        if (e.tipo === 'unico') return e.color || null;
        const v = p[e.campo];
        if (e.tipo === 'categorias') return (v !== null && v !== undefined && e.colores[String(v)]) || e.otro || null;
        if (e.tipo === 'rangos') {
            const r = (e.rangos || []).find(x => Number(v) >= x[0] && Number(v) <= x[1]);
            return r ? r[2] : null;
        }
        return null;
    }
    function estilo(capaId, f) {
        const p = f.properties;
        const web = colorWeb(capaId, p);
        if (web) {
            const g = (st.capas.find(c => c.id === capaId) || {}).geom;
            return g === 'poligono' ? { color: web, weight: 2, fillColor: web, fillOpacity: 0.2, renderer: lienzo }
                : { color: web, weight: 2.2, renderer: lienzo };
        }
        if (capaId === 'vias') {
            const e = typeof obtenerEstiloVia === 'function' ? obtenerEstiloVia(f) : { color: '#64748b', weight: 2 };
            return Object.assign({}, e, { weight: Math.max(e.weight || 1, 1.4), renderer: lienzo });
        }
        if (capaId === 'eventos') {
            const c = NIVELES[p.nivel_val] || '#15803d';
            return { color: c, weight: 2, opacity: 0.9, fillColor: c, fillOpacity: 0.18, renderer: lienzo };
        }
        const info = st.capas.find(c => c.id === capaId);
        if (info && info.geom === 'linea') return { color: info.color, weight: 2, renderer: lienzo };
        if (info && info.geom === 'poligono') return { color: info.color, weight: 2, fillOpacity: 0.15, renderer: lienzo };
        return { color: info ? info.color : '#2563eb', weight: 2, renderer: lienzo };
    }
    function colorPunto(capaId, p) {
        const web = colorWeb(capaId, p);
        if (web) return web;
        if (capaId === 'pois') return colorPoi(p.tipo);
        if (capaId === 'obstaculos' || capaId === 'mis_obstaculos') return NIVELES[p.nivel_val] || '#ea580c';
        const info = st.capas.find(c => c.id === capaId);
        return info ? info.color : '#2563eb';
    }

    function construirCapa(capaId, features) {
        const porFid = new Map();
        const capa = L.geoJSON({ type: 'FeatureCollection', features }, {
            style: f => estilo(capaId, f),
            pointToLayer: (f, latlng) => L.circleMarker(latlng, {
                renderer: lienzo, radius: capaId === 'pois' ? 6 : 7, color: '#ffffff', weight: 1.5,
                fillColor: colorPunto(capaId, f.properties), fillOpacity: 1 }),
            onEachFeature: (f, capaF) => {
                porFid.set(f.id, { f, capa: capaF });
                capaF.on('click', e => alClicObjeto(capaId, f.id, e));
            },
        });
        return { features, porFid, capa };
    }

    // Las capas se apilan siempre en el mismo orden (polígonos, líneas, puntos)
    function ordenPintado(id) {
        const g = (st.capas.find(c => c.id === id) || {}).geom;
        return g === 'poligono' ? 0 : g === 'linea' ? 1 : 2;
    }
    function repintarCapas() {
        const ids = st.capas.map(c => c.id).filter(id => st.datos[id]);
        ids.forEach(id => { if (map.hasLayer(st.datos[id].capa)) map.removeLayer(st.datos[id].capa); });
        ids.filter(id => st.visibles.has(id))
            .sort((a, b) => ordenPintado(a) - ordenPintado(b))
            .forEach(id => st.datos[id].capa.addTo(map));
    }

    async function cargarDatos(capaId, forzar) {
        if (st.datos[capaId] && !forzar) return st.datos[capaId];
        const r = await pedir(`/api/tabla/capas/${encodeURIComponent(capaId)}`);
        if (!r.ok) { aviso(r.error || 'No se pudo cargar la capa', 'error', 4500); return null; }
        if (st.datos[capaId]) map.removeLayer(st.datos[capaId].capa);
        const info = st.capas.find(c => c.id === capaId);
        if (info && r.capa) Object.assign(info, r.capa);           // antes de pintar: estilo, versión…
        st.datos[capaId] = construirCapa(capaId, r.features || []);
        const vivos = new Set(st.datos[capaId].porFid.keys());
        st.sel[capaId] = new Set([...(st.sel[capaId] || [])].filter(f => vivos.has(f)));
        repintarCapas();
        pintarPanelCapas();
        return st.datos[capaId];
    }

    // ── Panel de capas ───────────────────────────────────────────────────────
    const ORIGEN = { importada: 'importada', proceso: 'resultado de un proceso', nueva: 'capa nueva' };
    function tituloCapa(c) {
        const partes = [`${GEOM[c.geom] || ''} · ${c.src}`, `origen: ${c.src_archivo}`];
        if (c.tipo === 'usuario') partes.push(`${ORIGEN[c.origen] || 'capa de usuario'} por ${c.autor || '—'}${c.solo_registrados ? ' · solo registrados' : ''}`);
        if (c.modificado_por) partes.push(`último cambio: ${c.modificado_por} (${String(c.modificado_en || '').slice(0, 16).replace('T', ' ')})`);
        partes.push(c.editable ? 'editable (administrador)' : 'solo lectura');
        return partes.join(' · ');
    }
    function pintarPanelCapas() {
        $('#v3-tb-capas').innerHTML = st.capas.map(c => `
            <div class="v3-tb-capa${c.id === st.activa ? ' activa' : ''}${c.tipo === 'usuario' ? ' usuario' : ''}" data-capa="${c.id}" title="${escapar(tituloCapa(c))}">
                <input type="checkbox" ${st.visibles.has(c.id) ? 'checked' : ''} aria-label="Mostrar ${escapar(c.nombre)}">
                <span class="v3-tb-capa-color ${c.geom}" style="--c:${c.color}"></span>
                <button type="button" class="v3-tb-capa-nombre">${escapar(c.nombre)}</button>
                ${ganchos.marcaCapa ? ganchos.marcaCapa(c) : ''}
                <span class="v3-tb-capa-n">${fmtNum(c.n)}</span>
            </div>`).join('') || '<div class="v3-tb-cargando">No hay capas disponibles.</div>';
        const info = capaActiva();
        $('#v3-tb-capa-activa').textContent = info ? info.nombre : '—';
        $('#v3-tb-capa-src').textContent = info ? ` · ${info.src}` : '';
        if (ganchos.controles) ganchos.controles();
    }
    $('#v3-tb-capas').addEventListener('click', e => {
        const fila = e.target.closest('[data-capa]');
        if (!fila) return;
        const id = fila.dataset.capa;
        if (e.target.matches('input[type="checkbox"]')) {
            if (e.target.checked) { st.visibles.add(id); cargarDatos(id).then(repintarCapas); }
            else { st.visibles.delete(id); repintarCapas(); }
            return;
        }
        if (e.target.closest('.v3-tb-capa-nombre')) activar(id);
    });

    const capaActiva = () => st.capas.find(c => c.id === st.activa) || null;
    const selActiva = () => st.sel[st.activa] || (st.sel[st.activa] = new Set());

    async function activar(capaId, { mantenerFiltro } = {}) {
        if (!st.capas.some(c => c.id === capaId)) return false;
        if (st.activa !== capaId) {
            st.activa = capaId;
            st.orden = { campo: null, asc: true };
            st.ancla = null;
            if (!mantenerFiltro) ponerFiltro('todos');
        }
        if (!st.visibles.has(capaId)) st.visibles.add(capaId);
        pintarPanelCapas();
        const d = await cargarDatos(capaId);
        if (!d) return false;
        $('#v3-tb-tabla-capa').textContent = capaActiva().nombre;
        pintarCabecera();
        recalcularFilas();
        pintarSeleccion();
        return true;
    }

    // ── Selección ────────────────────────────────────────────────────────────
    function ponerSeleccion(capaId, fids) {
        st.sel[capaId] = new Set(fids);
        if (capaId === st.activa) { recalcularFilas(); }
        pintarSeleccion();
    }
    function pintarSeleccion() {
        grupoSel.clearLayers();
        const d = st.datos[st.activa];
        if (d && st.visibles.has(st.activa)) {
            const elegidos = [...selActiva()].map(f => d.porFid.get(f)).filter(Boolean).map(x => x.f);
            if (elegidos.length) {
                const comun = { renderer: svgSel, interactive: true };
                L.geoJSON(elegidos, {
                    style: f => (f.geometry && f.geometry.type.includes('Polygon')
                        ? Object.assign({ color: HALO, weight: 4, fillColor: AMARILLO, fillOpacity: 0.45 }, comun)
                        : Object.assign({ color: HALO, weight: 9, opacity: 0.85 }, comun)),
                    pointToLayer: (f, ll) => L.circleMarker(ll, Object.assign({ radius: 8, color: HALO, weight: 3, fillColor: AMARILLO, fillOpacity: 1 }, comun)),
                    onEachFeature: (f, c) => c.on('click', e => alClicObjeto(st.activa, f.id, e)),
                }).addTo(grupoSel);
                L.geoJSON(elegidos.filter(f => f.geometry && /LineString/.test(f.geometry.type)), {
                    style: () => Object.assign({ color: AMARILLO, weight: 5 }, comun),
                    onEachFeature: (f, c) => c.on('click', e => alClicObjeto(st.activa, f.id, e)),
                }).addTo(grupoSel);
            }
        }
        pintarTabla();
        pintarCuenta();
        actualizarEnlaces();
        if (ganchos.controles) ganchos.controles();
    }

    function alClicObjeto(capaId, fid, e) {
        if (ganchos.clicObjeto && ganchos.clicObjeto(capaId, fid, e)) { L.DomEvent.stopPropagation(e); return; }
        if (st.herr === 'identificar') {
            L.DomEvent.stopPropagation(e);
            identificar(capaId, fid, e.latlng);
            return;
        }
        if (st.herr !== 'seleccionar') return;          // desplazar / acercar / alejar: lo trata el mapa
        L.DomEvent.stopPropagation(e);
        const mod = e.originalEvent && (e.originalEvent.ctrlKey || e.originalEvent.metaKey || e.originalEvent.shiftKey);
        const aplicar = () => {
            const s = new Set(mod ? selActiva() : []);
            if (mod && s.has(fid)) s.delete(fid); else s.add(fid);
            st.ancla = fid;
            ponerSeleccion(capaId, s);
            irAFila(fid);
        };
        if (capaId !== st.activa) activar(capaId).then(ok => { if (ok) aplicar(); });
        else aplicar();
    }
    map.on('click', e => {
        if (ganchos.clicMapa && ganchos.clicMapa(e)) return;
        if (st.herr === 'acercar') map.setZoomAround(e.latlng, map.getZoom() + 1);
        else if (st.herr === 'alejar') map.setZoomAround(e.latlng, map.getZoom() - 1);
        else if (st.herr === 'seleccionar' && selActiva().size && !(e.originalEvent && (e.originalEvent.ctrlKey || e.originalEvent.metaKey))) ponerSeleccion(st.activa, []);
    });

    function identificar(capaId, fid, latlng) {
        const d = st.datos[capaId], x = d && d.porFid.get(fid);
        if (!x) return;
        const info = st.capas.find(c => c.id === capaId);
        const filas = Object.entries(x.f.properties).map(([k, v]) =>
            `<tr><th>${escapar(k)}</th><td>${v === null || v === undefined ? '<i>NULL</i>' : escapar(v)}</td></tr>`).join('');
        L.popup({ className: 'v3-tb-popup', maxWidth: 360, minWidth: 220 }).setLatLng(latlng)
            .setContent(`<strong>${escapar(info ? info.nombre : capaId)} · fid ${escapar(fid)}</strong><table>${filas}</table>`).openOn(map);
    }

    function invertir() {
        const d = st.datos[st.activa];
        if (!d) return;
        const s = selActiva();
        ponerSeleccion(st.activa, [...d.porFid.keys()].filter(f => !s.has(f)));
    }
    function limitesDe(fids) {
        const d = st.datos[st.activa];
        let b = null;
        fids.forEach(f => {
            const x = d && d.porFid.get(f);
            if (!x) return;
            const lb = x.capa.getBounds ? x.capa.getBounds() : L.latLngBounds([x.capa.getLatLng(), x.capa.getLatLng()]);
            b = b ? b.extend(lb) : L.latLngBounds(lb.getSouthWest(), lb.getNorthEast());
        });
        return b;
    }
    function encuadrar(b) {
        if (!b || !b.isValid()) return false;
        map.fitBounds(b, { padding: [40, 40], maxZoom: 18 });
        return true;
    }
    function zoomCapa() {
        const d = st.datos[st.activa];
        if (!d || !encuadrar(limitesDe([...d.porFid.keys()]))) aviso('La capa no tiene objetos');
    }
    function zoomSeleccion() {
        if (!selActiva().size) { aviso('No hay objetos seleccionados'); return; }
        encuadrar(limitesDe([...selActiva()]));
    }

    // ── Filtro de la tabla ───────────────────────────────────────────────────
    function ponerFiltro(modo) {
        st.filtro.modo = modo;
        if (modo !== 'exp') st.filtro.fids = null;
        $('#v3-tb-filtro').value = modo;
        $('#v3-tb-filtro-exp').hidden = modo !== 'exp';
        $('#v3-tb-filtro-error').hidden = true;
    }
    $('#v3-tb-filtro').addEventListener('change', e => {
        ponerFiltro(e.target.value);
        if (e.target.value === 'exp') {
            $('#v3-tb-filtro-texto').focus();
            if (st.filtro.expresion) aplicarFiltroExp(st.filtro.expresion);
        } else recalcularFilas();
    });
    $('#v3-tb-filtro-exp').addEventListener('submit', e => {
        e.preventDefault();
        aplicarFiltroExp($('#v3-tb-filtro-texto').value.trim());
    });
    async function aplicarFiltroExp(texto) {
        const err = $('#v3-tb-filtro-error');
        err.hidden = true;
        if (!texto) { st.filtro.fids = null; st.filtro.expresion = ''; recalcularFilas(); return false; }
        const r = await pedir('/api/tabla/seleccionar', { capa: st.activa, tipo: 'expresion', expresion: texto, modo: 'nueva' });
        if (!r.ok) {
            err.textContent = r.error + (r.posicion != null ? ` (posición ${r.posicion + 1})` : '');
            err.hidden = false;
            const inp = $('#v3-tb-filtro-texto');
            if (r.posicion != null) { inp.focus(); inp.setSelectionRange(r.posicion, Math.min(inp.value.length, r.posicion + 1)); }
            return false;
        }
        st.filtro.expresion = texto;
        st.filtro.fids = new Set(r.fids);
        recalcularFilas();
        return true;
    }
    map.on('moveend', () => { if (st.filtro.modo === 'vis') recalcularFilas(); });

    function visibleEnMapa(x, limites) {
        if (x.capa.getLatLng) return limites.contains(x.capa.getLatLng());
        return limites.intersects(x.capa.getBounds());
    }

    // ── Tabla (con filas virtuales) ──────────────────────────────────────────
    const rejilla = $('#v3-tb-rejilla'), tbody = $('#v3-tb-tbody');
    function columnas() {
        const info = capaActiva();
        return info ? info.campos.map(c => c.nombre) : [];
    }
    function pintarCabecera() {
        const info = capaActiva();
        $('#v3-tb-thead').innerHTML = '<tr>' + columnas().map(c => {
            const tipo = (info.campos.find(x => x.nombre === c) || {}).tipo;
            const flecha = st.orden.campo === c ? (st.orden.asc ? ' ▲' : ' ▼') : '';
            return `<th scope="col" data-campo="${escapar(c)}" class="${tipo === 'entero' || tipo === 'decimal' ? 'num' : ''}" aria-sort="${st.orden.campo === c ? (st.orden.asc ? 'ascending' : 'descending') : 'none'}" title="${escapar(`${c} (${tipo})`)}">${escapar(c)}${flecha}</th>`;
        }).join('') + '</tr>';
    }
    $('#v3-tb-thead').addEventListener('click', e => {
        const th = e.target.closest('th[data-campo]');
        if (!th) return;
        const c = th.dataset.campo;
        if (st.orden.campo !== c) st.orden = { campo: c, asc: true };
        else if (st.orden.asc) st.orden.asc = false;
        else st.orden = { campo: null, asc: true };
        pintarCabecera();
        recalcularFilas();
    });

    function comparar(a, b) {
        const nulo = v => v === null || v === undefined || v === '';
        if (nulo(a) && nulo(b)) return 0;
        if (nulo(a)) return 1;
        if (nulo(b)) return -1;
        const na = Number(a), nb = Number(b);
        if (!isNaN(na) && !isNaN(nb)) return na - nb;
        return String(a).localeCompare(String(b), 'es', { sensitivity: 'base', numeric: true });
    }
    function recalcularFilas() {
        const d = st.datos[st.activa];
        if (!d) { st.filas = []; pintarTabla(); pintarCuenta(); return; }
        let filas = d.features;
        const s = selActiva();
        if (st.filtro.modo === 'sel') filas = filas.filter(f => s.has(f.id));
        else if (st.filtro.modo === 'exp' && st.filtro.fids) filas = filas.filter(f => st.filtro.fids.has(f.id));
        else if (st.filtro.modo === 'vis') {
            const lim = map.getBounds();
            filas = filas.filter(f => visibleEnMapa(d.porFid.get(f.id), lim));
        }
        filas = filas.slice();
        if (st.orden.campo) {
            const c = st.orden.campo, sg = st.orden.asc ? 1 : -1;
            filas.sort((a, b) => sg * comparar(a.properties[c], b.properties[c]));
        }
        if (st.arriba && s.size) filas.sort((a, b) => (s.has(b.id) ? 1 : 0) - (s.has(a.id) ? 1 : 0));
        st.filas = filas;
        $('#v3-tb-t').setAttribute('aria-rowcount', String(filas.length + 1));
        pintarTabla();
        pintarCuenta();
    }
    function pintarTabla() {
        const cols = columnas(), s = selActiva(), total = st.filas.length;
        const vacio = $('#v3-tb-vacio');
        vacio.hidden = total > 0;
        if (!total) vacio.textContent = st.datos[st.activa] ? 'Ningún objeto cumple el filtro.' : 'Cargando…';
        const alto = rejilla.clientHeight || 200;
        const desde = Math.max(0, Math.floor(rejilla.scrollTop / ALTO_FILA) - 8);
        const hasta = Math.min(total, desde + Math.ceil(alto / ALTO_FILA) + 16);
        let html = `<tr class="v3-tb-hueco" style="height:${desde * ALTO_FILA}px"><td colspan="${cols.length}"></td></tr>`;
        for (let i = desde; i < hasta; i++) {
            const f = st.filas[i], marcada = s.has(f.id);
            const clases = [marcada ? 'sel' : '', ganchos.claseFila ? ganchos.claseFila(f) : ''].filter(Boolean).join(' ');
            html += `<tr data-fid="${f.id}" aria-rowindex="${i + 2}" aria-selected="${marcada}"${clases ? ` class="${clases}"` : ''}>` + cols.map((c, j) => {
                const v = f.properties[c], extra = ganchos.claseCelda ? ganchos.claseCelda(f, c) : '';
                const nulo = v === null || v === undefined;
                const clase = [nulo ? 'nulo' : '', extra].filter(Boolean).join(' ');
                return `<td data-c="${j}"${clase ? ` class="${clase}"` : ''}>${nulo ? (c === 'fid' && f.id < 0 ? 'nuevo' : 'NULL') : escapar(v)}</td>`;
            }).join('') + '</tr>';
        }
        html += `<tr class="v3-tb-hueco" style="height:${(total - hasta) * ALTO_FILA}px"><td colspan="${cols.length}"></td></tr>`;
        tbody.innerHTML = html;
    }
    let tScroll = null;
    rejilla.addEventListener('scroll', () => { if (!tScroll) tScroll = requestAnimationFrame(() => { tScroll = null; pintarTabla(); }); });
    new ResizeObserver(() => pintarTabla()).observe(rejilla);

    function irAFila(fid) {
        const i = st.filas.findIndex(f => f.id === fid);
        if (i < 0) return;
        const y = i * ALTO_FILA, cab = $('#v3-tb-thead').offsetHeight || ALTO_FILA;
        if (y < rejilla.scrollTop || y + ALTO_FILA > rejilla.scrollTop + rejilla.clientHeight - cab) {
            rejilla.scrollTop = Math.max(0, y - rejilla.clientHeight / 3);
        }
        pintarTabla();
    }
    // El primer clic vuelve a pintar las filas, así que el navegador no lanza «dblclick»
    // (los dos clics caen en elementos distintos): el doble clic se reconoce por e.detail.
    tbody.addEventListener('click', e => {
        const tr = e.target.closest('tr[data-fid]');
        if (!tr) return;
        if (e.detail === 2) { dobleClicFila(e, tr); return; }
        const fid = Number(tr.dataset.fid);
        let s;
        if (e.shiftKey && st.ancla != null) {
            const a = st.filas.findIndex(f => f.id === st.ancla), b = st.filas.findIndex(f => f.id === fid);
            s = new Set(e.ctrlKey || e.metaKey ? selActiva() : []);
            if (a >= 0 && b >= 0) st.filas.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(f => s.add(f.id));
        } else if (e.ctrlKey || e.metaKey) {
            s = new Set(selActiva());
            if (s.has(fid)) s.delete(fid); else s.add(fid);
            st.ancla = fid;
        } else {
            s = new Set([fid]);
            st.ancla = fid;
        }
        ponerSeleccion(st.activa, s);
    });
    function dobleClicFila(e, tr) {
        const td = e.target.closest('td[data-c]');
        if (td && ganchos.dobleClicCelda && ganchos.dobleClicCelda(td, Number(tr.dataset.fid), columnas()[Number(td.dataset.c)])) return;
        encuadrar(limitesDe([Number(tr.dataset.fid)]));
    }

    function pintarCuenta() {
        const d = st.datos[st.activa];
        $('#v3-tb-cuenta').textContent = d
            ? `Objetos: ${fmtNum(d.features.length)}, filtrados: ${fmtNum(st.filas.length)}, seleccionados: ${fmtNum(selActiva().size)}`
            : '';
    }

    // ── Herramientas y menús ─────────────────────────────────────────────────
    function ponerHerramienta(h) {
        if (ganchos.antesHerramienta && ganchos.antesHerramienta(h) === false) return;
        st.herr = h;
        $$('#v3-tb-herr [data-herr]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.herr === h)));
        $('#v3-tb-mapa').dataset.herr = h;
        map.closePopup();
    }
    $('#v3-tb-herr').addEventListener('click', e => {
        const b = e.target.closest('[data-herr]');
        if (b) ponerHerramienta(b.dataset.herr);
    });

    function cerrarMenus() {
        $$('.v3-tb-menu-btn').forEach(b => b.setAttribute('aria-expanded', 'false'));
        $$('.v3-tb-desp').forEach(d => { d.hidden = true; });
    }
    $('#v3-tb-menus').addEventListener('click', e => {
        const b = e.target.closest('.v3-tb-menu-btn');
        if (!b) return;
        const abierto = b.getAttribute('aria-expanded') === 'true';
        cerrarMenus();
        if (!abierto) { b.setAttribute('aria-expanded', 'true'); b.nextElementSibling.hidden = false; }
    });
    $('#v3-tb-menus').addEventListener('mouseover', e => {
        const b = e.target.closest('.v3-tb-menu-btn');
        if (!b || !$$('.v3-tb-menu-btn').some(x => x.getAttribute('aria-expanded') === 'true')) return;
        if (b.getAttribute('aria-expanded') === 'true') return;
        cerrarMenus();
        b.setAttribute('aria-expanded', 'true');
        b.nextElementSibling.hidden = false;
    });
    document.addEventListener('click', e => {
        if (!e.target.closest('.v3-tb-menu')) cerrarMenus();
        if (!e.target.closest('.v3-tb-exp-zona')) cerrarExportar();
    });

    const ACCIONES = {
        'sel-exp': () => abrirSeleccion('exp'),
        'sel-loc': () => abrirSeleccion('loc'),
        'invertir': invertir,
        'deseleccionar': () => ponerSeleccion(st.activa, []),
        'zoom-capa': zoomCapa,
        'zoom-sel': zoomSeleccion,
        'arriba': () => {
            st.arriba = !st.arriba;
            $$('[data-accion="arriba"]').forEach(b => b.setAttribute('aria-pressed', String(st.arriba)));
            if (st.arriba) rejilla.scrollTop = 0;
            recalcularFilas();
        },
        'ver-tabla': () => mostrar('#v3-tb-tabla', '[data-accion="ver-tabla"]'),
        'ver-tabla-abrir': () => mostrar('#v3-tb-tabla', '[data-accion="ver-tabla"]', true),
        'ver-procesos': () => mostrar('#v3-tb-procesos', '[data-accion="ver-procesos"]'),
        'compartir': abrirCompartir,
        'exportar': () => { abrirExportar(); },
        'exportar-proyecto': () => { abrirExportar(); $('#v3-tb-exp-archivo').focus(); $('#v3-tb-exp-archivo').select(); },
        'propiedades': propiedades,
        'ayuda-exp': () => abrirInfo('Expresiones', $('#v3-tb-ayuda-exp').innerHTML),
    };
    document.addEventListener('click', e => {
        const b = e.target.closest('[data-accion]');
        if (!b || b.disabled || !ACCIONES[b.dataset.accion] || !b.closest('#v3-tb, .v3-tb-dlg')) return;
        cerrarMenus();
        ACCIONES[b.dataset.accion]();
    });
    $$('[data-base]').forEach(b => b.addEventListener('click', () => { ponerBase(b.dataset.base); cerrarMenus(); }));

    function mostrar(sel, botones, siempre) {
        const el = $(sel);
        el.hidden = siempre ? false : !el.hidden;
        $$(botones).forEach(b => {
            b.setAttribute(b.getAttribute('role') === 'menuitem' ? 'aria-checked' : 'aria-pressed', String(!el.hidden));
        });
        setTimeout(() => { map.invalidateSize(); pintarTabla(); }, 0);
    }

    // ── Diálogos ─────────────────────────────────────────────────────────────
    let foco = null;
    function abrirDialogo(id) {
        foco = document.activeElement;
        $(id).hidden = false;
        ($(`${id} textarea, ${id} input:not([readonly]), ${id} select, ${id} button`) || $(id)).focus();
    }
    const DIALOGOS = '#v3-tb-dlg-sel, #v3-tb-dlg-comp, #v3-tb-dlg-info, #v3-tb-dlg-form';
    function cerrarDialogos() {
        $$(DIALOGOS).forEach(d => { d.hidden = true; });
        foco?.focus?.();
    }
    $$(DIALOGOS).forEach(v => {
        v.addEventListener('click', e => { if (e.target === v || e.target.closest('[data-accion="cerrar-dlg"]')) cerrarDialogos(); });
    });
    document.addEventListener('keydown', e => {
        if (e.key !== 'Escape') return;
        if (!$('#v3-tb-dlg-conf').hidden) return;              // la confirmación se cierra sola
        if ($$(DIALOGOS).some(d => !d.hidden)) { cerrarDialogos(); return; }
        if (ganchos.escape && ganchos.escape()) return;
        cerrarMenus();
        cerrarExportar();
    });
    function abrirInfo(titulo, html) {
        $('#v3-tb-info-titulo').textContent = titulo;
        $('#v3-tb-info').innerHTML = html;
        abrirDialogo('#v3-tb-dlg-info');
    }
    function propiedades() {
        const c = capaActiva();
        if (!c) return;
        abrirInfo(`Propiedades · ${c.nombre}`, `
            <dl class="v3-tb-props">
                <dt>Objetos</dt><dd>${fmtNum(c.n)}</dd>
                <dt>Geometría</dt><dd>${GEOM[c.geom] || c.geom}</dd>
                <dt>SRC</dt><dd>${c.src === c.src_mapa || !c.src_mapa ? `${escapar(c.src)} (mapa, API y exportaciones)`
                    : `${escapar(c.src)} (se guarda y se exporta en GPKG y Shapefile); mapa y API en ${escapar(c.src_mapa)}`}</dd>
                <dt>Origen</dt><dd>${escapar(c.src_archivo)}</dd>
                ${c.tipo === 'usuario' ? `<dt>Creada</dt><dd>${escapar(ORIGEN[c.origen] || 'capa de usuario')} · ${escapar(c.autor || '—')} · ${escapar(String(c.creado_en || '').slice(0, 16).replace('T', ' '))}</dd>
                <dt>Detalle</dt><dd>${escapar(c.detalle || '—')}</dd>
                <dt>Quién la ve</dt><dd>${c.solo_registrados ? 'Solo usuarios registrados' : 'Todos (solo lectura)'}</dd>` : ''}
                ${c.modificado_por ? `<dt>Último cambio</dt><dd>${escapar(c.modificado_por)} · ${escapar(String(c.modificado_en || '').slice(0, 16).replace('T', ' '))}</dd>` : ''}
                ${c.version ? `<dt>Versión</dt><dd>${c.version}${c.editable ? ` · ${c.deshacer || 0} cambio(s) para deshacer` : ''}</dd>` : ''}
                ${c.estilo_qml ? '<dt>Estilo</dt><dd>QML importado</dd>' : ''}
                <dt>Permiso</dt><dd>${c.editable ? 'Lectura y edición' : 'Solo lectura'}</dd>
            </dl>
            <h3>Campos</h3>
            <ul class="v3-tb-props-campos">${c.campos.map(x => `<li><code>${escapar(x.nombre)}</code> <span>${x.tipo}</span></li>`).join('')}</ul>`);
    }

    // Seleccionar (expresión / localización)
    let pestana = 'exp';
    function ponerPestana(t) {
        pestana = t;
        $$('#v3-tb-dlg-sel [data-tab]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.tab === t)));
        $$('#v3-tb-dlg-sel [data-panel]').forEach(p => { p.hidden = p.dataset.panel !== t; });
        $('#v3-tb-sel-titulo').textContent = t === 'exp' ? 'Seleccionar por expresión' : 'Seleccionar por localización';
        $('#v3-tb-sel-error').hidden = true;
    }
    $$('#v3-tb-dlg-sel [data-tab]').forEach(b => b.addEventListener('click', () => ponerPestana(b.dataset.tab)));
    function opcionesCapas(sel, valor, excluir) {
        sel.innerHTML = st.capas.filter(c => c.id !== excluir).map(c =>
            `<option value="${c.id}"${c.id === valor ? ' selected' : ''}>${escapar(c.nombre)}</option>`).join('');
    }
    function abrirSeleccion(t) {
        const c = capaActiva();
        if (!c) return;
        ponerPestana(t);
        $('#v3-tb-sel-campos').innerHTML = c.campos.map(x =>
            `<button type="button" data-campo="${escapar(x.nombre)}" title="${x.tipo}">"${escapar(x.nombre)}"</button>`).join('');
        opcionesCapas($('#v3-tb-loc-capa'), st.activa);
        const otra = st.capas.find(x => x.id !== st.activa);
        opcionesCapas($('#v3-tb-loc-ref'), $('#v3-tb-loc-ref').value && $('#v3-tb-loc-ref').value !== st.activa ? $('#v3-tb-loc-ref').value : otra && otra.id);
        actualizarDistancia();
        abrirDialogo('#v3-tb-dlg-sel');
        if (t === 'exp') $('#v3-tb-sel-texto').focus();
    }
    $('#v3-tb-sel-campos').addEventListener('click', e => {
        const b = e.target.closest('[data-campo]');
        if (!b) return;
        const ta = $('#v3-tb-sel-texto'), txt = `"${b.dataset.campo}"`;
        const a = ta.selectionStart ?? ta.value.length, z = ta.selectionEnd ?? ta.value.length;
        ta.value = ta.value.slice(0, a) + txt + ta.value.slice(z);
        ta.focus();
        ta.setSelectionRange(a + txt.length, a + txt.length);
    });
    function actualizarDistancia() {
        $('#v3-tb-loc-dist').disabled = $('#v3-tb-loc-rel').value !== 'distancia';
    }
    $('#v3-tb-loc-rel').addEventListener('change', actualizarDistancia);
    $('#v3-tb-loc-capa').addEventListener('change', () => {
        const capa = $('#v3-tb-loc-capa').value, ref = $('#v3-tb-loc-ref').value;
        const otra = st.capas.find(x => x.id !== capa);
        opcionesCapas($('#v3-tb-loc-ref'), ref !== capa ? ref : otra && otra.id, capa);
    });
    $('#v3-tb-sel-form').addEventListener('submit', async e => {
        e.preventDefault();
        const err = $('#v3-tb-sel-error'), boton = $('#v3-tb-sel-ok');
        err.hidden = true;
        const modo = $('#v3-tb-sel-modo').value;
        let cuerpo;
        if (pestana === 'exp') {
            const texto = $('#v3-tb-sel-texto').value.trim();
            if (!texto) { err.textContent = 'Escribe una expresión.'; err.hidden = false; return; }
            cuerpo = { capa: st.activa, tipo: 'expresion', expresion: texto };
        } else {
            const capa = $('#v3-tb-loc-capa').value, ref = $('#v3-tb-loc-ref').value;
            if (!ref) { err.textContent = 'No hay otra capa con la que comparar.'; err.hidden = false; return; }
            cuerpo = { capa, tipo: 'localizacion', capa_ref: ref, relacion: $('#v3-tb-loc-rel').value,
                distancia: Number($('#v3-tb-loc-dist').value) };
            if ($('#v3-tb-loc-solo-sel').checked) {
                const sr = [...(st.sel[ref] || [])];
                if (!sr.length) { err.textContent = 'La capa de comparación no tiene objetos seleccionados.'; err.hidden = false; return; }
                cuerpo.fids_ref = sr;
            }
        }
        cuerpo.modo = modo;
        cuerpo.actual = [...(st.sel[cuerpo.capa] || [])];
        boton.disabled = true;
        const r = await pedir('/api/tabla/seleccionar', cuerpo);
        boton.disabled = false;
        if (!r.ok) {
            err.textContent = r.error + (r.posicion != null ? ` (posición ${r.posicion + 1})` : '');
            err.hidden = false;
            if (r.posicion != null && pestana === 'exp') {
                const ta = $('#v3-tb-sel-texto');
                ta.focus();
                ta.setSelectionRange(r.posicion, Math.min(ta.value.length, r.posicion + 1));
            }
            return;
        }
        if (cuerpo.capa !== st.activa) await activar(cuerpo.capa);
        if (st.arriba) rejilla.scrollTop = 0;
        ponerSeleccion(cuerpo.capa, r.fids);
        cerrarDialogos();
        aviso(`${fmtNum(r.n)} objeto(s) seleccionado(s) en «${capaActiva().nombre}»`);
    });

    // ── Exportar ─────────────────────────────────────────────────────────────
    const dos = n => String(n).padStart(2, '0');
    function archivoPorDefecto() {
        const d = new Date();
        return `georuta_proyecto_${d.getFullYear()}${dos(d.getMonth() + 1)}${dos(d.getDate())}_${dos(d.getHours())}${dos(d.getMinutes())}`;
    }
    let archivoTocado = false;
    $('#v3-tb-exp-archivo').addEventListener('input', () => { archivoTocado = true; $('#v3-tb-exp-archivo-error').hidden = true; });
    $('#v3-tb-exp-archivo').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); exportar('proyecto'); } });
    // Mismas reglas que el servidor (exportar_tabla.validar_nombre_archivo)
    const RESERVADOS = /^(con|prn|aux|nul|com[1-9]|lpt[1-9])$/i;
    function validarArchivo(texto) {
        let n = String(texto || '').trim();
        if (/\.gpkg$/i.test(n)) n = n.slice(0, -5).trimEnd();
        if (!n) return { error: 'Escribe el nombre del archivo' };
        const malos = [...new Set([...n].filter(c => '<>:"/\\|?*'.includes(c) || c.charCodeAt(0) < 32))];
        if (malos.length) return { error: `El nombre no puede llevar estos caracteres: ${malos.join(' ')}` };
        if (/[. ]$/.test(n)) return { error: 'El nombre no puede terminar en punto ni en espacio' };
        if (RESERVADOS.test(n.split('.')[0])) return { error: `«${n}» es un nombre reservado en Windows` };
        if (n.length > 120) return { error: 'El nombre es demasiado largo (120 caracteres como máximo)' };
        return { nombre: n + '.gpkg' };
    }
    function abrirExportar() {
        $('#v3-tb-exp').hidden = false;
        $('#v3-tb-exp-btn').setAttribute('aria-expanded', 'true');
        if (!archivoTocado) $('#v3-tb-exp-archivo').value = archivoPorDefecto();
        $('#v3-tb-exp-archivo-error').hidden = true;
        pintarAlcance();
    }
    function cerrarExportar() {
        $('#v3-tb-exp').hidden = true;
        $('#v3-tb-exp-btn').setAttribute('aria-expanded', 'false');
    }
    $('#v3-tb-exp-btn').addEventListener('click', e => {
        e.stopPropagation();
        if ($('#v3-tb-exp').hidden) abrirExportar(); else cerrarExportar();
    });
    function pintarAlcance() {
        $$('[data-alcance]').forEach(b => b.setAttribute('aria-checked', String(b.dataset.alcance === st.alcance)));
        const d = st.datos[st.activa];
        const n = !d ? 0 : st.alcance === 'todo' ? d.features.length : st.alcance === 'seleccion' ? selActiva().size : st.filas.length;
        $('#v3-tb-exp-nota').textContent = st.alcance === 'seleccion' && !n ? 'No hay objetos seleccionados.'
            : `${fmtNum(n)} objeto(s) de «${capaActiva() ? capaActiva().nombre : ''}» en EPSG:4258. El proyecto para QGIS añade completas las demás capas visibles.`;
    }
    $$('[data-alcance]').forEach(b => b.addEventListener('click', () => { st.alcance = b.dataset.alcance; pintarAlcance(); }));
    $$('[data-formato]').forEach(b => b.addEventListener('click', () => exportar(b.dataset.formato)));

    async function exportar(formato) {
        const c = capaActiva();
        if (!c) return;
        const cuerpo = { capa: c.id, formato, alcance: st.alcance };
        if (st.alcance === 'seleccion') {
            if (!selActiva().size) { aviso('No hay objetos seleccionados', 'warning'); return; }
            cuerpo.fids = [...selActiva()];
        } else if (st.alcance === 'filtrado') {
            const f = st.filtro;
            if (f.modo === 'sel') cuerpo.filtro = { modo: 'sel', fids: [...selActiva()] };
            else if (f.modo === 'vis') { const b = map.getBounds(); cuerpo.filtro = { modo: 'vis', bbox: [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()] }; }
            else if (f.modo === 'exp' && f.fids) cuerpo.filtro = { modo: 'exp', expresion: f.expresion };
            else cuerpo.filtro = { modo: 'todos' };
        }
        let pedido = null;
        if (formato === 'proyecto') {
            cuerpo.otras = st.capas.map(x => x.id).filter(id => id !== c.id && st.visibles.has(id));
            const v = validarArchivo($('#v3-tb-exp-archivo').value);
            if (v.error) {
                if ($('#v3-tb-exp').hidden) abrirExportar();
                $('#v3-tb-exp-archivo-error').textContent = v.error;
                $('#v3-tb-exp-archivo-error').hidden = false;
                $('#v3-tb-exp-archivo').focus();
                return;
            }
            cuerpo.nombre_archivo = pedido = v.nombre;
        }
        cerrarExportar();
        aviso('Preparando la descarga…', 'info', 1500);
        let r;
        try {
            r = await fetch('/api/tabla/exportar', { method: 'POST', credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo) });
        } catch (_) { aviso('Sin conexión con el servidor', 'error'); return; }
        if (!r.ok) {
            const d = await r.json().catch(() => ({}));
            aviso(d.error || `No se pudo exportar (error ${r.status})`, 'error', 4500);
            return;
        }
        const blob = await r.blob();
        const cd = r.headers.get('Content-Disposition') || '';
        const m = /filename\*=UTF-8''([^;]+)/i.exec(cd) || /filename="?([^";]+)"?/i.exec(cd);
        const nombre = pedido || (m ? decodeURIComponent(m[1]) : `georuta.${formato}`);
        if (pedido) archivoTocado = false;
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = nombre;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 4000);
        let extra = '';
        try { extra = JSON.parse(r.headers.get('X-GeoRuta-Avisos') || '[]').join(' · '); } catch (_) { /* sin avisos */ }
        aviso(`Descargado ${nombre} (${fmtNum(r.headers.get('X-GeoRuta-Objetos') || 0)} objetos)` + (extra ? `. ${extra}` : ''), 'info', extra ? 6000 : 3500);
    }

    // ── Compartir y Llevar al mapa ───────────────────────────────────────────
    function enlaceTabla() {
        const p = new URLSearchParams({ capa: st.activa || '' });
        if (st.filtro.modo === 'exp' && st.filtro.fids && st.filtro.expresion) p.set('filtro', st.filtro.expresion);
        return `${location.origin}/tabla?${p.toString()}`;
    }
    function enlaceMapa() {
        const p = new URLSearchParams({ capa: st.activa || '' });
        const fids = [...selActiva()].sort((a, b) => a - b).slice(0, MAX_SEL_ENLACE);
        if (fids.length) p.set('sel', fids.join(','));
        return `${location.origin}/v3?${p.toString()}`;
    }
    function actualizarEnlaces() {
        if (!st.activa) return;
        $('#v3-tb-llevar').href = enlaceMapa();
        if (!$('#v3-tb-dlg-comp').hidden) pintarCompartir();
    }
    function pintarCompartir() {
        $('#v3-tb-enlace-tabla').value = enlaceTabla();
        $('#v3-tb-enlace-mapa').value = enlaceMapa();
        const n = selActiva().size;
        $('#v3-tb-enlace-nota').textContent = !n ? 'Sin selección: el enlace abre el mapa con la capa encuadrada.'
            : n > MAX_SEL_ENLACE ? `El enlace lleva los ${MAX_SEL_ENLACE} primeros de los ${fmtNum(n)} seleccionados.` : '';
        $$('[data-copiar]').forEach(b => { b.textContent = 'Copiar'; });
    }
    function abrirCompartir() {
        if (!st.activa) return;
        pintarCompartir();
        abrirDialogo('#v3-tb-dlg-comp');
    }
    $$('[data-copiar]').forEach(b => b.addEventListener('click', async () => {
        const inp = $('#' + b.dataset.copiar);
        let ok = false;
        try { await navigator.clipboard.writeText(inp.value); ok = true; } catch (_) {
            inp.select();
            try { ok = document.execCommand('copy'); } catch (__) { ok = false; }
        }
        $$('[data-copiar]').forEach(x => { x.textContent = 'Copiar'; });
        b.textContent = ok ? 'Copiado' : 'Cópialo a mano';
    }));

    // ── Barra de estado ──────────────────────────────────────────────────────
    const num5 = v => v.toLocaleString('es-ES', { minimumFractionDigits: 5, maximumFractionDigits: 5 });
    map.on('mousemove', e => { $('#v3-tb-coord').textContent = `Coordenada ${num5(e.latlng.lng)} ; ${num5(e.latlng.lat)}`; });
    function pintarEscala() {
        const lat = map.getCenter().lat * Math.PI / 180;
        const mpp = 40075016.686 * Math.cos(lat) / Math.pow(2, map.getZoom() + 8);
        const escala = Math.round(mpp * 96 / 0.0254 / 50) * 50;
        $('#v3-tb-escala').textContent = `Escala 1:${fmtNum(escala)}`;
    }
    map.on('zoomend moveend', pintarEscala);
    pintarEscala();

    // Si cambia la sesión desde el menú de cuenta, las capas visibles pueden ser otras
    document.addEventListener('v3:sesion', e => {
        if (e.detail && e.detail.rol && e.detail.rol !== sesion.rol) location.reload();
    });

    // ── Arranque ─────────────────────────────────────────────────────────────
    async function iniciar() {
        const r = await pedir('/api/tabla/capas');
        if (!r.ok) {
            $('#v3-tb-capas').innerHTML = `<div class="v3-tb-cargando">${escapar(r.error)}</div>`;
            return;
        }
        st.capas = r.capas || [];
        st.capas.forEach(c => st.visibles.add(c.id));
        let inicial = st.capas[0] && st.capas[0].id;
        if (params.capa) {
            if (st.capas.some(c => c.id === params.capa)) inicial = params.capa;
            else aviso(`La capa «${params.capa}» no existe o tu cuenta no puede verla`, 'warning', 5000);
        }
        if (!inicial) { pintarPanelCapas(); return; }
        pintarPanelCapas();
        const filtroInicial = params.capa === inicial ? params.filtro : '';
        if (filtroInicial) {
            ponerFiltro('exp');
            $('#v3-tb-filtro-texto').value = filtroInicial;
        }
        await activar(inicial, { mantenerFiltro: !!filtroInicial });
        if (filtroInicial && !(await aplicarFiltroExp(filtroInicial))) aviso('El filtro del enlace no es válido: se muestran todos los objetos', 'warning', 5000);
        zoomCapa();
        // El resto de capas visibles se cargan después (la activa primero)
        for (const c of st.capas) if (c.id !== inicial) await cargarDatos(c.id);
    }
    // Lista de capas de nuevo (tras importar, un proceso o un cambio de otra persona)
    async function recargarCapas() {
        const r = await pedir('/api/tabla/capas');
        if (!r.ok) return false;
        const antes = new Set(st.capas.map(c => c.id));
        const ahora = new Set((r.capas || []).map(c => c.id));
        st.capas.forEach(c => {
            if (!ahora.has(c.id)) {
                if (st.datos[c.id]) map.removeLayer(st.datos[c.id].capa);
                delete st.datos[c.id]; delete st.sel[c.id]; st.visibles.delete(c.id);
            }
        });
        st.capas = (r.capas || []).map(c => Object.assign(st.capas.find(x => x.id === c.id) || {}, c));
        st.capas.forEach(c => { if (!antes.has(c.id)) st.visibles.add(c.id); });
        pintarPanelCapas();
        if (st.activa && !ahora.has(st.activa)) {
            st.activa = null;
            if (st.capas[0]) await activar(st.capas[0].id);
        }
        for (const c of st.capas) if (!antes.has(c.id) && st.visibles.has(c.id)) await cargarDatos(c.id);
        repintarCapas();
        return true;
    }
    // Vuelve a pintar todo lo de la capa activa (tras cambiar datos o campos)
    function refrescarActiva() {
        if (!st.activa) return;
        pintarPanelCapas();
        pintarCabecera();
        recalcularFilas();
        pintarSeleccion();
    }

    iniciar();
    window.v3Tabla = {
        estado: st, activar, ponerSeleccion, map, ganchos, pedir, aviso, escapar, fmtNum,
        cargarDatos, construirCapa, repintarCapas, recargarCapas, refrescarActiva, pintarPanelCapas,
        pintarTabla, recalcularFilas, pintarCabecera, capaActiva, selActiva, abrirDialogo, cerrarDialogos,
        ponerHerramienta, acciones: ACCIONES, irAFila, encuadrar, limitesDe, lienzo, svgSel, GEOM,
    };
})();
