/**
 * v3-eventos.js — Eventos de la v3 (fase 3): zonas con horario que penalizan las
 * vías de dentro. Solo admin, como en v1 (la interfaz lo oculta al resto; los
 * endpoints de importar y exportar ya exigen admin en el servidor).
 *
 * Fase 6a: se guardan en el servidor (/api/eventos-compartidos). Los crea, cambia
 * y borra el admin; los ven todos (también el invitado) y cuentan en las rutas de
 * todos. Los cambios llegan por socket (evento_nuevo / _actualizado / _eliminado /
 * eventos_vaciados). La v1 sigue con sus eventos en la memoria del navegador.
 *
 * Modo Eventos (acento verde): clic → vértice; clic derecho o «Cerrar zona» (con
 * 3 o más) → formulario «Nuevo evento» (nombre, fecha, hora, horas y nivel).
 * Popup con los datos y Eliminar; lista con centrar y borrar.
 *
 * Para v3-ruta.js: v3EventosRuta() devuelve los polígonos ([lat, lon]) con su
 * horario (hora local, 'AAAA-MM-DDTHH:MM'); el servidor solo aplica los que están
 * activos a la hora de salida. v3InfoEvento(id) da nombre y si está oculto.
 */
(function () {
    'use strict';
    if (typeof map === 'undefined' || typeof L === 'undefined') return;

    const $ = (sel, raiz) => (raiz || document).querySelector(sel);
    const aviso = (t, tipo, ms) => window.v3Aviso?.(t, tipo, ms);
    const escapar = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const pad = n => String(n).padStart(2, '0');
    const OBSTR = { 1: 0.33, 2: 0.67, 3: 0.99 };          // = NIVELES_EVENTO de event-manager.js (v1)
    const NIV = window.v3Niveles;
    const VERDE = '#15803d';
    const MAX_VERTICES = 500;                              // = MAX_VERTICES_EVENTO de rutas_bp.py

    const st = window.v3EventosEstado = {
        eventos: [], vertices: [], formulario: false, enModo: false, nivelNuevo: 1,
        visible: window.v3Estado?.chips?.eventos !== false,
    };
    const esAdmin = () => (window.v3Sesion || {}).rol === 'admin';
    const API = '/api/eventos-compartidos';
    const fechaLocal = t => new Date(`${t}:00`);          // 'AAAA-MM-DDTHH:MM' en hora local
    async function pedir(url, opciones) {
        let r, d = {};
        try {
            r = await fetch(url, Object.assign({ credentials: 'same-origin', headers: { 'Content-Type': 'application/json' } }, opciones || {}));
            d = await r.json().catch(() => ({}));
        } catch (_) { return { ok: false, error: 'Sin conexión con el servidor' }; }
        return r.ok ? Object.assign({ ok: true }, d) : { ok: false, error: d.error || `Error ${r.status}` };
    }
    const textoFecha = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
    const fmtCorto = d => `${pad(d.getDate())}/${pad(d.getMonth() + 1)} · ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    const fmtHoras = h => (Number.isInteger(h) ? h : String(h).replace('.', ',')) + ' h';
    const activo = (ev, f) => f >= ev.inicio && f < ev.fin;

    // ── Capas ────────────────────────────────────────────────────────────────
    const grupo = L.layerGroup();
    const dibujo = L.layerGroup().addTo(map);             // zona a medias (siempre visible)
    function pintarCapa() {
        if (st.visible && !map.hasLayer(grupo)) grupo.addTo(map);
        if (!st.visible && map.hasLayer(grupo)) map.removeLayer(grupo);
    }

    function dibujarEvento(ev) {
        ev.capa.clearLayers();
        const color = NIV[ev.nivel].color;
        ev.poligono = L.polygon(ev.vertices, { color, weight: 2.5, opacity: 0.9, fillColor: color, fillOpacity: 0.18 }).addTo(ev.capa);
        // El clic sigue llegando al mapa (vértices, barreras, origen/destino); el popup
        // solo se abre si no hay un modo ni un «Mover» esperando ese clic
        ev.poligono.on('click', e => { if (!window.v3CapturaClic?.()) abrirPopup(ev, e.latlng); });
        L.marker(ev.poligono.getBounds().getCenter(), { interactive: false, keyboard: false,
            icon: L.divIcon({ className: 'v3-ev-etq', iconSize: null,
                html: `<span style="border-color:${color}">${escapar(ev.nombre)}</span>` }) }).addTo(ev.capa);
    }

    function abrirPopup(ev, latlng) {
        L.popup({ className: 'v3-popup', autoPanPaddingTopLeft: [20, 80], autoPanPaddingBottomRight: [390, 20], minWidth: 230, maxWidth: 280 })
            .setLatLng(latlng || ev.poligono.getBounds().getCenter()).setContent(popup(ev)).openOn(map);
    }
    function popup(ev) {
        const div = document.createElement('div');
        div.className = 'v3-pop';
        const ahora = new Date();
        const est = activo(ev, ahora) ? 'Activo ahora' : (ahora < ev.inicio ? 'Programado' : 'Terminado');
        const cambio = ev.modificadoPor ? `<dt>Cambio</dt><dd>${escapar(ev.modificadoPor)}</dd>` : '';
        div.innerHTML = `
            <div class="v3-pop-cab"><strong>${escapar(ev.nombre)}</strong><span>${est}</span></div>
            <dl class="v3-pop-datos">
                <dt>Inicio</dt><dd>${fmtCorto(ev.inicio)}</dd>
                <dt>Fin</dt><dd>${fmtCorto(ev.fin)}</dd>
                <dt>Duración</dt><dd>${fmtHoras(ev.duracion)}</dd>
                <dt>Impacto</dt><dd><b style="color:${NIV[ev.nivel].color}">${NIV[ev.nivel].nombre}</b> · ${NIV[ev.nivel].efecto}</dd>
                <dt>Autor</dt><dd>${escapar(ev.autor || '—')}</dd>${cambio}
            </dl>
            ${esAdmin() ? '<div class="v3-pop-acciones"><button type="button" data-accion="editar">Editar</button><button type="button" class="peligro" data-accion="eliminar">Eliminar evento</button></div>' : ''}`;
        div.addEventListener('click', e => {
            if (e.target.closest('[data-accion="eliminar"]')) eliminar(ev);
            else if (e.target.closest('[data-accion="editar"]')) { map.closePopup(); editar(ev); }
        });
        return div;
    }

    // Evento tal como lo devuelve el servidor → evento del mapa (se sustituye si ya está)
    function ponerEvento(d, lote) {
        let ev = st.eventos.find(x => x.id === d.id);
        if (!ev) {
            ev = { id: d.id, uid: 'e' + d.id, capa: L.layerGroup() };
            st.eventos.push(ev);
            grupo.addLayer(ev.capa);
        }
        Object.assign(ev, { nombre: d.nombre, inicio: fechaLocal(d.inicio), duracion: d.duracion, nivel: d.nivel,
            vertices: d.vertices, autor: d.autor, modificadoPor: d.modificado_por || null });
        ev.fin = new Date(ev.inicio.getTime() + ev.duracion * 3600000);
        dibujarEvento(ev);
        if (!lote) cambiado();
        return ev;
    }
    function quitarEvento(id) {
        const i = st.eventos.findIndex(x => x.id === id);
        if (i < 0) return;
        const [ev] = st.eventos.splice(i, 1);
        grupo.removeLayer(ev.capa);
        map.closePopup();
        cambiado();
    }
    async function cargar() {
        const r = await pedir(API);
        if (!r.ok || !Array.isArray(r.eventos)) return;
        const vistos = new Set(r.eventos.map(d => d.id));
        st.eventos.filter(ev => !vistos.has(ev.id)).forEach(ev => grupo.removeLayer(ev.capa));
        st.eventos = st.eventos.filter(ev => vistos.has(ev.id));
        r.eventos.forEach(d => ponerEvento(d, true));
        cambiado();
    }
    async function eliminar(ev) {
        map.closePopup();
        const c = await window.v3Confirmar(`Eliminar «${ev.nombre}»`, 'El evento se borra para todos los usuarios y deja de contar en sus rutas.',
            [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Eliminar', tipo: 'peligro' }]);
        if (c !== 'si') return;
        const r = await pedir(`${API}/${ev.id}`, { method: 'DELETE' });
        if (!r.ok) { aviso(r.error, 'error', 4500); if (/ya no existe/.test(r.error)) quitarEvento(ev.id); return; }
        quitarEvento(ev.id);
        aviso(`Evento «${ev.nombre}» eliminado`);
    }
    async function limpiar() {
        if (!st.eventos.length) return;
        const c = await window.v3Confirmar('Borrar los eventos', `Se borrarán los ${st.eventos.length} eventos para todos los usuarios.`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Borrar', tipo: 'peligro' }]);
        if (c !== 'si') return;
        const r = await pedir(`${API}?todos=1`, { method: 'DELETE' });
        if (!r.ok) { aviso(r.error, 'error', 4500); return; }
        map.closePopup();
        grupo.clearLayers();
        st.eventos = [];
        cambiado();
    }
    function cambiado() {
        pintarLista();
        document.dispatchEvent(new CustomEvent('v3:incidencias', { detail: { tipo: 'eventos' } }));
    }

    // ── Dibujo de la zona ────────────────────────────────────────────────────
    function pintarDibujo() {
        dibujo.clearLayers();
        const v = st.vertices;
        if (v.length >= 2) {
            L.polygon(v, { color: VERDE, weight: 2, dashArray: '6 5', fillColor: VERDE, fillOpacity: 0.12, interactive: false }).addTo(dibujo);
        }
        v.forEach(p => L.circleMarker(p, { radius: 6, color: VERDE, weight: 3, fillColor: '#fff', fillOpacity: 1, interactive: false }).addTo(dibujo));
        pintarBanda();
    }
    function descartarDibujo() {
        st.vertices = [];
        cerrarFormulario();
        dibujo.clearLayers();
    }

    const ICONO_BANDA = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 21V4M4 4h12l-2 4 2 4H4"/></svg>';
    function pintarBanda() {
        if (!st.enModo) return;
        const n = st.vertices.length;
        $('#v3-banda-icono').innerHTML = ICONO_BANDA;
        $('#v3-banda-texto').textContent = st.formulario ? 'Completa los datos del evento'
            : (n === 0 ? 'Haz clic para marcar la zona del evento'
                : (n < 3 ? `Sigue marcando vértices (${n})` : 'Clic derecho o «Cerrar zona» para terminar'));
        $('#v3-cerrar-zona').hidden = !(n >= 3 && !st.formulario);
        $('#v3-banda-modo').hidden = false;
    }

    map.on('click', e => {
        if (!st.enModo || st.formulario) return;
        if (st.vertices.length >= MAX_VERTICES) { aviso(`Como mucho ${MAX_VERTICES} vértices por zona`, 'warning'); return; }
        st.vertices.push([e.latlng.lat, e.latlng.lng]);
        pintarDibujo();
    });
    map.on('contextmenu', () => {
        if (!st.enModo || st.formulario) return;
        if (st.vertices.length < 3) { aviso('Marca al menos 3 vértices para cerrar la zona', 'warning'); return; }
        abrirFormulario();
    });
    $('#v3-cerrar-zona').addEventListener('click', () => { if (st.enModo && st.vertices.length >= 3) abrirFormulario(); });

    // ── Formulario «Nuevo evento» ────────────────────────────────────────────
    const caja = $('#v3-form-evento'), form = $('#v3-fe-form'), errorEl = $('#v3-fe-error');
    L.DomEvent.disableClickPropagation(caja);
    L.DomEvent.disableScrollPropagation(caja);

    // Sin argumento: nuevo evento con la zona dibujada. Con un evento: editar sus datos (no la zona).
    function abrirFormulario(ev) {
        st.formulario = true;
        st.editando = ev || null;
        const ref = ev ? ev.inicio : new Date();
        form.nombre.value = ev ? ev.nombre : '';
        form.fecha.value = textoFecha(ref).slice(0, 10);
        form.hora.value = textoFecha(ref).slice(11);
        form.horas.value = ev ? ev.duracion : 2;
        if (ev) st.nivelNuevo = ev.nivel;
        $('#v3-fe-titulo').textContent = ev ? 'Editar evento' : 'Nuevo evento';
        form.querySelector('[type="submit"]').textContent = ev ? 'Guardar cambios' : 'Crear evento';
        errorEl.hidden = true;
        window.v3PintarNiveles($('#v3-fe-niveles'), st.nivelNuevo, n => { st.nivelNuevo = n; });
        caja.hidden = false;
        pintarBanda();
        form.nombre.focus();
    }
    function cerrarFormulario() {
        st.formulario = false;
        st.editando = null;
        caja.hidden = true;
        pintarBanda();
    }
    function editar(ev) {
        if (!esAdmin()) return;
        abrirFormulario(ev);
    }
    function error(campo, texto) {
        errorEl.textContent = texto;
        errorEl.hidden = false;
        if (campo) campo.focus();
    }
    let enviando = false;
    form.addEventListener('submit', async e => {
        e.preventDefault();
        if (enviando) return;
        const nombre = form.nombre.value.trim(), horas = parseFloat(String(form.horas.value).replace(',', '.'));
        if (!nombre) return error(form.nombre, 'Escribe un nombre para el evento.');
        if (!form.fecha.value) return error(form.fecha, 'Elige la fecha del evento.');
        const inicio = new Date(`${form.fecha.value}T${form.hora.value || '00:00'}:00`);
        if (isNaN(inicio)) return error(form.hora, 'La fecha o la hora no son válidas.');
        if (!(horas > 0) || horas > 720) return error(form.horas, 'La duración debe estar entre 0,5 y 720 horas.');
        const editando = st.editando;
        if (!editando && st.vertices.length < 3) return error(null, 'La zona necesita al menos 3 vértices.');
        const datos = { nombre, inicio: textoFecha(inicio), duracion: horas, nivel: st.nivelNuevo };
        enviando = true;
        const r = editando
            ? await pedir(`${API}/${editando.id}`, { method: 'PATCH', body: JSON.stringify(datos) })
            : await pedir(API, { method: 'POST', body: JSON.stringify(Object.assign(datos, { vertices: st.vertices.slice() })) });
        enviando = false;
        if (!r.ok) return error(null, r.error);
        const ev = ponerEvento(r.evento);
        if (editando) { cerrarFormulario(); aviso(`Evento «${nombre}» guardado`); return; }
        descartarDibujo();
        pintarBanda();
        const cuando = activo(ev, new Date()) ? 'activo ahora' : `desde el ${fmtCorto(ev.inicio)}`;
        aviso(`Evento «${nombre}» creado (${NIV[ev.nivel].nombre}, ${cuando})`, 'info', 3500);
    });
    form.nombre.addEventListener('input', () => { errorEl.hidden = true; });
    caja.addEventListener('click', e => {
        if (!e.target.closest('[data-accion="cancelar-evento"]')) return;
        if (st.editando) cerrarFormulario(); else { descartarDibujo(); pintarBanda(); }
    });
    caja.addEventListener('keydown', e => {
        if (e.key !== 'Escape') return;
        e.stopPropagation();
        if (st.editando) cerrarFormulario(); else { descartarDibujo(); pintarBanda(); }
    });

    // ── Modo Eventos ─────────────────────────────────────────────────────────
    function entrarModo() {
        if (!esAdmin()) {                          // la interfaz no lo ofrece; por si se llega igualmente
            aviso('Solo el administrador puede crear eventos', 'warning');
            window.v3Modos.salir();
            return;
        }
        st.enModo = true;
        window.v3ActivarChip?.('eventos');
        map.getContainer().classList.add('v3-cursor-cruz');
        $('#v3-flot-ev').hidden = false;
        pintarLista();
        pintarBanda();
    }
    // Salir con una zona a medias: menos de 3 vértices se descarta sin preguntar
    async function salirModo() {
        if (st.enModo && (st.formulario || st.vertices.length >= 3)) {
            const r = await window.v3Confirmar('¿Descartar la zona a medias?',
                'La zona del evento que estás dibujando todavía no se ha creado.',
                [{ id: 'seguir', texto: 'Seguir dibujando' }, { id: 'descartar', texto: 'Descartar', tipo: 'peligro' }]);
            if (r !== 'descartar') { (st.formulario ? form.nombre : map.getContainer()).focus?.(); return false; }
        }
        descartarDibujo();
        st.enModo = false;
        map.getContainer().classList.remove('v3-cursor-cruz');
        $('#v3-flot-ev').hidden = true;
        $('#v3-banda-modo').hidden = true;
        $('#v3-cerrar-zona').hidden = true;
        return true;
    }
    window.v3Modos?.registrar('eventos', salirModo);
    document.addEventListener('v3:modo', e => { if (e.detail === 'eventos' && !st.enModo) entrarModo(); });
    $('#v3-terminar-modo').addEventListener('click', () => { if (st.enModo) window.v3Modos.salir(); });
    document.addEventListener('keydown', e => {
        if (e.key !== 'Escape' || !st.enModo || st.formulario) return;
        if (e.target.closest?.('input, select, textarea')) return;
        window.v3Modos.salir();
    });
    // Al dejar de ser admin (cerrar sesión), fuera del modo y sin eventos a la vista
    document.addEventListener('v3:sesion', () => {
        if (!esAdmin() && st.enModo) { descartarDibujo(); window.v3Modos.salir(); }
    });

    // ── Lista ────────────────────────────────────────────────────────────────
    const panel = $('#v3-flot-ev'), listaEl = $('#v3-flot-ev-lista');
    function pintarLista() {
        $('#v3-flot-ev-n').textContent = st.eventos.length;
        listaEl.innerHTML = st.eventos.length ? st.eventos.map(ev => {
            const n = escapar(ev.nombre);
            return `<div class="v3-flot-fila" data-uid="${ev.uid}">
                <button type="button" class="v3-flot-item" data-accion="ver"><i style="background:${NIV[ev.nivel].color}"></i>
                    <span><strong>${n}</strong><small>${fmtCorto(ev.inicio)} · ${fmtHoras(ev.duracion)} · ${NIV[ev.nivel].nombre}</small></span></button>
                <button type="button" class="v3-flot-ico peligro v3-hov" data-accion="eliminar" aria-label="Eliminar ${n}" title="Eliminar">${window.v3SvgBorrar || '✕'}</button>
            </div>`;
        }).join('') : '<div class="v3-flot-vacio">Sin eventos. Marca la zona en el mapa con clics y ciérrala con clic derecho.</div>';
    }
    function ver(ev) {
        window.v3ActivarChip?.('eventos');
        map.fitBounds(ev.poligono.getBounds(), { padding: [60, 60], maxZoom: 18 });
        setTimeout(() => abrirPopup(ev), 50);
    }
    listaEl.addEventListener('click', e => {
        const b = e.target.closest('[data-accion]'), fila = e.target.closest('[data-uid]');
        const ev = fila && st.eventos.find(x => x.uid === fila.dataset.uid);
        if (!b || !ev) return;
        if (b.dataset.accion === 'ver') ver(ev); else eliminar(ev);
    });
    panel.addEventListener('click', e => {
        const b = e.target.closest('.v3-flot-pie [data-accion]');
        if (!b) return;
        if (b.dataset.accion === 'limpiar-ev') limpiar();
        else if (b.dataset.accion === 'exportar-ev') exportar();
        else if (b.dataset.accion === 'importar-ev') $('#v3-archivo-ev').click();
    });
    L.DomEvent.disableClickPropagation(panel);
    L.DomEvent.disableScrollPropagation(panel);

    // ── Chip Eventos ─────────────────────────────────────────────────────────
    document.addEventListener('v3:chips', e => {
        const v = e.detail.eventos !== false;
        if (v === st.visible) return;
        st.visible = v;
        if (!v) map.closePopup();
        pintarCapa();
        document.dispatchEvent(new CustomEvent('v3:incidencias', { detail: { tipo: 'visibilidad' } }));
    });

    // ── Para Cómo llegar (v3-ruta.js) ────────────────────────────────────────
    window.v3EventosRuta = () => st.eventos.map(ev => ({
        id: ev.uid, nombre: ev.nombre, vertices: ev.vertices, nivel: ev.nivel, obstruccion: OBSTR[ev.nivel],
        inicio: textoFecha(ev.inicio), fin: textoFecha(ev.fin) }));
    window.v3InfoEvento = id => {
        const ev = st.eventos.find(x => x.uid === id);
        return ev ? { etiqueta: ev.nombre, nivel: ev.nivel, nombreNivel: NIV[ev.nivel].nombre,
            cuando: `${fmtCorto(ev.inicio)} · ${fmtHoras(ev.duracion)}`, oculto: !st.visible, ver: () => ver(ev) } : null;
    };

    // ── Exportar e importar (endpoints de v1, solo admin) ────────────────────
    // afluencia viaja como porcentaje entero (33, 67, 99): el servidor la guarda como entero
    async function exportar() {
        if (!st.eventos.length) { aviso('No hay eventos que exportar'); return; }
        const f = await window.v3Confirmar('Exportar eventos', `${st.eventos.length} evento(s). Elige el formato:`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'shp', texto: 'Shapefile (ZIP)' }, { id: 'gpkg', texto: 'GeoPackage', tipo: 'principal' }]);
        if (f !== 'shp' && f !== 'gpkg') return;
        await window.v3Descargar('/api/exportar-eventos', { formato: f, eventos: st.eventos.map(ev => ({
            nombre: ev.nombre, vertices: ev.vertices.map(([la, lo]) => [lo, la]),
            fecha_inicio: textoFecha(ev.inicio), fecha_fin: textoFecha(ev.fin),
            afluencia: Math.round(OBSTR[ev.nivel] * 100), duracion: ev.duracion })) }, f === 'shp' ? 'eventos.zip' : 'eventos.gpkg');
    }

    function nivelDeAfluencia(a) {
        let v = Number(a);
        if (!isFinite(v)) return 1;
        if (v > 1) v /= 100;                           // porcentaje
        let mejor = 1, dist = Infinity;
        for (const n of [1, 2, 3]) { const d = Math.abs(OBSTR[n] - v); if (d < dist) { dist = d; mejor = n; } }
        return mejor;
    }
    function fechaDe(texto) {
        const d = new Date(String(texto || '').trim().replace(' ', 'T'));
        return isNaN(d) ? null : d;
    }

    $('#v3-archivo-ev').addEventListener('change', async e => {
        const archivo = e.target.files && e.target.files[0];
        e.target.value = '';
        if (!archivo) return;
        const fd = new FormData();
        fd.append('file', archivo);
        let r, d = {};
        try {
            r = await fetch('/api/importar-eventos', { method: 'POST', body: fd, credentials: 'same-origin' });
            d = await r.json();
        } catch (_) { r = null; }
        if (!r || !r.ok || !Array.isArray(d.eventos)) { aviso((d && d.error) || 'No se pudo leer el archivo', 'error', 4500); return; }
        const ahora = new Date();
        const items = d.eventos.map(x => {
            const verts = (x.vertices || []).map(p => [Number(p[1]), Number(p[0])]).filter(p => isFinite(p[0]) && isFinite(p[1]));
            if (verts.length > 3 && verts[0][0] === verts[verts.length - 1][0] && verts[0][1] === verts[verts.length - 1][1]) verts.pop();
            const inicio = fechaDe(x.fecha_inicio) || ahora, fin = fechaDe(x.fecha_fin);
            let horas = Number(x.duracion);
            if (fin && fin > inicio) horas = (fin - inicio) / 3600000;
            if (!(horas > 0)) horas = 1;
            return { nombre: String(x.nombre || 'Evento importado').slice(0, 120), inicio, duracion: Math.round(horas * 100) / 100,
                nivel: nivelDeAfluencia(x.afluencia), vertices: verts.slice(0, MAX_VERTICES) };
        }).filter(x => x.vertices.length >= 3);
        if (!items.length) { aviso('El archivo no tiene zonas válidas', 'warning'); return; }
        // Los eventos no tienen ID: se comprueba el nombre
        const usados = new Set(st.eventos.map(ev => ev.nombre));
        const repetidos = items.filter((x, i) => usados.has(x.nombre) || items.findIndex(y => y.nombre === x.nombre) !== i).length;
        let decision = 'renombrar';
        if (repetidos) {
            decision = await window.v3Confirmar('Nombres repetidos',
                `${repetidos} de los ${items.length} eventos del archivo tienen un nombre que ya existe (o se repite en el archivo).`,
                [{ id: 'cancelar', texto: 'Cancelar' }, { id: 'saltar', texto: 'Saltar' }, { id: 'renombrar', texto: 'Renombrar', tipo: 'principal' }]);
            if (decision !== 'saltar' && decision !== 'renombrar') return;
        }
        const lote = [];
        let saltados = 0;
        for (const x of items) {
            if (usados.has(x.nombre)) {
                if (decision === 'saltar') { saltados++; continue; }
                let i = 2;
                while (usados.has(`${x.nombre} (${i})`)) i++;
                x.nombre = `${x.nombre} (${i})`;
            }
            usados.add(x.nombre);
            lote.push({ nombre: x.nombre, inicio: textoFecha(x.inicio), duracion: Math.min(720, x.duracion), nivel: x.nivel, vertices: x.vertices });
        }
        if (!lote.length) { aviso('No queda ningún evento que importar', 'warning'); return; }
        const res = await pedir(API, { method: 'POST', body: JSON.stringify({ eventos: lote }) });
        if (!res.ok) { aviso(res.error, 'error', 4500); return; }
        res.eventos.forEach(d => ponerEvento(d, true));
        cambiado();
        aviso(`${res.eventos.length} evento(s) importado(s)` + (saltados ? ` · ${saltados} saltado(s) por nombre repetido` : ''), 'info', 4000);
    });

    // ── Tiempo real: los cambios de otros (y los propios) llegan por socket ──
    function engancharSocket() {
        const s = window.v3Socket;
        if (!s || s._v3Eventos) return !!s;
        s._v3Eventos = true;
        s.on('evento_nuevo', d => { if (d && d.id) ponerEvento(d); });
        s.on('evento_actualizado', d => { if (d && d.id) ponerEvento(d); });
        s.on('evento_eliminado', d => { if (d) quitarEvento(d.id); });
        s.on('eventos_vaciados', () => { grupo.clearLayers(); st.eventos = []; map.closePopup(); cambiado(); });
        s.on('connect', cargar);                       // tras reconectar: estado al día
        return true;
    }
    if (!engancharSocket()) {
        let intentos = 0;
        const t = setInterval(() => { if (engancharSocket() || ++intentos > 40) clearInterval(t); }, 250);
    }

    pintarCapa();
    pintarLista();
    cargar();
})();
