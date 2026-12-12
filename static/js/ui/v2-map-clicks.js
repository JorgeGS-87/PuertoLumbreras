/**
 * v2-map-clicks.js — Interfaz v2.1: clics en el mapa al estilo Google Maps.
 * Solo lo carga index_v2.html (después de v2-enhancements.js).
 *
 *  A. Clic izquierdo: tarjeta «¿Qué hay aquí?» (#click-info-widget) con chincheta,
 *     también con el panel Cómo llegar abierto. Si ya está abierta, el clic la cierra.
 *  B. La tarjeta ofrece «Desde aquí» / «Hasta aquí»; clic en las coordenadas → copiar.
 *  C. Sin relleno secuencial: un clic solo fija un punto si se está esperando uno
 *     (botón 📍 o foco en el campo de origen/destino vacío).
 *  D. Clic derecho: menú contextual (desde aquí, hasta aquí, ¿qué hay aquí?, coordenadas).
 *  E. Marcadores de origen y destino arrastrables; si había ruta, se recalcula.
 *  F. Clic en un punto de interés: tarjeta con su nombre y tipo.
 *
 * Solo actúa con window._v2ClicsGM = true (lo define index_v2.html). route-manager.js y
 * map-widgets.js tienen salidas tempranas protegidas por esa misma variable; sin ella,
 * la v1 se comporta exactamente igual que antes.
 */
