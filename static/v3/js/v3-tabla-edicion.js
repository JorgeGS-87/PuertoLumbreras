/**
 * v3-tabla-edicion.js — /tabla (fase 6b): edición, importar y procesos (solo admin).
 *
 * Modo edición (una capa editable a la vez: vías, puntos de interés o capas de usuario):
 *   · atributos: doble clic en una celda (Intro guarda en la tabla, Esc cancela, Tab pasa a la siguiente)
 *   · objetos: Añadir (clic en el mapa; líneas y polígonos: un clic por vértice y doble clic
 *     o Intro para terminar, Retroceso quita el último, Esc cancela), Mover y editar vértices
 *     (arrastrar; el punto del medio añade uno; clic derecho borra) y Borrar seleccionados
 *   · campos: Nuevo campo y Borrar campo (los que usan las rutas y el mapa no se borran)
 * Los cambios se ven al momento en el mapa y la tabla (celdas editadas en amarillo, filas
 * nuevas en verde) y se envían juntos con «Guardar» (/api/tabla/capas/<id>/editar, con la
 * versión de la capa: si otra persona la cambió antes, el servidor responde 409).
 *
 * Fuera del modo edición: Calculadora de campos, Deshacer el último cambio guardado (hasta
 * 20), Volver al original, Importar (capa o estilo QML), Procesos, Renombrar y Eliminar
 * capas de usuario. Cada cambio llega por socket a las demás /tabla abiertas y a /v3.
 */
