/**
 * v3-escritorio.js — Escritorio de la v3 (estructura, fase 1; modos y diálogo de confirmación, fase 3).
 *
 * Adaptador sobre los módulos compartidos con v1/v2, sin modificarlos:
 *   · map-config.js crea `map`, las capas base (`capasBase`) y los globales de ruta.
 *     Aquí se retiran su control de capas y su zoom y se ponen los de la v3.
 *   · layer-manager.js carga las vías y los puntos de interés (cargarEnMapa).
 *
 * Incluye: rail y panel lateral, menú desplegable (☰), buscador de direcciones y
 * POIs, Cómo llegar (estructura), chips, Home, capa compartida (estado), zoom y
 * rejilla de mapas base. Lo que llega en fases posteriores avisa de ello.
 *
 * Fase 4: modo «poi» (Colocar POI, v3-capas.js), window.v3PonerChip(id, on),
 * evento 'v3:menu' para las entradas del ☰ que atienden otros módulos, evento
 * 'v3:pois' cuando los puntos de interés están pintados, y #historial en la URL.
 *
 * Fase 3: window.v3Modos coordina los modos del mapa (obstáculos, eventos): solo
 * uno a la vez; al cambiar, el que sale puede negarse (algo a medias que el
 * usuario quiere conservar). window.v3Confirmar muestra un diálogo con botones
 * y devuelve una promesa con el id del botón pulsado (null si se cierra).
 */