(function () {
    'use strict';
    if (!window._v2ClicsGM || typeof map === 'undefined' || typeof L === 'undefined') return;

    // ── Utilidades ───────────────────────────────────────────────────────────
    const $ = id => document.getElementById(id);
    const escapar = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const capitalizar = s => String(s || '').toLowerCase().replace(/(?:^|\s)\S/g, c => c.toUpperCase());
    const valido = v => v !== undefined && v !== null && v !== '' && v !== 'None' && v !== 'nan';
    const fmt = (ll, dec) => `${ll.lat.toFixed(dec)}, ${ll.lng.toFixed(dec)}`;
    const avisar = (msg, tipo) => { if (typeof showNotification === 'function') showNotification(msg, tipo); };

    // ── Estado ───────────────────────────────────────────────────────────────
    let _pin = null;            // chincheta de la tarjeta
    let _punto = null;          // latlng de la tarjeta abierta
    let _nombrePunto = null;    // nombre ya conocido (POI) para el campo de texto
    let _menu = null;           // menú contextual abierto
    let _snapClick = null;      // estado tomado en 'preclick', antes de que otros handlers lo cambien
    let _snapMenu = null;       // estado tomado antes del 'contextmenu' (event-manager cierra el polígono)
    let _tragarClic = false;    // el mousedown cerró el menú: ese clic no abre la tarjeta
    let _esperaPorFoco = null;  // 'origen' | 'destino' si la espera la activó el foco en un campo
    let _pulsadoEnMapa = false; // último pointerdown dentro del mapa

    /** Modos que tienen prioridad sobre la tarjeta y el menú. */
    function modoOcupado() {
        return !!(window._activeMapClickMode                                           // dibujando un evento
            || (typeof modoObstaculo !== 'undefined' && modoObstaculo)
            || (typeof modoPoi !== 'undefined' && modoPoi)
            || (typeof _moverObstaculoIdx !== 'undefined' && _moverObstaculoIdx !== null)  // moviendo un obstáculo
            || window._mobileMovingObstacle);
    }
    const esperandoPunto = () => !!(window._esperandoOrigen || window._esperandoDestino);
    const tarjetaAbierta = () => { const w = $('click-info-widget'); return !!w && w.style.display !== 'none'; };

    // ── Portapapeles ─────────────────────────────────────────────────────────
    async function copiar(texto) {
        try {
            await navigator.clipboard.writeText(texto);
        } catch (_) {
            const ta = document.createElement('textarea');
            ta.value = texto;
            ta.style.cssText = 'position:fixed;opacity:0;top:0;left:0;';
            document.body.appendChild(ta);
            ta.select();
            try { document.execCommand('copy'); } finally { ta.remove(); }
        }
        avisar(`📋 Coordenadas copiadas: ${texto}`, 'success');
    }

    // ── Tarjeta «¿Qué hay aquí?» ─────────────────────────────────────────────
    function quitarPin() { if (_pin) { map.removeLayer(_pin); _pin = null; } }

    function ponerPin(latlng) {
        quitarPin();
        _pin = L.marker(latlng, {
            icon: L.divIcon({
                className: '',
                html: '<div style="font-size:22px;filter:drop-shadow(1px 2px 3px rgba(0,0,0,.5));">📍</div>',
                iconSize: [22, 22], iconAnchor: [11, 22]
            }),
            zIndexOffset: 500,
            interactive: false
        }).addTo(map);
    }

    function fila(icono, label, valor) {
        if (!valor && valor !== 0) return '';
        return `<span style="color:#95a5a6;font-size:12px;">${icono} ${escapar(label)}</span>
                <span style="font-weight:500;">${escapar(valor)}</span>`;
    }

    function pintarDireccion(datos) {
        let titulo = '—', filas;
        if (datos) {
            titulo = `${capitalizar(datos.tipo_vial)} ${capitalizar(datos.nombre_via)}`.trim() || '—';
            filas = [
                fila('🛣️', 'Calle', titulo),
                fila('🔢', 'Número', valido(datos.numero) ? String(datos.numero).replace(/\.0$/, '') : '—'),
                fila('📮', 'C. Postal', valido(datos.cod_postal) ? datos.cod_postal : '—'),
                fila('🏙️', 'Municipio', capitalizar(datos.municipio) || '—'),
                fila('🗺️', 'Provincia', capitalizar(datos.provincia) || '—'),
            ].join('');
        } else {
            filas = '<span style="color:#aab0b7;grid-column:1/-1;font-size:12px;">Sin información de dirección en este punto</span>';
        }
        $('ciw-titulo').textContent = titulo;
        $('ciw-cuerpo').innerHTML = filas;
    }

    /** Abre la tarjeta en un punto; con `poi` (feature GeoJSON) muestra su nombre y tipo. */
    function abrirTarjeta(latlng, poi) {
        _punto = latlng;
        _nombrePunto = null;
        ponerPin(latlng);
        $('ciw-coords').textContent = fmt(latlng, 6);
        $('click-info-widget').style.display = 'block';

        if (poi) {
            const p = poi.properties || {};
            const nombre = [p.Nombre, p.nombre, p.name].find(valido) || 'Punto de interés';
            const tipo = [p.tipo, p.Tipo, p.type].find(valido);
            _nombrePunto = String(nombre);
            $('ciw-titulo').textContent = _nombrePunto;
            $('ciw-cuerpo').innerHTML =
                fila('🏷️', 'Tipo', tipo ? capitalizar(tipo) : 'Punto de interés') +
                (valido(p._capa) && p._capa !== tipo ? fila('🗂️', 'Capa', capitalizar(p._capa)) : '');
            return;
        }

        $('ciw-titulo').textContent = 'Buscando dirección...';
        $('ciw-cuerpo').innerHTML = '<span style="color:#aab0b7;grid-column:1/-1;font-size:12px;">⏳ Consultando...</span>';
        fetch(`/api/portal-por-coordenadas?lat=${latlng.lat}&lon=${latlng.lng}&radio=120`)
            .then(r => r.json())
            .then(d => { if (_punto === latlng) pintarDireccion(d && d.resultado || null); })
            .catch(() => { if (_punto === latlng) pintarDireccion(null); });
    }

    // cerrarClickWidget (botón ✕, clic fuera, tutorial…) también quita nuestra chincheta
    const _cerrarOriginal = window.cerrarClickWidget;
    window.cerrarClickWidget = function (mantenerChincheta) {
        if (typeof _cerrarOriginal === 'function') _cerrarOriginal.apply(this, arguments);
        else if ($('click-info-widget')) $('click-info-widget').style.display = 'none';
        if (!mantenerChincheta) quitarPin();
        _punto = null;
        _nombrePunto = null;
    };

    /** POI clicado (marcador de la capa de puntos de interés), o null. */
    function poiDeEvento(e) {
        const capa = window.puntosLayer;
        const destino = e.originalEvent && e.originalEvent.target;
        if (!capa || !destino || typeof capa.eachLayer !== 'function') return null;
        let hallado = null;
        capa.eachLayer(l => { if (!hallado && l._path === destino && l.feature) hallado = l; });
        return hallado ? { layer: hallado, feature: hallado.feature, latlng: hallado.getLatLng() } : null;
    }

    // ── Fijar origen / destino («Desde aquí» / «Hasta aquí») ────────────────
    function limpiarRutaDibujada() {
        if (typeof rutaLayer !== 'undefined' && rutaLayer) { map.removeLayer(rutaLayer); rutaLayer = null; }
        if (window._rutaLayerBordeEmergencia) { map.removeLayer(window._rutaLayerBordeEmergencia); window._rutaLayerBordeEmergencia = null; }
        (window.segmentosBloqueadosCapas || []).forEach(c => map.removeLayer(c));
        window.segmentosBloqueadosCapas = [];
        const res = $('msw-resultados-ruta'); if (res) res.style.display = 'none';
    }

    function cancelarEspera() {
        window._esperandoOrigen = window._esperandoDestino = false;
        _esperaPorFoco = null;
        if (typeof ocultarInstruccion === 'function') ocultarInstruccion();
        $('map')?.classList.remove('cursor-origen', 'cursor-destino');
    }

    function fijar(tipo, latlng, nombre) {
        if (typeof mostrarMswPanel === 'function') mostrarMswPanel();
        modoActual = 'ruta';
        if (!window.camposRutaConfigurados && window.currentViasGeoJSON?.features?.length
            && typeof autodetectarCamposRuta === 'function') autodetectarCamposRuta(window.currentViasGeoJSON);
        if (typeof modoObstaculo !== 'undefined' && modoObstaculo && typeof desactivarModoObstaculo === 'function') desactivarModoObstaculo();
        if (window._activeMapClickMode && typeof desactivarModoEvento === 'function') desactivarModoEvento();
        cancelarEspera();
        limpiarRutaDibujada();

        const ll = L.latLng(latlng.lat, latlng.lng);
        if (nombre) ll._v2nombre = nombre;          // si no, v2-enhancements busca la calle
        if (tipo === 'origen') {
            if (marcadorOrigen) map.removeLayer(marcadorOrigen);
            puntoOrigen = ll;
            marcadorOrigen = L.marker(ll, { icon: crearIconoMarcador('📍') }).addTo(map);
        } else {
            if (marcadorDestino) map.removeLayer(marcadorDestino);
            puntoDestino = ll;
            marcadorDestino = L.marker(ll, { icon: crearIconoMarcador('🎯') }).addTo(map);
        }
        window.cerrarClickWidget();
        cerrarMenu();
        if (typeof _actualizarLabels === 'function') _actualizarLabels();
        if (typeof window._actualizarLabelsMsw === 'function') window._actualizarLabelsMsw();

        if (puntoOrigen && puntoDestino) {
            map.fitBounds(L.latLngBounds([puntoOrigen, puntoDestino]), { padding: [90, 90], maxZoom: 17 });
            avisar(tipo === 'origen' ? '📍 Origen fijado. Pulsa «Calcular ruta»' : '🎯 Destino fijado. Pulsa «Calcular ruta»', 'success');
        } else {
            avisar(tipo === 'origen' ? '📍 Origen fijado. Elige ahora el destino' : '🎯 Destino fijado. Elige ahora el origen', 'success');
        }
    }

    window.v2DesdeAqui = function () { if (_punto) fijar('origen', _punto, _nombrePunto); };
    window.v2HastaAqui = function () { if (_punto) fijar('destino', _punto, _nombrePunto); };

    // ── Clic izquierdo ───────────────────────────────────────────────────────
    map.on('preclick', function () {
        _snapClick = { ocupado: modoOcupado() || esperandoPunto(), tarjeta: tarjetaAbierta() };
    });

    map.on('click', function (e) {
        const s = _snapClick || { ocupado: modoOcupado() || esperandoPunto(), tarjeta: tarjetaAbierta() };
        _snapClick = null;
        _esperaPorFoco = null;
        if (_tragarClic) { _tragarClic = false; return; }
        if (s.ocupado) return;                                                  // otro modo o route-manager ya lo usó
        if (e.originalEvent?.target?.closest?.('.map-controls, .leaflet-control')) return;
        if (s.tarjeta) { window.cerrarClickWidget(); return; }                  // segundo clic: cerrar

        const poi = poiDeEvento(e);
        if (poi) {
            if (poi.layer.closePopup) poi.layer.closePopup();
            abrirTarjeta(poi.latlng, poi.feature);
            return;
        }
        abrirTarjeta(e.latlng);
    });

    // ── Clic derecho: menú contextual ────────────────────────────────────────
    function cerrarMenu() { if (_menu) { _menu.remove(); _menu = null; } }

    function abrirMenu(e) {
        cerrarMenu();
        const latlng = e.latlng;
        const coords = fmt(latlng, 5);
        _menu = document.createElement('div');
        _menu.className = 'v2-ctxmenu';
        _menu.setAttribute('role', 'menu');
        _menu.innerHTML = `
            <button type="button" role="menuitem" data-acc="desde">Cómo llegar desde aquí</button>
            <button type="button" role="menuitem" data-acc="hasta">Cómo llegar hasta aquí</button>
            <button type="button" role="menuitem" data-acc="info">¿Qué hay aquí?</button>
            <div class="v2-ctxmenu-sep"></div>
            <button type="button" role="menuitem" data-acc="copiar" class="v2-ctxmenu-coords" title="Copiar coordenadas">${coords}</button>`;
        document.body.appendChild(_menu);

        // En la posición del cursor, sin salirse de la ventana
        const oe = e.originalEvent || {};
        let x = oe.clientX ?? 0, y = oe.clientY ?? 0;
        const r = _menu.getBoundingClientRect();
        if (x + r.width > window.innerWidth - 4) x = window.innerWidth - r.width - 4;
        if (y + r.height > window.innerHeight - 4) y = window.innerHeight - r.height - 4;
        _menu.style.left = Math.max(4, x) + 'px';
        _menu.style.top = Math.max(4, y) + 'px';

        _menu.addEventListener('contextmenu', ev => ev.preventDefault());
        _menu.addEventListener('click', ev => {
            ev.stopPropagation();          // que el «clic fuera» de map-widgets no cierre la tarjeta recién abierta
            const b = ev.target.closest('button[data-acc]');
            if (!b) return;
            const acc = b.dataset.acc;
            cerrarMenu();
            if (acc === 'desde') fijar('origen', latlng);
            else if (acc === 'hasta') fijar('destino', latlng);
            else if (acc === 'info') { window.cerrarClickWidget(); abrirTarjeta(latlng); }
            else if (acc === 'copiar') copiar(coords);
        });
    }

    // Se toma el estado ANTES de que event-manager.js procese el clic derecho
    document.addEventListener('contextmenu', function () { _snapMenu = modoOcupado(); }, true);

    map.on('contextmenu', function (e) {
        const ocupado = _snapMenu !== null ? _snapMenu : modoOcupado();
        _snapMenu = null;
        if (ocupado) return;
        abrirMenu(e);
    });

    document.addEventListener('keydown', e => { if (e.key === 'Escape') cerrarMenu(); });
    document.addEventListener('pointerdown', function (e) {
        const t = e.target;
        _pulsadoEnMapa = !!(t && t.closest && t.closest('#map') && !t.closest('.leaflet-control'));
        _tragarClic = false;
        if (_menu && !_menu.contains(t)) {
            cerrarMenu();
            if (_pulsadoEnMapa && e.button === 0) _tragarClic = true;  // este clic solo cierra el menú
        }
    }, true);
    map.on('movestart zoomstart', cerrarMenu);

    // ── Coordenadas de la tarjeta: clic = copiar ─────────────────────────────
    const ciwCoords = $('ciw-coords');
    if (ciwCoords) {
        ciwCoords.title = 'Copiar coordenadas';
        ciwCoords.addEventListener('click', e => {
            e.stopPropagation();
            const t = ciwCoords.textContent.trim();
            if (t) copiar(t);
        });
    }

    // ── Foco en un campo vacío = esperar ese punto en el mapa ────────────────
    const tipoDeCampo = el => el && el.id === 'v2-origen-input' ? 'origen' : el && el.id === 'v2-destino-input' ? 'destino' : null;

    document.addEventListener('focusin', function (e) {
        const tipo = tipoDeCampo(e.target);
        if (!tipo || e.target.value.trim()) return;
        if (tipo === 'origen' ? puntoOrigen : puntoDestino) return;
        if (typeof modoObstaculo !== 'undefined' && modoObstaculo && typeof desactivarModoObstaculo === 'function') desactivarModoObstaculo();
        if (window._activeMapClickMode && typeof desactivarModoEvento === 'function') desactivarModoEvento();
        modoActual = 'ruta';
        window._esperandoOrigen = tipo === 'origen';
        window._esperandoDestino = tipo === 'destino';
        _esperaPorFoco = tipo;
        if (tipo === 'origen' && typeof mostrarInstruccionOrigen === 'function') mostrarInstruccionOrigen();
        if (tipo === 'destino' && typeof mostrarInstruccionDestino === 'function') mostrarInstruccionDestino();
    });

    document.addEventListener('focusout', function (e) {
        const tipo = tipoDeCampo(e.target);
        if (!tipo || _esperaPorFoco !== tipo) return;
        if (_pulsadoEnMapa) return;                 // el foco se va al mapa: el clic fijará el punto
        const sigue = tipo === 'origen' ? window._esperandoOrigen : window._esperandoDestino;
        if (sigue) cancelarEspera(); else _esperaPorFoco = null;
    });

    // ── Marcadores de origen y destino arrastrables ──────────────────────────
    function hacerArrastrable(marker, tipo) {
        if (!marker || marker._v2drag || !marker.dragging) return;
        marker._v2drag = true;
        marker.dragging.enable();
        marker.on('dragstart', cerrarMenu);
        marker.on('dragend', function () {
            if ((tipo === 'origen' ? marcadorOrigen : marcadorDestino) !== marker) return;
            const p = marker.getLatLng();
            const ll = L.latLng(p.lat, p.lng);         // sin _v2nombre: v2-enhancements busca la calle
            const habiaRuta = typeof rutaLayer !== 'undefined' && !!rutaLayer;
            if (tipo === 'origen') puntoOrigen = ll; else puntoDestino = ll;
            if (typeof _actualizarLabels === 'function') _actualizarLabels();
            if (typeof window._actualizarLabelsMsw === 'function') window._actualizarLabelsMsw();
            if (habiaRuta && puntoOrigen && puntoDestino && typeof window.msw_lanzarCalculo === 'function') {
                window.msw_lanzarCalculo();
            }
        });
    }

    function revisarMarcadores() {
        if (typeof marcadorOrigen !== 'undefined') hacerArrastrable(marcadorOrigen, 'origen');
        if (typeof marcadorDestino !== 'undefined') hacerArrastrable(marcadorDestino, 'destino');
    }
    // El marcador se asigna a marcadorOrigen/Destino justo después de addTo(map)
    map.on('layeradd', e => { if (e.layer instanceof L.Marker) queueMicrotask(revisarMarcadores); });
    revisarMarcadores();

    console.info(`[v${window.GEORUTA_UI_VERSION || '2.1'}] Clics al estilo Google Maps activos`);
})();