(function () {
    'use strict';
    const T = window.v3Tabla;
    if (!T || typeof L === 'undefined') return;

    const st = T.estado, map = T.map, ganchos = T.ganchos;
    const { pedir, aviso, escapar, fmtNum } = T;
    const $ = (s, r) => (r || document).querySelector(s);
    const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
    const sesion = (window.GEORUTA_V3 && window.GEORUTA_V3.sesion) || {};
    const esAdmin = sesion.rol === 'admin';
    const TIPOS = { texto: 'Texto', entero: 'Número entero', decimal: 'Número decimal' };
    const GEOM_NUEVA = { punto: 'Puntos', linea: 'Líneas', poligono: 'Polígonos' };
    const SRC = {
        'EPSG:4258': 'ETRS89 geográficas (lon, lat)', 'EPSG:4326': 'WGS84 geográficas (lon, lat)',
        'EPSG:25830': 'ETRS89 / UTM 30N (metros)', 'EPSG:25829': 'ETRS89 / UTM 29N (metros)',
        'EPSG:25831': 'ETRS89 / UTM 31N (metros)', 'EPSG:23030': 'ED50 / UTM 30N (metros)',
        'EPSG:3857': 'Web Mercator (metros)',
    };
    const RE_CAMPO = /^[\p{L}_][\p{L}\p{N}_]{0,62}$/u;
    const capa = id => st.capas.find(c => c.id === id) || null;
    const nombreDe = id => (capa(id) || {}).nombre || id;

    // Peticiones propias en curso: sus avisos por socket no hace falta tratarlos
    let propias = 0;
    async function propia(promesa) {
        propias++;
        try { return await promesa; } finally { setTimeout(() => { propias--; }, 800); }
    }
    async function enviar(url, metodo, cuerpo) {
        let r, d = {};
        try {
            const op = { method: metodo, credentials: 'same-origin' };
            if (cuerpo instanceof FormData) op.body = cuerpo;
            else if (cuerpo !== undefined) { op.headers = { 'Content-Type': 'application/json' }; op.body = JSON.stringify(cuerpo); }
            r = await fetch(url, op);
            d = await r.json().catch(() => ({}));
        } catch (_) { return { ok: false, error: 'Sin conexión con el servidor' }; }
        if (!r.ok) return Object.assign({ ok: false }, d, { error: d.error || `Error ${r.status}`, estado: r.status });
        return Object.assign({ ok: true }, d);
    }

    // ── Confirmación y formulario genérico ───────────────────────────────────
    let resolverConf = null;
    function confirmar(titulo, texto, botones) {
        return new Promise(res => {
            resolverConf = res;
            $('#v3-tb-conf-titulo').textContent = titulo;
            $('#v3-tb-conf-texto').textContent = texto;
            $('#v3-tb-conf-botones').innerHTML = botones.map(b =>
                `<button type="button" data-conf="${b.id}" class="${b.tipo === 'principal' ? 'v3-tb-principal' : b.tipo === 'peligro' ? 'v3-tb-peligro' : 'v3-tb-btn'}">${escapar(b.texto)}</button>`).join('');
            $('#v3-tb-dlg-conf').hidden = false;
            const final = $$('#v3-tb-conf-botones button').pop();
            (final || $('#v3-tb-dlg-conf')).focus();
        });
    }
    function cerrarConf(valor) {
        $('#v3-tb-dlg-conf').hidden = true;
        const r = resolverConf;
        resolverConf = null;
        if (r) r(valor);
    }
    $('#v3-tb-conf-botones').addEventListener('click', e => { const b = e.target.closest('[data-conf]'); if (b) cerrarConf(b.dataset.conf); });
    $('#v3-tb-dlg-conf').addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); cerrarConf(null); } });

    let alAceptarForm = null;
    function abrirFormulario({ titulo, cuerpo, ok, alAceptar, alAbrir }) {
        $('#v3-tb-form-titulo').textContent = titulo;
        $('#v3-tb-form-cuerpo').innerHTML = cuerpo;
        $('#v3-tb-form-ok').textContent = ok || 'Aceptar';
        $('#v3-tb-form-ok').disabled = false;
        $('#v3-tb-form-error').hidden = true;
        alAceptarForm = alAceptar;
        T.abrirDialogo('#v3-tb-dlg-form');
        if (alAbrir) alAbrir($('#v3-tb-form-cuerpo'));
    }
    function errorForm(texto) {
        const el = $('#v3-tb-form-error');
        el.textContent = texto;
        el.hidden = !texto;
        return false;
    }
    $('#v3-tb-form').addEventListener('submit', async e => {
        e.preventDefault();
        if (!alAceptarForm) return;
        const boton = $('#v3-tb-form-ok'), texto = boton.textContent;
        errorForm('');
        boton.disabled = true;
        try {
            const r = await alAceptarForm($('#v3-tb-form-cuerpo'), boton);
            if (r === true) T.cerrarDialogos();
        } catch (err) {
            errorForm(err.message || 'No se pudo hacer');
        } finally {
            boton.disabled = false;
            boton.textContent = texto;
        }
    });
    const opcionesCapas = (filtro, valor) => st.capas.filter(filtro || (() => true)).map(c =>
        `<option value="${c.id}"${c.id === valor ? ' selected' : ''}>${escapar(c.nombre)}</option>`).join('');
    const campoForm = (etiqueta, control, extra = '') => `<label class="v3-tb-campo"${extra}>${etiqueta}${control}</label>`;

    // ── Estado de la edición ─────────────────────────────────────────────────
    const ed = { capa: null, mods: new Map(), borrados: new Set(), camposNuevos: [], camposBorrados: [], copia: null, tmp: -1 };
    const editando = () => ed.capa !== null;
    const editandoActiva = () => editando() && st.activa === ed.capa;
    const nuevos = () => (st.datos[ed.capa] ? st.datos[ed.capa].features.filter(f => f.id < 0) : []);
    function nCambios() {
        if (!editando()) return 0;
        return ed.mods.size + ed.borrados.size + ed.camposNuevos.length + ed.camposBorrados.length + nuevos().length;
    }
    const hayCambios = () => nCambios() > 0;
    const copiaProfunda = x => JSON.parse(JSON.stringify(x));

    function reiniciarSeguimiento() {
        const d = st.datos[ed.capa], c = capa(ed.capa);
        ed.mods = new Map();
        ed.borrados = new Set();
        ed.camposNuevos = [];
        ed.camposBorrados = [];
        ed.copia = d && c ? { features: copiaProfunda(d.features), campos: copiaProfunda(c.campos) } : null;
    }
    function marcar(fid, campo) {
        if (fid < 0) return;
        const m = ed.mods.get(fid) || { campos: new Set(), geom: false };
        if (campo) m.campos.add(campo); else m.geom = true;
        ed.mods.set(fid, m);
        pintarEstado();
    }

    // El mapa y la tabla de la capa en edición, después de cambiar sus objetos
    function reconstruir() {
        const id = ed.capa, d = st.datos[id];
        if (!d) return;
        if (map.hasLayer(d.capa)) map.removeLayer(d.capa);
        const nuevo = T.construirCapa(id, d.features);
        st.datos[id] = nuevo;
        const vivos = new Set(nuevo.porFid.keys());
        st.sel[id] = new Set([...(st.sel[id] || [])].filter(f => vivos.has(f)));
        const c = capa(id);
        if (c) c.n = d.features.length;
        T.repintarCapas();
        T.refrescarActiva();
        pintarEstado();
    }

    function pintarEstado() {
        const el = $('#v3-tb-ed-estado');
        if (!editando()) { el.textContent = ''; el.hidden = true; }
        else {
            const n = nCambios();
            el.hidden = false;
            el.textContent = `Editando «${nombreDe(ed.capa)}» · ${n ? `${fmtNum(n)} cambio(s) sin guardar` : 'sin cambios'}`;
        }
        controles();
    }

    // Habilitar / deshabilitar según rol, capa activa y modo edición
    function controles() {
        if (!esAdmin) return;
        const c = T.capaActiva(), editable = !!(c && c.editable), activa = editandoActiva();
        $$('[data-accion="editar"]').forEach(b => {
            b.disabled = !(editando() || editable);
            b.setAttribute(b.getAttribute('role') === 'menuitem' ? 'aria-checked' : 'aria-pressed', String(editando()));
            b.title = editando() ? `Terminar la edición de «${nombreDe(ed.capa)}»` : editable ? 'Conmutar edición' : 'Esta capa no se edita aquí';
        });
        $$('.v3-tb-ed').forEach(b => { b.disabled = !activa; });
        $$('[data-accion="guardar"], [data-accion="descartar"]').forEach(b => { b.disabled = !hayCambios(); });
        $$('[data-accion="borrar-sel"]').forEach(b => { b.disabled = !activa || !T.selActiva().size; });
        $$('[data-accion="deshacer"]').forEach(b => {
            b.disabled = !editable || hayCambios() || !(c.deshacer > 0);
            b.title = !editable ? 'Esta capa no se edita aquí' : hayCambios() ? 'Guarda o descarta antes los cambios'
                : c.deshacer > 0 ? `Deshacer el último cambio guardado (${c.deshacer} disponibles)` : 'No hay cambios guardados que deshacer';
        });
        $$('[data-accion="original"], [data-accion="calculadora"]').forEach(b => { b.disabled = !editable; });
        $$('[data-accion="quitar-estilo"]').forEach(b => { b.disabled = !(c && c.estilo_qml); });
        $$('[data-accion="renombrar"], [data-accion="eliminar-capa"]').forEach(b => { b.disabled = !(c && c.tipo === 'usuario'); });
        $('#v3-tb').classList.toggle('editando', editando());
    }
    ganchos.controles = controles;
    ganchos.marcaCapa = c => (c.id === ed.capa ? '<span class="v3-tb-capa-marca" title="En edición">✎</span>'
        : c.tipo === 'usuario' ? `<span class="v3-tb-capa-marca usuario" title="${escapar({ importada: 'Importada', proceso: 'Resultado de un proceso', nueva: 'Capa nueva' }[c.origen] || 'Capa de usuario')}">${c.origen === 'importada' ? '⇣' : c.origen === 'proceso' ? '⚙' : '＋'}</span>` : '');
    ganchos.claseFila = f => (!editandoActiva() ? '' : f.id < 0 ? 'nueva' : (ed.mods.get(f.id) || {}).geom ? 'geom-editada' : '');
    ganchos.claseCelda = (f, campo) => (editandoActiva() && f.id > 0 && (ed.mods.get(f.id) || { campos: new Set() }).campos.has(campo) ? 'editada' : '');

    // ── Entrar y salir del modo edición ──────────────────────────────────────
    async function entrar() {
        const c = T.capaActiva();
        if (!c || !c.editable) { aviso('Esta capa no se edita aquí', 'warning'); return; }
        const d = await T.cargarDatos(c.id, true);           // datos frescos (y versión)
        if (!d) return;
        ed.capa = c.id;
        reiniciarSeguimiento();
        map.doubleClickZoom.disable();
        T.refrescarActiva();
        pintarEstado();
        aviso(`Editando «${c.nombre}»: doble clic en una celda para cambiarla; Añadir y Vértices en la barra de herramientas`, 'info', 5000);
    }
    async function salir(preguntar = true) {
        if (!editando()) return true;
        if (preguntar && hayCambios()) {
            const r = await confirmar('Terminar la edición', `Hay ${nCambios()} cambio(s) sin guardar en «${nombreDe(ed.capa)}».`,
                [{ id: 'seguir', texto: 'Seguir editando' }, { id: 'descartar', texto: 'Descartar', tipo: 'peligro' }, { id: 'guardar', texto: 'Guardar', tipo: 'principal' }]);
            if (r === 'guardar') { if (!(await guardar())) return false; }
            else if (r === 'descartar') descartarLocal();
            else return false;
        }
        terminarVertices();
        cancelarDibujo();
        cerrarEditorCelda(false);
        const id = ed.capa;
        ed.capa = null;
        map.doubleClickZoom.enable();
        if (['anadir', 'vertices'].includes(st.herr)) T.ponerHerramienta('seleccionar');
        if (st.datos[id]) reconstruirCapaSinEdicion(id);
        pintarEstado();
        T.refrescarActiva();
        return true;
    }
    function reconstruirCapaSinEdicion(id) {
        const d = st.datos[id];
        if (map.hasLayer(d.capa)) map.removeLayer(d.capa);
        st.datos[id] = T.construirCapa(id, d.features);
        T.repintarCapas();
    }
    function descartarLocal() {
        if (!editando() || !ed.copia) return;
        terminarVertices();
        cancelarDibujo();
        st.datos[ed.capa].features = copiaProfunda(ed.copia.features);
        capa(ed.capa).campos = copiaProfunda(ed.copia.campos);
        reiniciarSeguimiento();
        reconstruir();
    }

    // ── Guardar ──────────────────────────────────────────────────────────────
    function cambios() {
        const d = st.datos[ed.capa];
        const out = { campos_nuevos: ed.camposNuevos, modificados: [], nuevos: [], borrados: [...ed.borrados], campos_borrados: ed.camposBorrados };
        ed.mods.forEach((m, fid) => {
            if (ed.borrados.has(fid)) return;
            const x = d.porFid.get(fid);
            if (!x) return;
            const item = { fid };
            const props = {};
            m.campos.forEach(c => { if (c in x.f.properties) props[c] = x.f.properties[c]; });
            if (Object.keys(props).length) item.props = props;
            if (m.geom) item.geometry = x.f.geometry;
            if (item.props || item.geometry) out.modificados.push(item);
        });
        nuevos().forEach(f => {
            const props = Object.assign({}, f.properties);
            delete props.fid;
            out.nuevos.push({ props, geometry: f.geometry });
        });
        return out;
    }
    async function guardar() {
        if (!editando()) return false;
        cerrarEditorCelda(true);
        if (!hayCambios()) { aviso('No hay cambios que guardar'); return true; }
        terminarVertices();
        cancelarDibujo();
        const id = ed.capa, c = capa(id);
        $$('[data-accion="guardar"]').forEach(b => { b.disabled = true; });
        aviso('Guardando…', 'info', 1500);
        const r = await propia(enviar(`/api/tabla/capas/${id}/editar`, 'POST', { version: c.version, cambios: cambios() }));
        if (!r.ok) { aviso(r.error, r.estado === 409 ? 'warning' : 'error', 8000); controles(); return false; }
        await T.cargarDatos(id, true);
        if (ed.capa === id) reiniciarSeguimiento();
        T.refrescarActiva();
        pintarEstado();
        const res = r.resumen || {};
        const partes = [['modificados', 'modificado(s)'], ['nuevos', 'nuevo(s)'], ['borrados', 'borrado(s)'],
            ['campos_nuevos', 'campo(s) nuevo(s)'], ['campos_borrados', 'campo(s) borrado(s)']]
            .filter(([k]) => res[k]).map(([k, t]) => `${res[k]} ${t}`);
        aviso(`Guardado en «${c.nombre}»: ${partes.join(', ') || 'sin cambios'}` + ((r.avisos || []).length ? `. ${r.avisos.join(' · ')}` : ''), 'info', 6000);
        return true;
    }

    // ── Celdas ───────────────────────────────────────────────────────────────
    let editor = null;          // { input, fid, campo, td }
    ganchos.dobleClicCelda = (td, fid, campo) => {
        if (!editandoActiva()) return false;
        if (campo === 'fid') { aviso('El fid lo pone el servidor y no se cambia', 'info'); return true; }
        abrirEditorCelda(td, fid, campo);
        return true;
    };
    function abrirEditorCelda(td, fid, campo) {
        cerrarEditorCelda(true);
        const x = st.datos[ed.capa].porFid.get(fid);
        const info = capa(ed.capa).campos.find(c => c.nombre === campo);
        if (!x || !info) return;
        const input = document.createElement('input');
        input.type = 'text';
        input.className = 'v3-tb-editor';
        input.setAttribute('aria-label', `${campo} (${TIPOS[info.tipo] || info.tipo}) del objeto ${fid}`);
        input.inputMode = info.tipo === 'texto' ? 'text' : 'decimal';
        const v = x.f.properties[campo];
        input.value = v === null || v === undefined ? '' : String(v);
        input.placeholder = 'NULL';
        document.body.appendChild(input);
        editor = { input, fid, campo, tipo: info.tipo, td };
        colocarEditor();
        input.focus();
        input.select();
        input.addEventListener('keydown', e => {
            if (e.key === 'Enter') { e.preventDefault(); cerrarEditorCelda(true); }
            else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cerrarEditorCelda(false); }
            else if (e.key === 'Tab') {
                e.preventDefault();
                const sig = editor.td[e.shiftKey ? 'previousElementSibling' : 'nextElementSibling'];
                const fila = editor.fid, cols = capa(ed.capa).campos.map(c => c.nombre);
                if (!cerrarEditorCelda(true) || !sig) return;
                const campoSig = cols[Number(sig.dataset.c)];
                const tdSig = $(`#v3-tb-tbody tr[data-fid="${fila}"] td[data-c="${sig.dataset.c}"]`);
                if (tdSig && campoSig !== 'fid') abrirEditorCelda(tdSig, fila, campoSig);
            }
        });
        input.addEventListener('blur', () => setTimeout(() => { if (editor && editor.input === input) cerrarEditorCelda(true); }, 0));
    }
    function convertir(texto, tipo) {
        const t = texto.trim();
        if (t === '') return { valor: null };
        if (tipo === 'texto') return { valor: texto };
        const n = Number(t.replace(/\s/g, '').replace(/,(?=\d*$)/, '.'));
        if (!Number.isFinite(n)) return { error: `«${texto}» no es un número` };
        if (tipo === 'entero' && !Number.isInteger(n)) return { error: `${n} no es un número entero` };
        return { valor: n };
    }
    function cerrarEditorCelda(aplicar) {
        if (!editor) return true;
        const { input, fid, campo, tipo } = editor;
        if (aplicar) {
            const r = convertir(input.value, tipo);
            if (r.error) { aviso(r.error, 'warning'); input.focus(); return false; }
            const x = st.datos[ed.capa] && st.datos[ed.capa].porFid.get(fid);
            if (x && x.f.properties[campo] !== r.valor) {
                x.f.properties[campo] = r.valor;
                marcar(fid, campo);
            }
        }
        editor = null;
        input.remove();
        T.pintarTabla();
        return true;
    }
    // Al desplazar la tabla el editor sigue a su celda (la tabla es virtual: la fila puede
    // haberse vuelto a pintar); si la celda deja de verse, se aplica y se cierra.
    function colocarEditor() {
        if (!editor) return;
        let td = editor.td;
        if (!td.isConnected) {
            const i = capa(ed.capa).campos.findIndex(c => c.nombre === editor.campo);
            td = $(`#v3-tb-tbody tr[data-fid="${editor.fid}"] td[data-c="${i}"]`);
        }
        const caja = $('#v3-tb-rejilla').getBoundingClientRect();
        const r = td && td.getBoundingClientRect();
        if (!r || r.bottom <= caja.top || r.top >= caja.bottom || r.right <= caja.left || r.left >= caja.right) {
            cerrarEditorCelda(true);
            return;
        }
        editor.td = td;
        Object.assign(editor.input.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${Math.max(r.width, 120)}px`, height: `${r.height}px` });
    }
    $('#v3-tb-rejilla').addEventListener('scroll', () => requestAnimationFrame(colocarEditor));
    window.addEventListener('resize', () => cerrarEditorCelda(true));

    // ── Herramientas del mapa: añadir y vértices ─────────────────────────────
    ganchos.antesHerramienta = h => {
        if ((h === 'anadir' || h === 'vertices') && !editandoActiva()) {
            aviso('Primero activa la edición de esta capa', 'warning');
            return false;
        }
        if (st.herr === 'anadir' && h !== 'anadir') cancelarDibujo();
        if (st.herr === 'vertices' && h !== 'vertices') terminarVertices();
        return true;
    };
    ganchos.clicMapa = e => {
        if (!editando()) return false;
        if (st.herr === 'anadir') { anadirPunto(e.latlng); return true; }
        if (st.herr === 'vertices') { terminarVertices(); return true; }
        return false;
    };
    ganchos.clicObjeto = (capaId, fid, e) => {
        if (!editando()) return false;
        if (st.herr === 'anadir') { anadirPunto(e.latlng); return true; }
        if (st.herr === 'vertices') {
            if (capaId === ed.capa) iniciarVertices(fid);
            return true;
        }
        return false;
    };
    ganchos.escape = () => {
        if (editor) { cerrarEditorCelda(false); return true; }
        if (dib.pts.length) { cancelarDibujo(); return true; }
        if (vert.fid !== null) { terminarVertices(); return true; }
        return false;
    };

    // Dibujo de objetos nuevos
    const dib = { pts: [], grupo: L.layerGroup().addTo(map), guia: null };
    function anadirPunto(ll) {
        const geom = capa(ed.capa).geom;
        if (geom === 'punto') { crearObjeto({ type: 'Point', coordinates: [ll.lng, ll.lat] }); return; }
        const ult = dib.pts[dib.pts.length - 1];
        if (ult && ult.equals(ll, 1e-9)) return;            // el doble clic repite el último punto
        dib.pts.push(ll);
        pintarDibujo();
    }
    function pintarDibujo(raton) {
        dib.grupo.clearLayers();
        if (!dib.pts.length) return;
        const pol = capa(ed.capa).geom === 'poligono';
        const pts = raton ? dib.pts.concat([raton]) : dib.pts;
        const op = { renderer: T.svgSel, color: '#2563eb', weight: 2.5, dashArray: '6 4', interactive: false };
        (pol && pts.length > 2 ? L.polygon(pts, Object.assign({ fillOpacity: 0.12 }, op)) : L.polyline(pts, op)).addTo(dib.grupo);
        dib.pts.forEach(p => L.circleMarker(p, { renderer: T.svgSel, radius: 4, color: '#2563eb', fillColor: '#fff', fillOpacity: 1, weight: 2, interactive: false }).addTo(dib.grupo));
    }
    map.on('mousemove', e => { if (dib.pts.length && st.herr === 'anadir') pintarDibujo(e.latlng); });
    map.on('dblclick', () => { if (editando() && st.herr === 'anadir' && dib.pts.length) terminarDibujo(); });
    function cancelarDibujo() { dib.pts = []; dib.grupo.clearLayers(); }
    function terminarDibujo() {
        const geom = capa(ed.capa).geom, pts = dib.pts.map(p => [p.lng, p.lat]);
        if (geom === 'linea' && pts.length < 2) { aviso('Una línea necesita al menos dos puntos', 'warning'); return; }
        if (geom === 'poligono' && pts.length < 3) { aviso('Un polígono necesita al menos tres puntos', 'warning'); return; }
        cancelarDibujo();
        crearObjeto(geom === 'linea' ? { type: 'LineString', coordinates: pts } : { type: 'Polygon', coordinates: [pts.concat([pts[0]])] });
    }
    function crearObjeto(geometry) {
        const d = st.datos[ed.capa], c = capa(ed.capa);
        const props = {};
        c.campos.forEach(x => { props[x.nombre] = null; });
        const f = { type: 'Feature', id: ed.tmp--, properties: props, geometry };
        d.features.push(f);
        reconstruir();
        T.ponerSeleccion(ed.capa, [f.id]);
        T.irAFila(f.id);
        aviso('Objeto añadido: rellena sus atributos en la tabla (doble clic en una celda) y pulsa Guardar', 'info', 4500);
    }
    document.addEventListener('keydown', e => {
        if (!editando() || st.herr !== 'anadir' || !dib.pts.length || e.target.closest('input, textarea, select')) return;
        if (e.key === 'Enter') { e.preventDefault(); terminarDibujo(); }
        else if (e.key === 'Backspace') { e.preventDefault(); dib.pts.pop(); pintarDibujo(); }
    });

    // Vértices
    const vert = { fid: null, geom: null, grupo: L.layerGroup().addTo(map), previa: null };
    function secuencias(g) {
        if (g.type === 'LineString') return [{ arr: g.coordinates, cerrado: false }];
        if (g.type === 'MultiLineString') return g.coordinates.map(a => ({ arr: a, cerrado: false }));
        if (g.type === 'Polygon') return g.coordinates.map(a => ({ arr: a, cerrado: true }));
        if (g.type === 'MultiPolygon') return g.coordinates.flatMap(p => p.map(a => ({ arr: a, cerrado: true })));
        return [];
    }
    function iniciarVertices(fid) {
        terminarVertices();
        const x = st.datos[ed.capa].porFid.get(fid);
        if (!x || !x.f.geometry) return;
        vert.fid = fid;
        vert.geom = copiaProfunda(x.f.geometry);
        T.ponerSeleccion(ed.capa, [fid]);
        T.irAFila(fid);
        pintarVertices();
    }
    function pintarPrevia() {
        if (vert.previa) vert.grupo.removeLayer(vert.previa);
        vert.previa = L.geoJSON(vert.geom, {
            renderer: T.svgSel, interactive: false,
            style: { color: '#2563eb', weight: 3, dashArray: '5 4', fillOpacity: 0.08 },
            pointToLayer: (f, ll) => L.circleMarker(ll, { renderer: T.svgSel, radius: 5, color: '#2563eb', interactive: false }),
        }).addTo(vert.grupo);
    }
    const icono = clase => L.divIcon({ className: clase, iconSize: clase === 'v3-tb-vertice' ? [12, 12] : [10, 10] });
    function manejador(lnglat, clase, alMover, alSoltar, alBorrar) {
        const m = L.marker([lnglat[1], lnglat[0]], { draggable: true, icon: icono(clase), keyboard: false, zIndexOffset: clase === 'v3-tb-vertice' ? 1000 : 900 });
        m.on('click', e => L.DomEvent.stopPropagation(e));
        m.on('drag', e => { alMover(e.target.getLatLng()); pintarPrevia(); });
        m.on('dragend', e => alSoltar(e.target.getLatLng()));
        if (alBorrar) m.on('contextmenu', e => { L.DomEvent.stop(e); alBorrar(); });
        return m.addTo(vert.grupo);
    }
    function pintarVertices() {
        vert.grupo.clearLayers();
        vert.previa = null;
        pintarPrevia();
        const g = vert.geom;
        if (g.type === 'Point') {
            manejador(g.coordinates, 'v3-tb-vertice', ll => { g.coordinates = [ll.lng, ll.lat]; }, aplicarVertices);
            return;
        }
        if (g.type === 'MultiPoint') {
            g.coordinates.forEach((c, i) => manejador(c, 'v3-tb-vertice', ll => { g.coordinates[i] = [ll.lng, ll.lat]; }, aplicarVertices));
            return;
        }
        secuencias(g).forEach(s => {
            const n = s.cerrado ? s.arr.length - 1 : s.arr.length;
            for (let i = 0; i < n; i++) {
                manejador(s.arr[i], 'v3-tb-vertice',
                    ll => { s.arr[i] = [ll.lng, ll.lat]; if (s.cerrado && i === 0) s.arr[s.arr.length - 1] = s.arr[0]; },
                    aplicarVertices,
                    () => borrarVertice(s, i));
            }
            for (let i = 0; i < n - (s.cerrado ? 0 : 1); i++) {
                const a = s.arr[i], b = s.arr[i + 1];
                const medio = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
                const m = manejador(medio, 'v3-tb-medio', () => {}, ll => { s.arr.splice(i + 1, 0, [ll.lng, ll.lat]); aplicarVertices(); });
                m.off('click');
                m.on('click', e => { L.DomEvent.stopPropagation(e); s.arr.splice(i + 1, 0, medio); aplicarVertices(); });
            }
        });
    }
    function borrarVertice(s, i) {
        if (s.arr.length <= (s.cerrado ? 4 : 2)) { aviso(s.cerrado ? 'Un polígono necesita al menos tres vértices' : 'Una línea necesita al menos dos vértices', 'warning'); return; }
        s.arr.splice(i, 1);
        if (s.cerrado && i === 0) s.arr[s.arr.length - 1] = s.arr[0];
        aplicarVertices();
    }
    function aplicarVertices() {
        const x = st.datos[ed.capa].porFid.get(vert.fid);
        if (!x) { terminarVertices(); return; }
        x.f.geometry = copiaProfunda(vert.geom);
        marcar(vert.fid);
        const fid = vert.fid;
        reconstruir();
        vert.fid = fid;
        T.ponerSeleccion(ed.capa, [fid]);
        pintarVertices();
    }
    function terminarVertices() {
        vert.grupo.clearLayers();
        vert.fid = null;
        vert.geom = null;
        vert.previa = null;
    }

    // ── Borrar objetos y campos ──────────────────────────────────────────────
    async function borrarSeleccion() {
        if (!editandoActiva()) return;
        const sel = [...T.selActiva()];
        if (!sel.length) { aviso('No hay objetos seleccionados'); return; }
        const r = await confirmar('Borrar objetos', `Se borrarán ${sel.length} objeto(s) de «${nombreDe(ed.capa)}» al guardar.`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Borrar', tipo: 'peligro' }]);
        if (r !== 'si') return;
        terminarVertices();
        const fuera = new Set(sel);
        const d = st.datos[ed.capa];
        d.features = d.features.filter(f => !fuera.has(f.id));
        sel.forEach(fid => { if (fid > 0) { ed.borrados.add(fid); ed.mods.delete(fid); } });
        T.ponerSeleccion(ed.capa, []);
        reconstruir();
    }
    function campoNuevo() {
        if (!editandoActiva()) return;
        abrirFormulario({
            titulo: `Nuevo campo · ${nombreDe(ed.capa)}`, ok: 'Añadir campo',
            cuerpo: campoForm('Nombre', '<input type="text" name="nombre" maxlength="63" required spellcheck="false" autocomplete="off">') +
                campoForm('Tipo', `<select name="tipo">${Object.entries(TIPOS).map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>`) +
                '<p class="v3-tb-nota">El campo se crea vacío (NULL) en todos los objetos. Se guarda con los demás cambios.</p>',
            alAceptar: cuerpo => {
                const nombre = $('[name="nombre"]', cuerpo).value.trim(), tipo = $('[name="tipo"]', cuerpo).value;
                const c = capa(ed.capa);
                if (!RE_CAMPO.test(nombre)) return errorForm('Letras, números y _ (empieza por letra; hasta 63)');
                if (['fid', 'geometry', 'geom', 'ogc_fid'].includes(nombre.toLowerCase())) return errorForm(`«${nombre}» es un nombre reservado`);
                if (c.campos.some(x => x.nombre.toLowerCase() === nombre.toLowerCase())) return errorForm(`Ya hay un campo «${nombre}»`);
                c.campos.push({ nombre, tipo });
                st.datos[ed.capa].features.forEach(f => { f.properties[nombre] = null; });
                const i = ed.camposBorrados.indexOf(nombre);
                if (i >= 0) ed.camposBorrados.splice(i, 1);
                ed.camposNuevos.push({ nombre, tipo });
                T.refrescarActiva();
                pintarEstado();
                aviso(`Campo «${nombre}» añadido (sin guardar)`, 'info');
                return true;
            },
        });
    }
    function campoBorrar() {
        if (!editandoActiva()) return;
        const c = capa(ed.capa), prot = new Set(c.protegidos || []);
        const libres = c.campos.filter(x => x.nombre !== 'fid' && !prot.has(x.nombre));
        if (!libres.length) { aviso('Esta capa no tiene campos que se puedan borrar', 'warning'); return; }
        abrirFormulario({
            titulo: `Borrar campo · ${c.nombre}`, ok: 'Borrar campo',
            cuerpo: campoForm('Campo', `<select name="campo">${libres.map(x => `<option value="${escapar(x.nombre)}">${escapar(x.nombre)} (${TIPOS[x.tipo] || x.tipo})</option>`).join('')}</select>`) +
                (prot.size ? `<p class="v3-tb-nota">No se pueden borrar los que usan las rutas o el mapa: ${[...prot].map(escapar).join(', ')}.</p>` : '') +
                '<p class="v3-tb-nota">Se borra con todos sus valores al guardar.</p>',
            alAceptar: cuerpo => {
                const nombre = $('[name="campo"]', cuerpo).value;
                c.campos = c.campos.filter(x => x.nombre !== nombre);
                st.datos[ed.capa].features.forEach(f => { delete f.properties[nombre]; });
                const i = ed.camposNuevos.findIndex(x => x.nombre === nombre);
                if (i >= 0) ed.camposNuevos.splice(i, 1); else ed.camposBorrados.push(nombre);
                ed.mods.forEach((m, fid) => { m.campos.delete(nombre); if (!m.campos.size && !m.geom) ed.mods.delete(fid); });
                T.refrescarActiva();
                pintarEstado();
                return true;
            },
        });
    }

    // ── Calculadora, deshacer y original (cambios guardados en el servidor) ──
    async function sinCambiosPendientes(id) {
        if (!editando() || ed.capa !== id || !hayCambios()) return true;
        const r = await confirmar('Cambios sin guardar', `Antes hay que guardar o descartar los ${nCambios()} cambio(s) de «${nombreDe(id)}».`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'descartar', texto: 'Descartar', tipo: 'peligro' }, { id: 'guardar', texto: 'Guardar', tipo: 'principal' }]);
        if (r === 'guardar') return guardar();
        if (r === 'descartar') { descartarLocal(); return true; }
        return false;
    }
    async function trasCambioServidor(id, r, texto) {
        await T.cargarDatos(id, true);
        if (editando() && ed.capa === id) reiniciarSeguimiento();
        T.refrescarActiva();
        pintarEstado();
        aviso(texto + ((r.avisos || []).length ? `. ${r.avisos.join(' · ')}` : ''), 'info', 5500);
    }
    async function calculadora() {
        const c = T.capaActiva();
        if (!c || !c.editable || !(await sinCambiosPendientes(c.id))) return;
        const nSel = T.selActiva().size;
        const campos = c.campos.filter(x => x.nombre !== 'fid');
        abrirFormulario({
            titulo: `Calculadora de campos · ${c.nombre}`, ok: 'Calcular y guardar',
            cuerpo: campoForm('Campo', `<select name="campo"><option value="__nuevo__">Campo nuevo…</option>${campos.map(x =>
                `<option value="${escapar(x.nombre)}">${escapar(x.nombre)} (${TIPOS[x.tipo] || x.tipo})</option>`).join('')}</select>`) +
                `<div class="v3-tb-fila2" data-nuevo>${campoForm('Nombre del campo nuevo', '<input type="text" name="nuevo" maxlength="63" spellcheck="false" autocomplete="off">')}
                 ${campoForm('Tipo', `<select name="tipo">${Object.entries(TIPOS).map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>`)}</div>` +
                campoForm('Expresión', '<textarea name="expresion" rows="4" maxlength="500" spellcheck="false" placeholder="&quot;maxspeed&quot; * 2 · upper(&quot;name&quot;) · $length"></textarea>') +
                `<div class="v3-tb-campo">Campos<div class="v3-tb-campos">${c.campos.map(x => `<button type="button" data-insertar="${escapar(x.nombre)}">"${escapar(x.nombre)}"</button>`).join('')}
                 <button type="button" data-insertar="$id">$id</button><button type="button" data-insertar="$length">$length</button><button type="button" data-insertar="$area">$area</button></div></div>` +
                `<label class="v3-tb-check"><input type="checkbox" name="solo_sel" ${nSel ? '' : 'disabled'}> Solo los ${fmtNum(nSel)} objeto(s) seleccionado(s)</label>` +
                '<p class="v3-tb-nota">Se guarda al momento (con copia previa: se puede deshacer). Las mismas expresiones que al seleccionar; $length y $area en metros.</p>',
            alAbrir: cuerpo => {
                const sel = $('[name="campo"]', cuerpo), nuevo = $('[data-nuevo]', cuerpo);
                const ver = () => { nuevo.hidden = sel.value !== '__nuevo__'; };
                sel.addEventListener('change', ver);
                ver();
                $('.v3-tb-campos', cuerpo).addEventListener('click', e => {
                    const b = e.target.closest('[data-insertar]');
                    if (!b) return;
                    const ta = $('[name="expresion"]', cuerpo), txt = b.dataset.insertar.startsWith('$') ? b.dataset.insertar : `"${b.dataset.insertar}"`;
                    const a = ta.selectionStart ?? ta.value.length, z = ta.selectionEnd ?? ta.value.length;
                    ta.value = ta.value.slice(0, a) + txt + ta.value.slice(z);
                    ta.focus();
                    ta.setSelectionRange(a + txt.length, a + txt.length);
                });
            },
            alAceptar: async cuerpo => {
                const esNuevo = $('[name="campo"]', cuerpo).value === '__nuevo__';
                const campo = esNuevo ? $('[name="nuevo"]', cuerpo).value.trim() : $('[name="campo"]', cuerpo).value;
                const expresion = $('[name="expresion"]', cuerpo).value.trim();
                if (esNuevo && !RE_CAMPO.test(campo)) return errorForm('Nombre del campo nuevo no válido (letras, números y _)');
                if (!expresion) return errorForm('Escribe una expresión');
                const datos = { version: c.version, campo, expresion };
                if (esNuevo) datos.tipo = $('[name="tipo"]', cuerpo).value;
                if ($('[name="solo_sel"]', cuerpo).checked) datos.fids = [...T.selActiva()];
                const r = await propia(enviar(`/api/tabla/capas/${c.id}/calcular`, 'POST', datos));
                if (!r.ok) {
                    if (r.posicion != null) {
                        const ta = $('[name="expresion"]', cuerpo);
                        ta.focus();
                        ta.setSelectionRange(r.posicion, Math.min(ta.value.length, r.posicion + 1));
                    }
                    return errorForm(r.error + (r.posicion != null ? ` (posición ${r.posicion + 1})` : ''));
                }
                await trasCambioServidor(c.id, r, `«${campo}» calculado en ${fmtNum(r.n)} objeto(s) de «${c.nombre}»`);
                return true;
            },
        });
    }
    async function deshacer() {
        const c = T.capaActiva();
        if (!c || !c.editable || !(await sinCambiosPendientes(c.id))) return;
        const r0 = await confirmar('Deshacer', `Se deshará el último cambio guardado en «${c.nombre}» (quedan ${c.deshacer || 0}).`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Deshacer', tipo: 'principal' }]);
        if (r0 !== 'si') return;
        const r = await propia(enviar(`/api/tabla/capas/${c.id}/deshacer`, 'POST', { version: c.version }));
        if (!r.ok) { aviso(r.error, r.estado === 409 ? 'warning' : 'error', 6000); return; }
        await trasCambioServidor(c.id, r, `Cambio deshecho en «${c.nombre}» (quedan ${r.deshacer})`);
    }
    async function original() {
        const c = T.capaActiva();
        if (!c || !c.editable || !(await sinCambiosPendientes(c.id))) return;
        const texto = c.tipo === 'usuario' ? `«${c.nombre}» volverá a estar como cuando se creó.`
            : `«${c.nombre}» volverá a los datos de static/data (el zip original), sin ninguno de los cambios hechos aquí.`;
        const r0 = await confirmar('Volver al original', `${texto} Se guarda una copia antes, así que se puede deshacer.`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Volver al original', tipo: 'peligro' }]);
        if (r0 !== 'si') return;
        const r = await propia(enviar(`/api/tabla/capas/${c.id}/original`, 'POST', { version: c.version }));
        if (!r.ok) { aviso(r.error, r.estado === 409 ? 'warning' : 'error', 6000); return; }
        await trasCambioServidor(c.id, r, `«${c.nombre}» ha vuelto al original`);
    }

    // ── Capas de usuario: renombrar, eliminar, quitar estilo ─────────────────
    function renombrar() {
        const c = T.capaActiva();
        if (!c || c.tipo !== 'usuario') return;
        abrirFormulario({
            titulo: 'Renombrar capa', ok: 'Renombrar',
            cuerpo: campoForm('Nombre', `<input type="text" name="nombre" maxlength="80" value="${escapar(c.nombre)}" autocomplete="off">`),
            alAceptar: async cuerpo => {
                const nombre = $('[name="nombre"]', cuerpo).value.trim();
                if (!nombre) return errorForm('Escribe un nombre');
                const r = await propia(enviar(`/api/tabla/capas/${c.id}`, 'PATCH', { nombre }));
                if (!r.ok) return errorForm(r.error);
                await T.recargarCapas();
                T.refrescarActiva();
                $('#v3-tb-tabla-capa').textContent = nombre;
                aviso(`Capa renombrada: «${nombre}»`, 'info');
                return true;
            },
        });
    }
    async function eliminarCapa() {
        const c = T.capaActiva();
        if (!c || c.tipo !== 'usuario') return;
        const r0 = await confirmar('Eliminar capa', `«${c.nombre}» dejará de estar disponible para todos. Su archivo se guarda en backups/capas/eliminadas.`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Eliminar', tipo: 'peligro' }]);
        if (r0 !== 'si') return;
        if (editando() && ed.capa === c.id) await salir(false);
        const r = await propia(enviar(`/api/tabla/capas/${c.id}`, 'DELETE'));
        if (!r.ok) { aviso(r.error, 'error'); return; }
        await T.recargarCapas();
        aviso(`Capa «${c.nombre}» eliminada`, 'info');
    }
    async function quitarEstilo() {
        const c = T.capaActiva();
        if (!c || !c.estilo_qml) return;
        const r = await propia(enviar(`/api/tabla/capas/${c.id}/estilo`, 'DELETE'));
        if (!r.ok) { aviso(r.error, 'error'); return; }
        await T.cargarDatos(c.id, true);
        T.refrescarActiva();
        aviso(`«${c.nombre}» vuelve a su estilo por defecto`, 'info');
    }

    // ── Importar ─────────────────────────────────────────────────────────────
    function importar() {
        let archivo = null, analisis = null;
        abrirFormulario({
            titulo: 'Añadir capa o estilo (importar)', ok: 'Analizar',
            cuerpo: campoForm('Archivo', '<input type="file" name="archivo" accept=".gpkg,.zip,.geojson,.json,.kml,.kmz,.csv,.txt,.qml">') +
                '<p class="v3-tb-nota">GeoPackage, Shapefile (.zip con .shp, .shx, .dbf y .prj), GeoJSON, KML o KMZ, CSV con columnas X e Y, o un estilo QML de QGIS para una capa que ya existe. Hasta 50 MB y 50.000 objetos. La capa nueva la ven todos en solo lectura.</p>' +
                '<div data-paso2></div>',
            alAceptar: async (cuerpo, boton) => {
                if (!analisis) {
                    archivo = $('[name="archivo"]', cuerpo).files[0];
                    if (!archivo) return errorForm('Elige un archivo');
                    boton.textContent = 'Analizando…';
                    const fd = new FormData();
                    fd.append('archivo', archivo);
                    const r = await enviar('/api/tabla/importar/analizar', 'POST', fd);
                    if (!r.ok) return errorForm(r.error);
                    analisis = r;
                    pintarPaso2(cuerpo, r);
                    $('#v3-tb-form-ok').textContent = r.formato === 'qml' ? 'Aplicar estilo' : 'Importar';
                    return false;
                }
                const fd = new FormData();
                fd.append('archivo', archivo);
                $$('[data-paso2] [name]', cuerpo).forEach(el => {
                    if (el.type === 'checkbox') { if (el.checked) fd.append(el.name, '1'); }
                    else if (el.value !== '' && !el.disabled) fd.append(el.name, el.value);
                });
                boton.textContent = analisis.formato === 'qml' ? 'Aplicando…' : 'Importando…';
                const r = await propia(enviar('/api/tabla/importar', 'POST', fd));
                if (!r.ok) return errorForm(r.error);
                const extra = (r.avisos || []).length ? `. ${r.avisos.join(' · ')}` : '';
                if (analisis.formato === 'qml') {
                    await T.cargarDatos(r.capa, true);
                    T.refrescarActiva();
                    aviso(`Estilo aplicado a «${nombreDe(r.capa)}»${extra}`, 'info', 6000);
                    return true;
                }
                await T.recargarCapas();
                await T.activar(r.capa);
                T.acciones['zoom-capa']();
                aviso(`Capa «${r.nombre}» importada (${fmtNum(r.n)} objetos)${extra}`, 'info', 7000);
                return true;
            },
            alAbrir: cuerpo => {
                $('[name="archivo"]', cuerpo).addEventListener('change', () => {
                    analisis = null;
                    $('[data-paso2]', cuerpo).innerHTML = '';
                    $('#v3-tb-form-ok').textContent = 'Analizar';
                });
            },
        });
    }
    function pintarPaso2(cuerpo, a) {
        const caja = $('[data-paso2]', cuerpo);
        const srcOpciones = (sugerido, conVacia) => (conVacia ? '<option value="">— Elige el sistema de referencia —</option>' : '') +
            Object.entries(SRC).map(([k, v]) => `<option value="${k}"${k === sugerido ? ' selected' : ''}>${k} · ${escapar(v)}</option>`).join('');
        if (a.formato === 'qml') {
            caja.innerHTML = campoForm('Aplicar el estilo a', `<select name="destino">${opcionesCapas(c => c.editable, st.activa)}</select>`) +
                '<p class="v3-tb-nota">El estilo se guarda con la capa: lo usan las exportaciones (QGIS lo ve completo) y, de forma simplificada, el mapa de esta página.</p>';
            return;
        }
        const capas = a.capas || [];
        const NOMBRE_FAM = { punto: 'puntos', linea: 'líneas', poligono: 'polígonos', otra: 'otras' };
        const resumen = x => Object.entries(x.familias || {}).map(([k, n]) => `${fmtNum(n)} ${NOMBRE_FAM[k] || k}`).join(', ') || 'sin geometrías';
        let html = campoForm('Nombre de la capa', `<input type="text" name="nombre" maxlength="80" value="${escapar(a.nombre || '')}" autocomplete="off">`);
        if (a.formato === 'csv') {
            const cols = a.columnas || [];
            const sel = (n, v) => `<select name="${n}">${cols.map(c => `<option value="${escapar(c)}"${c === v ? ' selected' : ''}>${escapar(c)}</option>`).join('')}</select>`;
            html += `<div class="v3-tb-fila2">${campoForm('Columna X (longitud / este)', sel('x', a.x))}${campoForm('Columna Y (latitud / norte)', sel('y', a.y))}</div>`;
            html += campoForm('Sistema de referencia de X / Y', `<select name="src">${srcOpciones(a.src_sugerido, !a.src_sugerido)}</select>`);
            html += `<p class="v3-tb-nota">${fmtNum(capas[0] ? capas[0].n : 0)} fila(s); separador «${escapar(a.separador === '\t' ? 'tabulador' : a.separador)}». Las filas sin coordenadas no se importan.</p>`;
        } else {
            if (capas.length > 1) {
                html += campoForm('Capa del archivo', `<select name="capa">${capas.map(x => `<option value="${escapar(x.nombre)}">${escapar(x.nombre)} · ${resumen(x)}</option>`).join('')}</select>`);
            }
            html += '<div data-detalle></div>';
        }
        html += '<label class="v3-tb-check"><input type="checkbox" name="solo_registrados"> Solo para usuarios registrados (los invitados no la verán)</label>';
        caja.innerHTML = html;
        const detalle = $('[data-detalle]', caja);
        if (!detalle) return;
        const pintarDetalle = () => {
            const nombre = capas.length > 1 ? $('[name="capa"]', caja).value : capas[0].nombre;
            const x = capas.find(c => c.nombre === nombre) || capas[0];
            const fams = Object.keys(x.familias || {}).filter(k => k !== 'otra');
            let h = `<p class="v3-tb-nota">${escapar(x.nombre)}: ${fmtNum(x.n)} objeto(s) (${resumen(x)}); ${x.campos.length} campo(s); SRC: ${escapar(x.src || 'no indicado')}. Se guardará en EPSG:4258.</p>`;
            if (fams.length > 1) {
                h += campoForm('Mezcla geometrías: importar', `<select name="familia">${fams.map(k => `<option value="${k}">${GEOM_NUEVA[k]} (${fmtNum(x.familias[k])})</option>`).join('')}</select>`);
            }
            if (!x.src) h += campoForm('El archivo no indica su sistema de referencia', `<select name="src">${srcOpciones('', true)}</select>`);
            detalle.innerHTML = h;
        };
        if (capas.length > 1) $('[name="capa"]', caja).addEventListener('change', pintarDetalle);
        pintarDetalle();
    }

    // ── Procesos ─────────────────────────────────────────────────────────────
    const TITULOS = { buffer: 'Buffer', recortar: 'Recortar', interseccion: 'Intersección', diferencia: 'Diferencia',
        disolver: 'Disolver', combinar: 'Combinar capas', nueva: 'Nueva capa vacía', reproyectar: 'Reproyectar capa' };
    const AYUDA = {
        buffer: 'Zona a una distancia de cada objeto (en metros, hasta 5.000).',
        recortar: 'La parte de los objetos que cae dentro de una capa de polígonos.',
        interseccion: 'Los trozos comunes con una capa de polígonos, con los atributos de las dos.',
        diferencia: 'La parte de los objetos que queda fuera de una capa de polígonos.',
        disolver: 'Une los objetos: todos en uno o uno por cada valor de un campo.',
        combinar: 'Junta varias capas del mismo tipo de geometría en una (con la capa de origen de cada objeto).',
        nueva: 'Una capa vacía con los campos que indiques, para dibujar en ella.',
        reproyectar: 'Una copia guardada en otro sistema de referencia: GeoPackage y Shapefile se exportan en él (el mapa sigue en EPSG:4258).',
    };
    function selCapa(nombre, filtro, valor, conSel = true) {
        return campoForm(nombre === 'capa2' ? 'Capa de polígonos' : 'Capa de entrada', `<select name="${nombre}">${opcionesCapas(filtro, valor)}</select>`) +
            (conSel ? `<label class="v3-tb-check"><input type="checkbox" name="${nombre}_sel"> <span data-cuenta="${nombre}"></span></label>` : '');
    }
    function procesos(proceso) {
        if (!esAdmin) return;
        const activa = st.activa;
        const poligonos = c => c.geom === 'poligono';
        let cuerpo = `<p class="v3-tb-nota">${AYUDA[proceso]}</p>`;
        if (proceso === 'nueva') {
            cuerpo += campoForm('Nombre', '<input type="text" name="nombre" maxlength="80" value="Capa nueva" autocomplete="off">') +
                campoForm('Geometría', `<select name="geom">${Object.entries(GEOM_NUEVA).map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>`) +
                '<div class="v3-tb-campo">Campos<div class="v3-tb-lista-campos" data-campos></div><button type="button" class="v3-tb-btn" data-mas-campo>+ Campo</button></div>';
        } else if (proceso === 'combinar') {
            cuerpo += `<div class="v3-tb-campo">Capas<div class="v3-tb-lista-capas">${st.capas.map(c =>
                `<label class="v3-tb-check"><input type="checkbox" name="capas" value="${c.id}"${c.id === activa ? ' checked' : ''}> ${escapar(c.nombre)} <small>(${T.GEOM[c.geom] || c.geom})</small></label>`).join('')}</div></div>`;
        } else {
            cuerpo += selCapa('capa', null, activa);
            if (proceso === 'buffer') {
                cuerpo += `<div class="v3-tb-fila2">${campoForm('Distancia (m)', '<input type="number" name="distancia" min="0.1" max="5000" step="any" value="50">')}
                    <label class="v3-tb-check abajo"><input type="checkbox" name="disolver"> Disolver en una sola zona</label></div>`;
            } else if (['recortar', 'interseccion', 'diferencia'].includes(proceso)) {
                const hay = st.capas.some(poligonos);
                cuerpo += hay ? selCapa('capa2', poligonos, (st.capas.find(c => poligonos(c) && c.id !== activa) || {}).id)
                    : '<p class="v3-tb-error">No hay ninguna capa de polígonos (crea una con Buffer o impórtala).</p>';
            } else if (proceso === 'disolver') {
                cuerpo += campoForm('Por el campo', '<select name="campo"></select>');
            } else if (proceso === 'reproyectar') {
                cuerpo += campoForm('Sistema de referencia de destino', `<select name="src">${Object.entries(SRC).filter(([k]) => k !== 'EPSG:4258')
                    .map(([k, v]) => `<option value="${k}"${k === 'EPSG:25830' ? ' selected' : ''}>${k} · ${escapar(v)}</option>`).join('')}</select>`);
            }
        }
        if (proceso !== 'nueva') cuerpo += campoForm('Nombre del resultado (opcional)', '<input type="text" name="nombre_resultado" maxlength="80" placeholder="Automático" autocomplete="off">');
        abrirFormulario({
            titulo: TITULOS[proceso], ok: 'Ejecutar', cuerpo,
            alAbrir: c => {
                const cuenta = nombre => {
                    const sel = $(`[name="${nombre}"]`, c), etiqueta = $(`[data-cuenta="${nombre}"]`, c), chk = $(`[name="${nombre}_sel"]`, c);
                    if (!sel || !etiqueta) return;
                    const n = (st.sel[sel.value] || new Set()).size;
                    etiqueta.textContent = n ? `Solo los ${fmtNum(n)} objeto(s) seleccionado(s)` : 'Solo los seleccionados (no hay ninguno)';
                    chk.disabled = !n;
                    if (!n) chk.checked = false;
                };
                ['capa', 'capa2'].forEach(n => { const s = $(`[name="${n}"]`, c); if (s) { s.addEventListener('change', () => cuenta(n)); cuenta(n); } });
                const campo = $('[name="campo"]', c);
                if (campo) {
                    const llenar = () => {
                        const info = capa($('[name="capa"]', c).value);
                        campo.innerHTML = '<option value="">— Todos en uno —</option>' + (info ? info.campos.filter(x => x.nombre !== 'fid')
                            .map(x => `<option value="${escapar(x.nombre)}">${escapar(x.nombre)}</option>`).join('') : '');
                    };
                    $('[name="capa"]', c).addEventListener('change', llenar);
                    llenar();
                }
                const lista = $('[data-campos]', c);
                if (lista) {
                    const fila = () => {
                        lista.insertAdjacentHTML('beforeend', `<div class="v3-tb-fila-campo"><input type="text" name="campo_nombre" maxlength="63" placeholder="nombre" aria-label="Nombre del campo" autocomplete="off">
                            <select name="campo_tipo" aria-label="Tipo del campo">${Object.entries(TIPOS).map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>
                            <button type="button" class="v3-tb-btn" data-quitar aria-label="Quitar campo">✕</button></div>`);
                    };
                    $('[data-mas-campo]', c).addEventListener('click', fila);
                    lista.addEventListener('click', e => { const b = e.target.closest('[data-quitar]'); if (b) b.parentElement.remove(); });
                    fila();
                }
            },
            alAceptar: async (c, boton) => {
                const v = n => { const el = $(`[name="${n}"]`, c); return el ? el.value : undefined; };
                const marcado = n => { const el = $(`[name="${n}"]`, c); return !!(el && el.checked); };
                const datos = { proceso };
                if (proceso === 'nueva') {
                    datos.nombre = (v('nombre') || '').trim() || 'Capa nueva';
                    datos.geom = v('geom');
                    datos.campos = $$('.v3-tb-fila-campo', c).map(f => ({ nombre: $('[name="campo_nombre"]', f).value.trim(), tipo: $('[name="campo_tipo"]', f).value }))
                        .filter(x => x.nombre);
                    const malo = datos.campos.find(x => !RE_CAMPO.test(x.nombre));
                    if (malo) return errorForm(`Nombre de campo no válido: «${malo.nombre}»`);
                } else if (proceso === 'combinar') {
                    datos.capas = $$('[name="capas"]:checked', c).map(x => x.value);
                    if (datos.capas.length < 2) return errorForm('Marca al menos dos capas');
                } else {
                    datos.capa = v('capa');
                    if (marcado('capa_sel')) datos.fids = [...(st.sel[datos.capa] || [])];
                    if (proceso === 'buffer') {
                        datos.distancia = Number(v('distancia'));
                        if (!(datos.distancia > 0 && datos.distancia <= 5000)) return errorForm('La distancia debe estar entre 0 y 5.000 m');
                        datos.disolver = marcado('disolver');
                    } else if (['recortar', 'interseccion', 'diferencia'].includes(proceso)) {
                        datos.capa2 = v('capa2');
                        if (!datos.capa2) return errorForm('No hay capa de polígonos');
                        if (marcado('capa2_sel')) datos.fids2 = [...(st.sel[datos.capa2] || [])];
                    } else if (proceso === 'disolver') datos.campo = v('campo') || null;
                    else if (proceso === 'reproyectar') datos.src = v('src');
                }
                if (v('nombre_resultado')) datos.nombre_resultado = v('nombre_resultado').trim();
                boton.textContent = 'Procesando…';
                $('#v3-tb-procesos').classList.add('ocupado');
                let r;
                try { r = await propia(enviar('/api/tabla/procesos', 'POST', datos)); } finally { $('#v3-tb-procesos').classList.remove('ocupado'); }
                if (!r.ok) return errorForm(r.error);
                await T.recargarCapas();
                await T.activar(r.capa);
                if (proceso !== 'nueva') T.acciones['zoom-capa']();
                aviso(`${TITULOS[proceso]}: capa «${r.nombre}» creada (${fmtNum(r.n)} objetos)`, 'info', 6000);
                return true;
            },
        });
    }
    document.addEventListener('click', e => {
        const b = e.target.closest('[data-proceso]');
        if (!b || b.disabled || !b.closest('#v3-tb')) return;
        procesos(b.dataset.proceso);
    });

    // ── Acciones de los menús y barras ───────────────────────────────────────
    Object.assign(T.acciones, {
        'editar': () => (editando() ? salir() : entrar()),
        'guardar': guardar,
        'descartar': async () => {
            if (!hayCambios()) return;
            const r = await confirmar('Descartar cambios', `Se perderán ${nCambios()} cambio(s) sin guardar en «${nombreDe(ed.capa)}».`,
                [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Descartar', tipo: 'peligro' }]);
            if (r === 'si') descartarLocal();
        },
        'herr-anadir': () => T.ponerHerramienta('anadir'),
        'herr-vertices': () => T.ponerHerramienta('vertices'),
        'borrar-sel': borrarSeleccion,
        'campo-nuevo': campoNuevo,
        'campo-borrar': campoBorrar,
        'calculadora': calculadora,
        'deshacer': deshacer,
        'original': original,
        'importar': importar,
        'renombrar': renombrar,
        'eliminar-capa': eliminarCapa,
        'quitar-estilo': quitarEstilo,
    });
    window.addEventListener('beforeunload', e => {
        if (hayCambios()) { e.preventDefault(); e.returnValue = ''; }
    });

    // ── Cambios de otras personas (socket) ───────────────────────────────────
    async function cambioRemoto(d) {
        if (!d || !d.capa) return;
        const propio = d.autor === sesion.usuario;
        if (propio && propias > 0) return;                    // lo está tratando esta página
        const texto = `${d.autor || 'Alguien'} ${d.texto || 'cambió'} «${d.nombre || d.capa}»`;
        if (['eliminada', 'importada', 'proceso', 'nueva', 'renombrar'].includes(d.accion)) {
            if (d.accion === 'eliminada' && ed.capa === d.capa) { ed.capa = null; map.doubleClickZoom.enable(); pintarEstado(); }
            await T.recargarCapas();
            T.refrescarActiva();
            if (!propio) aviso(texto, 'info', 5000);
            return;
        }
        const info = capa(d.capa);
        if (!info) { await T.recargarCapas(); return; }
        if (d.version && info.version === d.version) return;   // ya está al día
        if (editando() && ed.capa === d.capa && hayCambios()) {
            aviso(`${texto}. Tienes cambios sin guardar: al guardar verás un conflicto; descártalos y vuelve a hacerlos sobre los datos nuevos.`, 'warning', 10000);
            return;
        }
        if (st.datos[d.capa]) await T.cargarDatos(d.capa, true);
        else await T.recargarCapas();
        if (editando() && ed.capa === d.capa) reiniciarSeguimiento();
        T.refrescarActiva();
        pintarEstado();
        if (!propio) aviso(texto, 'info', 5000);
    }
    (function engancharSocket(n) {
        const s = window.v3Socket;
        if (s) { s.on('tabla_capa_actualizada', cambioRemoto); return; }
        if (n < 120) setTimeout(() => engancharSocket(n + 1), 500);
    })(0);

    pintarEstado();
    window.v3TablaEdicion = { estado: ed, editando, hayCambios, guardar, salir, entrar };
})();