(function () {
    'use strict';
    if (typeof map === 'undefined' || typeof L === 'undefined') return;

    const $ = (sel, raiz) => (raiz || document).querySelector(sel);
    const $$ = (sel, raiz) => Array.from((raiz || document).querySelectorAll(sel));
    const aviso = (t, tipo) => window.v3Aviso?.(t, tipo);
    const VISTA_INICIAL = { centro: [37.55980075138512, -1.8103973775466737], zoom: 15 };   // como resetView() de v1

    const estado = window.v3Estado = { panel: null, chips: {}, compartida: false, rail: true, base: null };

    // ── Mapa: controles propios ──────────────────────────────────────────────
    if (typeof controlCapas !== 'undefined' && controlCapas) controlCapas.remove();
    if (map.zoomControl) map.zoomControl.remove();
    const refrescarMapa = () => setTimeout(() => map.invalidateSize(), 0);

    $('#v3-zoom-mas').addEventListener('click', () => map.zoomIn());
    $('#v3-zoom-menos').addEventListener('click', () => map.zoomOut());
    $('#v3-home').addEventListener('click', () => map.setView(VISTA_INICIAL.centro, VISTA_INICIAL.zoom, { animate: true }));
    // Los clics en los controles flotantes no deben llegar al mapa
    $$('.v3-sobre-mapa').forEach(el => { L.DomEvent.disableClickPropagation(el); L.DomEvent.disableScrollPropagation(el); });

    // ── Mapas base (los 8 de map-config.js) ──────────────────────────────────
    const MUESTRAS = {     // colores de la maqueta para la miniatura
        'OpenStreetMap': '#f2efe8', 'PNOA (IGN)': '#6b7a55', 'Mapa Topo. (IGN)': '#efe6cf', 'OpenTopoMap': '#dfe8c9',
        'Topográfico (ESRI)': '#e9e4d6', 'Calles (ESRI)': '#f7f3ea', 'Satélite (ESRI)': '#4d5a40', 'Mapa base IGN': '#efeae0',
    };
    const NOMBRES = { 'Mapa Topo. (IGN)': 'Topográfico IGN', 'Topográfico (ESRI)': 'Topo Esri', 'Calles (ESRI)': 'Calles Esri', 'Satélite (ESRI)': 'Satélite Esri' };
    // CARTO ya no sirve teselas sin clave (salen con «API KEY REQUIRED»): en la v3 CartoDB Voyager
    // se cambia por el mapa base del IGN. map-config.js (compartido con la v1) no se toca.
    const capaIGNBase = L.tileLayer('https://www.ign.es/wmts/ign-base?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0' +
        '&LAYER=IGNBaseTodo&STYLE=default&TILEMATRIXSET=GoogleMapsCompatible' +
        '&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&FORMAT=image/jpeg',
        { attribution: '© Instituto Geográfico Nacional de España — IGN Base', maxZoom: 19 });
    const basesV3 = Object.entries(typeof capasBase !== 'undefined' ? capasBase : {}).map(([clave, capa]) =>
        /CartoDB Voyager/.test(clave) ? ['Mapa base IGN', capaIGNBase] : [clave, capa]);
    if (typeof controlCapas !== 'undefined' && typeof capaCartoVoyager !== 'undefined') {
        if (map.hasLayer(capaCartoVoyager)) { map.removeLayer(capaCartoVoyager); capaIGNBase.addTo(map); }
        controlCapas.removeLayer(capaCartoVoyager);
        controlCapas.addBaseLayer(capaIGNBase, 'Mapa base IGN');
    }
    const bases = basesV3.map(([clave, capa]) => {
        const limpio = clave.replace(/^[^\p{L}\p{N}]+/u, '').trim();      // sin el emoji inicial
        return { clave, capa, nombre: NOMBRES[limpio] || limpio, muestra: MUESTRAS[limpio] || '#e7e5e0' };
    });

    function baseActual() { return bases.find(b => map.hasLayer(b.capa)) || null; }
    function pintarBases() {
        const actual = baseActual();
        estado.base = actual ? actual.nombre : null;
        $('#v3-base-mini-muestra').style.background = actual ? actual.muestra : '#6b7a55';
        $('#v3-bases').innerHTML = bases.map((b, i) => `
            <button type="button" class="v3-base" data-base="${i}" aria-pressed="${b === actual}">
                <span class="v3-base-muestra" style="background:${b.muestra}"></span>
                <span class="v3-base-nombre">${b.nombre}</span>
            </button>`).join('');
    }
    function abrirBases(abrir) {
        const panel = $('#v3-bases');
        const ab = abrir === undefined ? panel.hidden : abrir;
        panel.hidden = !ab;
        $('#v3-base-mini').setAttribute('aria-expanded', String(ab));
        if (ab) pintarBases();
    }
    $('#v3-base-mini').addEventListener('click', e => { e.stopPropagation(); abrirBases(); });
    $('#v3-bases').addEventListener('click', e => {
        const b = e.target.closest('[data-base]');
        if (!b) return;
        const elegida = bases[Number(b.dataset.base)];
        bases.forEach(x => { if (x !== elegida && map.hasLayer(x.capa)) map.removeLayer(x.capa); });
        if (typeof capaOffline !== 'undefined' && map.hasLayer(capaOffline)) map.removeLayer(capaOffline);
        if (!map.hasLayer(elegida.capa)) elegida.capa.addTo(map);
        elegida.capa.bringToBack?.();
        pintarBases();
        abrirBases(false);
    });
    // Solo las teselas cambian el mapa base (las vías añaden miles de capas al cargarse)
    map.on('layeradd layerremove', e => { if (e.layer instanceof L.TileLayer) pintarBases(); });
    pintarBases();

    // ── Rail y panel lateral ─────────────────────────────────────────────────
    const TITULOS = { ruta: 'Cómo llegar', capas: 'Capas', momento: 'Momento', historial: 'Historial', ayuda: 'Ayuda' };

    function abrirPanel(id) {
        estado.panel = id && estado.panel !== id ? id : null;
        const panel = $('#v3-panel');
        panel.hidden = !estado.panel;
        panel.dataset.seccion = estado.panel || '';
        if (estado.panel) {
            $('#v3-panel-titulo').textContent = TITULOS[estado.panel];
            $$('[data-seccion]', panel).forEach(s => { s.hidden = s.dataset.seccion !== estado.panel; });
        }
        $$('.v3-rail-btn[data-panel]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.panel === estado.panel)));
        // Como en la maqueta: con Cómo llegar abierto, el buscador se oculta
        $('#v3-buscador-zona').hidden = estado.panel === 'ruta';
        abrirBases(false);
        refrescarMapa();
        document.dispatchEvent(new CustomEvent('v3:panel', { detail: estado.panel }));
    }
    window.v3AbrirPanel = abrirPanel;
    $$('[data-panel]').forEach(b => b.addEventListener('click', e => {
        e.stopPropagation();
        // El botón Cómo llegar del buscador siempre abre (no alterna)
        if (b.dataset.panel === 'ruta' && estado.panel === 'ruta') return;
        abrirPanel(b.dataset.panel);
    }));
    $('[data-accion="cerrar-panel"]').addEventListener('click', () => abrirPanel(null));

    // ── Diálogo de confirmación ──────────────────────────────────────────────
    // botones: [{ id, texto, tipo: 'principal'|'peligro'|'' }]; el último recibe el foco
    let _confirmar = null;
    function v3Confirmar(titulo, texto, botones) {
        const velo = $('#v3-dlg-confirmar');
        if (_confirmar) _confirmar(null);
        $('#v3-conf-titulo').textContent = titulo;
        $('#v3-conf-texto').textContent = texto || '';
        const caja = $('#v3-conf-botones');
        caja.innerHTML = '';
        (botones || [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Aceptar', tipo: 'principal' }]).forEach(b => {
            const el = document.createElement('button');
            el.type = 'button';
            el.className = 'v3-conf-btn' + (b.tipo ? ' ' + b.tipo : '');
            el.textContent = b.texto;
            el.dataset.id = b.id;
            caja.appendChild(el);
        });
        const foco = document.activeElement;
        velo.hidden = false;
        caja.lastElementChild?.focus();
        return new Promise(resolver => {
            _confirmar = id => {
                _confirmar = null;
                velo.hidden = true;
                foco?.focus?.();
                resolver(id);
            };
        });
    }
    window.v3Confirmar = v3Confirmar;
    window.v3ConfirmarAbierto = () => !!_confirmar;
    $('#v3-conf-botones').addEventListener('click', e => {
        const b = e.target.closest('[data-id]');
        if (b && _confirmar) _confirmar(b.dataset.id);
    });
    $('#v3-dlg-confirmar').addEventListener('mousedown', e => { if (e.target.id === 'v3-dlg-confirmar' && _confirmar) _confirmar(null); });

    // ── Modos del mapa (obstáculos, eventos) ─────────────────────────────────
    const salidas = {};
    const v3Modos = window.v3Modos = {
        actual: null,
        registrar(nombre, salir) { salidas[nombre] = salir; },
        // Entra en un modo; si había otro, le pide salir (puede negarse)
        async entrar(nombre) {
            if (this.actual === nombre) return true;
            if (this.actual && !(await this.salir())) return false;
            this.actual = nombre;
            aplicarModo();
            return true;
        },
        // Pide al modo actual que salga (false si el usuario prefiere seguir en él)
        async salir() {
            if (!this.actual) return true;
            const nombre = this.actual;
            const ok = await salidas[nombre]();
            if (ok && this.actual === nombre) { this.actual = null; aplicarModo(); }
            return ok;
        },
        async alternar(nombre) { return this.actual === nombre ? this.salir() : this.entrar(nombre); },
    };
    function aplicarModo() {
        const m = v3Modos.actual;
        if (m) document.body.dataset.modo = m;
        else if (['obstaculos', 'eventos', 'poi'].includes(document.body.dataset.modo)) document.body.dataset.modo = 'normal';
        $$('[data-modo-mapa]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.modoMapa === m)));
        document.dispatchEvent(new CustomEvent('v3:modo', { detail: m }));
    }
    $$('[data-modo-mapa]').forEach(b => b.addEventListener('click', () => v3Modos.alternar(b.dataset.modoMapa)));
    $('[data-accion="preguntar"]').addEventListener('click', () => aviso('Preguntar a GeoRuta: próximamente'));

    // ── Menú desplegable (☰) ─────────────────────────────────────────────────
    function abrirMenu(abrir) {
        $('#v3-menu-lateral').hidden = !abrir;
        $('#v3-menu-velo').hidden = !abrir;
        $$('[data-accion="menu"]').forEach(b => b.setAttribute('aria-expanded', String(abrir)));
        if (abrir) $('#v3-menu-lateral [data-accion="cerrar-menu"]').focus();
    }
    $$('[data-accion="menu"]').forEach(b => b.addEventListener('click', e => { e.stopPropagation(); abrirMenu(true); }));
    $('[data-accion="cerrar-menu"]').addEventListener('click', () => abrirMenu(false));
    $('#v3-menu-velo').addEventListener('click', () => abrirMenu(false));
    $('#v3-menu-lateral').addEventListener('click', e => {
        const b = e.target.closest('[data-menu]');
        if (b && b.dataset.menu === 'compartida') { abrirMenu(false); alternarCompartida(); }
        if (b && b.dataset.menu === 'compartir-ruta') { abrirMenu(false); window.v3CompartirRuta?.(); }
        else if (b && (b.dataset.menu === 'obstaculos' || b.dataset.menu === 'eventos')) { abrirMenu(false); v3Modos.entrar(b.dataset.menu); }
        // El resto (cargar vías, campos, calendario, ayuda…) lo atiende su módulo
        else if (b && b.dataset.menu !== 'compartida' && b.dataset.menu !== 'compartir-ruta') {
            abrirMenu(false);
            document.dispatchEvent(new CustomEvent('v3:menu', { detail: b.dataset.menu }));
        }
    });

    function mostrarRail(ver) {
        estado.rail = ver;
        $('#v3-rail').hidden = !ver;
        $('.v3-menu-en-buscador').hidden = ver;      // sin rail, el ☰ pasa al buscador
        $('#v3-mostrar-rail').checked = ver;
        try { localStorage.setItem('georuta.v3.rail', ver ? '1' : '0'); } catch (_) { /* sin almacenamiento */ }
        refrescarMapa();
    }
    $('#v3-mostrar-rail').addEventListener('change', e => mostrarRail(e.target.checked));
    try { mostrarRail(localStorage.getItem('georuta.v3.rail') !== '0'); } catch (_) { mostrarRail(true); }

    // Elementos que llegan en fases posteriores
    document.addEventListener('click', e => {
        const b = e.target.closest('[data-pendiente]');
        if (b) aviso(b.dataset.pendiente);
    });

    // ── Chips de filtro ─────────────────────────────────────────────────────
    // Los de categorías de POI filtran los puntos del mapa: con alguno activo
    // solo se ven esas categorías; sin ninguno, todas. Obstáculos y Eventos
    // muestran u ocultan sus capas (v3-obstaculos.js y v3-eventos.js escuchan
    // 'v3:chips'); aunque estén ocultos siguen contando en las rutas.
    const CHIP_CATEGORIA = { salud: 'Centros de salud', colegios: 'Centros Escolares', farmacias: 'Farmacias' };
    let marcadoresPoi = [], grupoPoi = null;
    // Centros de salud: mismo rojo que el chip, con cruz blanca para distinguirlos
    // de Centros Escolares por la forma (solo v3; symbology.js no cambia)
    const ICONO_SALUD = L.divIcon({
        className: 'v3-icono-salud', iconSize: [18, 18], iconAnchor: [9, 9], popupAnchor: [0, -9],
        html: '<svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true"><circle cx="9" cy="9" r="8" fill="#dc2626" stroke="#fff" stroke-width="1.5"/><path d="M9 4.5v9M4.5 9h9" stroke="#fff" stroke-width="2.6"/></svg>',
    });
    function iconosSalud() {
        const grupo = window.puntosLayer;
        if (!grupo) return;
        grupo.getLayers().forEach(m => {
            if (!(m instanceof L.CircleMarker) || !m.feature || m.feature.properties._capa !== 'Centros de salud') return;
            const p = m.feature.properties;
            const nuevo = L.marker(m.getLatLng(), { icon: ICONO_SALUD, keyboard: false, title: p.Nombre || p.nombre || '' });
            nuevo.feature = m.feature;
            const popup = m.getPopup();
            if (popup) nuevo.bindPopup(popup.getContent(), popup.options);
            const tooltip = m.getTooltip();
            if (tooltip) nuevo.bindTooltip(tooltip.getContent(), tooltip.options);
            grupo.removeLayer(m);
            grupo.addLayer(nuevo);
        });
    }

    function aplicarChips() {
        const grupo = window.puntosLayer;
        if (!grupo) return;
        if (grupo !== grupoPoi) { grupoPoi = grupo; marcadoresPoi = grupo.getLayers(); }   // capa recargada
        const activas = new Set(Object.keys(CHIP_CATEGORIA).filter(k => estado.chips[k]).map(k => CHIP_CATEGORIA[k]));
        marcadoresPoi.forEach(m => {
            const ver = !activas.size || activas.has(m.feature && m.feature.properties._capa);
            if (ver && !grupo.hasLayer(m)) grupo.addLayer(m);
            else if (!ver && grupo.hasLayer(m)) grupo.removeLayer(m);
        });
    }
    function ponerChip(c, on) {
        c.setAttribute('aria-pressed', String(on));
        estado.chips[c.dataset.chip] = on;
        aplicarChips();
        document.dispatchEvent(new CustomEvent('v3:chips', { detail: Object.assign({}, estado.chips) }));
    }
    $$('.v3-chip').forEach(c => {
        estado.chips[c.dataset.chip] = c.getAttribute('aria-pressed') === 'true';
        c.addEventListener('click', () => ponerChip(c, c.getAttribute('aria-pressed') !== 'true'));
    });
    // Al entrar en un modo se enciende su chip (lo que se crea tiene que verse)
    window.v3ActivarChip = id => { const c = $(`.v3-chip[data-chip="${id}"]`); if (c && !estado.chips[id]) ponerChip(c, true); };
    // Panel Capas: sus casillas de Obstáculos y Eventos son los mismos chips
    window.v3PonerChip = (id, on) => { const c = $(`.v3-chip[data-chip="${id}"]`); if (c && !!estado.chips[id] !== !!on) ponerChip(c, !!on); };
    // Tras recargar los puntos (Colocar POI): mismos iconos y filtros que al arrancar
    window.v3RefrescarPois = () => {
        iconosSalud();
        document.dispatchEvent(new CustomEvent('v3:pois'));     // popups (v3-capas.js) antes de filtrar
        aplicarChips();
    };

    // ── Capa compartida (la gestiona v3-obstaculos.js) ──────────────────────
    function alternarCompartida() { window.v3AlternarCompartida?.(); }
    $('#v3-compartida').addEventListener('click', alternarCompartida);

    // ── Buscador: direcciones (portales) y puntos de interés ────────────────
    const input = $('#v3-buscar'), lista = $('#v3-resultados');
    const norm = s => String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();
    const titulo = s => String(s || '').toLowerCase().replace(/(^|[\s(/-])(\p{L})/gu, (m, a, b) => a + b.toUpperCase());
    const escapar = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const valido = v => v && v !== 'None' && v !== 'nan';
    let items = [], activo = -1, temporizador = null, peticion = 0, marcaBusqueda = null;

    function buscarPois(q) {
        const geo = window.currentPuntosGeoJSON, nq = norm(q), out = [];
        for (const f of (geo && geo.features) || []) {
            const p = f.properties || {}, nombre = p.Nombre || p.nombre || p.name;
            const c = f.geometry && f.geometry.coordinates;
            if (!nombre || !c || !norm(nombre).includes(nq)) continue;
            out.push({ titulo: titulo(nombre), detalle: p.tipo || p._capa || 'Punto de interés', lat: c[1], lon: c[0] });
            if (out.length >= 5) break;
        }
        return out;
    }
    async function buscarDirecciones(q) {
        try {
            const r = await fetch('/api/buscar-portal?q=' + encodeURIComponent(q.replace(/,\s*/, ' ').trim()));
            if (!r.ok) return [];
            const d = await r.json(), vistos = new Set(), out = [];
            for (const p of d.resultados || []) {
                const via = [p.tipo_vial, p.nombre_via].filter(valido).join(' ');
                const num = valido(p.numero) ? String(p.numero).replace(/\.0$/, '') : '';
                const t = titulo(via) + (num ? `, ${num}` : '');
                if (!t || vistos.has(t)) continue;
                vistos.add(t);
                out.push({ titulo: t, detalle: [p.cod_postal, titulo(p.municipio)].filter(valido).join(' · '), lat: p.lat, lon: p.lon });
                if (out.length >= 8) break;
            }
            return out;
        } catch (_) { return []; }
    }
    function cerrarLista() { lista.hidden = true; input.setAttribute('aria-expanded', 'false'); activo = -1; }
    function pintarLista() {
        lista.innerHTML = items.length
            ? items.map((it, i) => `<button type="button" class="v3-resultado" role="option" data-i="${i}" aria-selected="${i === activo}">${escapar(it.titulo)}<small>${escapar(it.detalle)}</small></button>`).join('')
            : '<div class="v3-resultado-vacio">Sin resultados. Prueba con «Calle, número» o el nombre de un lugar.</div>';
        lista.hidden = false;
        input.setAttribute('aria-expanded', 'true');
    }
    function elegir(i) {
        const it = items[i];
        if (!it) return;
        cerrarLista();
        input.value = it.titulo;
        estado.ultimoLugar = { titulo: it.titulo, lat: it.lat, lon: it.lon };   // destino de «Cómo llegar»
        if (marcaBusqueda) map.removeLayer(marcaBusqueda);
        marcaBusqueda = L.marker([it.lat, it.lon], {
            icon: L.divIcon({ className: '', iconSize: [26, 32], iconAnchor: [13, 32],
                html: '<svg width="26" height="32" viewBox="0 0 24 24" fill="#dc2626" aria-hidden="true"><path d="M12 22s-8-7-8-12a8 8 0 0 1 16 0c0 5-8 12-8 12z"/><circle cx="12" cy="10" r="3" fill="#fff"/></svg>' }),
            title: it.titulo, keyboard: false,
        }).addTo(map);
        map.setView([it.lat, it.lon], Math.max(map.getZoom(), 18));
    }
    async function buscar() {
        const q = input.value.trim(), id = ++peticion;
        if (q.length < 2) { cerrarLista(); return; }
        const res = buscarPois(q).concat(await buscarDirecciones(q));
        if (id !== peticion) return;          // llegó otra pulsación mientras tanto
        items = res; activo = res.length ? 0 : -1;
        pintarLista();
    }
    input.addEventListener('input', () => { clearTimeout(temporizador); temporizador = setTimeout(buscar, 220); });
    input.addEventListener('keydown', e => {
        if (e.key === 'Enter') { e.preventDefault(); if (!lista.hidden && activo >= 0) elegir(activo); else buscar(); return; }
        if (e.key === 'Escape') {
            if (!lista.hidden) cerrarLista();
            else { input.value = ''; if (marcaBusqueda) { map.removeLayer(marcaBusqueda); marcaBusqueda = null; } }
            return;
        }
        if (lista.hidden || !items.length) return;
        if (e.key === 'ArrowDown') { activo = Math.min(items.length - 1, activo + 1); pintarLista(); e.preventDefault(); }
        if (e.key === 'ArrowUp') { activo = Math.max(0, activo - 1); pintarLista(); e.preventDefault(); }
    });
    lista.addEventListener('mousedown', e => {
        const el = e.target.closest('[data-i]');
        if (el) { e.preventDefault(); elegir(Number(el.dataset.i)); }
    });
    $('#v3-buscar-btn').addEventListener('click', () => { input.focus(); buscar(); });
    // Para Cómo llegar (v3-ruta.js): misma búsqueda y retirada de la marca del buscador
    window.v3BuscarLugares = async q => buscarPois(q).concat(await buscarDirecciones(q));
    window.v3QuitarMarcaBusqueda = () => { if (marcaBusqueda) { map.removeLayer(marcaBusqueda); marcaBusqueda = null; } };
    input.addEventListener('blur', () => setTimeout(cerrarLista, 150));

    // ── Cierres comunes ──────────────────────────────────────────────────────
    document.addEventListener('click', e => { if (!e.target.closest('.v3-bases-zona')) abrirBases(false); });
    document.addEventListener('keydown', e => {
        if (e.key !== 'Escape') return;
        // Con el diálogo de confirmación abierto, Esc solo lo cierra (sin elegir nada)
        if (_confirmar) { _confirmar(null); e.stopImmediatePropagation(); return; }
        abrirMenu(false);
        abrirBases(false);
    });

    // Administración visible solo para admin (el servidor también lo comprueba)
    document.addEventListener('v3:sesion', e => {
        $$('#v3-menu-lateral [data-solo-admin]').forEach(el => { el.hidden = e.detail.rol !== 'admin'; });
    });

    // ── Capas de datos (como v1) y parámetros ?capa=&sel= ───────────────────
    if (typeof cargarEnMapa === 'function') {
        cargarEnMapa('vias');
        Promise.resolve(cargarEnMapa('puntos')).then(() => window.v3RefrescarPois());
    }
    // /v3#historial (enlace «Ver mi historial» de Mi cuenta en otras páginas)
    if (location.hash === '#historial') setTimeout(() => abrirPanel('historial'), 0);
    const params = (window.GEORUTA_V3 && window.GEORUTA_V3.params) || {};
    if (params.capa_invalida) aviso('El enlace lleva una capa no válida', 'warning', 4500);
    if (params.capa) mostrarEnlaceCapa(params.capa === 'puntos' ? 'pois' : params.capa, params.sel || [], params.sel_recortada);

    // /v3?capa=<id>&sel=fid,fid… (enlaces de /tabla, fase 6a): se piden los objetos a
    // /api/tabla/capas/<id> (con el rol de quien abre el enlace), se resaltan en amarillo
    // y se encuadran. Sin sel, se encuadra la capa entera. El popup permite quitar el resalte.
    async function mostrarEnlaceCapa(capa, fids, recortada) {
        let r, d = {};
        try {
            r = await fetch(`/api/tabla/capas/${encodeURIComponent(capa)}`, { credentials: 'same-origin' });
            d = await r.json().catch(() => ({}));
        } catch (_) { r = null; }
        if (!r || !r.ok) { aviso((d && d.error) || `Capa «${capa}» no disponible en el mapa`, 'warning', 5000); return; }
        const nombre = (d.capa && d.capa.nombre) || capa;
        const pedidos = new Set(fids);
        const elegidos = fids.length ? d.features.filter(f => pedidos.has(f.id)) : d.features;
        if (!elegidos.length) { aviso(`Los objetos del enlace ya no están en «${nombre}»`, 'warning', 5000); return; }
        if (!map.getPane('v3Enlace')) map.createPane('v3Enlace').style.zIndex = 640;
        const grupo = L.layerGroup().addTo(map);
        const quitar = () => { map.closePopup(); map.removeLayer(grupo); };
        const popupDe = f => {
            const div = document.createElement('div');
            div.className = 'v3-pop';
            const filas = Object.entries(f.properties).filter(([, v]) => v !== null && v !== '').slice(0, 12)
                .map(([k, v]) => `<dt>${escapar(k)}</dt><dd>${escapar(v)}</dd>`).join('');
            div.innerHTML = `<div class="v3-pop-cab"><strong>${escapar(nombre)}</strong><span>fid ${escapar(f.id)}</span></div>
                <dl class="v3-pop-datos">${filas}</dl>
                <div class="v3-pop-acciones"><button type="button" data-accion="quitar-enlace">Quitar resaltado</button></div>`;
            div.addEventListener('click', e => { if (e.target.closest('[data-accion="quitar-enlace"]')) quitar(); });
            return div;
        };
        const comun = { pane: 'v3Enlace' };
        L.geoJSON(elegidos, {
            style: f => (/Polygon/.test(f.geometry && f.geometry.type)
                ? Object.assign({ color: '#121417', weight: 3, fillColor: '#facc15', fillOpacity: 0.4 }, comun)
                : Object.assign({ color: '#121417', weight: 9, opacity: 0.85 }, comun)),
            pointToLayer: (f, ll) => L.circleMarker(ll, Object.assign({ radius: 9, color: '#121417', weight: 3, fillColor: '#facc15', fillOpacity: 1 }, comun)),
            onEachFeature: (f, c) => c.bindPopup(() => popupDe(f), { className: 'v3-popup', minWidth: 220, maxWidth: 300 }),
        }).addTo(grupo);
        L.geoJSON(elegidos.filter(f => f.geometry && /LineString/.test(f.geometry.type)), {
            style: () => Object.assign({ color: '#facc15', weight: 5 }, comun),
            onEachFeature: (f, c) => c.bindPopup(() => popupDe(f), { className: 'v3-popup', minWidth: 220, maxWidth: 300 }),
        }).addTo(grupo);
        try { map.fitBounds(L.geoJSON(elegidos).getBounds(), { padding: [60, 60], maxZoom: 18 }); } catch (_) { /* geometría vacía */ }
        const n = fids.length ? elegidos.length : 0;
        aviso(n ? `${n} objeto(s) de «${nombre}» resaltados` + (recortada ? ' (el enlace traía más o alguno no válido)' : '')
            : `Capa «${nombre}» encuadrada`, 'info', 4000);
        window.v3EnlaceCapa = { capa, fids: elegidos.map(f => f.id), quitar };
    }

    console.info('[v3] Escritorio listo (fase 6a)');
})();
