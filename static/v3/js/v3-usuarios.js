/**
 * v3-usuarios.js — Administración de cuentas (/usuarios, solo admin; fase 5).
 * Diseño: docs/v3/maqueta/Usuarios.dc.html.
 *
 * API (todo con control de rol en el servidor):
 *   GET    /api/admin/usuarios          lista (+ online y «yo», el id de la sesión)
 *   GET    /api/admin/usuarios/online   punto «en línea» (cada 30 s)
 *   POST   /api/admin/usuarios          alta { username, email, password, rol, activo }
 *   PATCH  /api/admin/usuarios/<id>     solo los campos cambiados (+ password_nueva)
 *   DELETE /api/admin/usuarios/<id>     borra la cuenta, su historial y su sesión de obstáculos
 * El servidor impide quitarse el rol de admin, desactivarse o borrarse; aquí además
 * esos controles aparecen deshabilitados en la cuenta propia.
 */
(function () {
    'use strict';
    const $ = (sel, raiz) => (raiz || document).querySelector(sel);
    const $$ = (sel, raiz) => Array.from((raiz || document).querySelectorAll(sel));
    const raizPagina = $('.v3-usr');
    if (!raizPagina) return;

    const aviso = (t, tipo, ms) => window.v3Aviso?.(t, tipo, ms);
    const escapar = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const normalizar = s => String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
    const RE_USUARIO = /^[\w.\-]{3,32}$/;
    const RE_EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
    const REFRESCO_ONLINE_MS = 30000;

    const SVG_EDITAR = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/></svg>';
    const SVG_BORRAR = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>';

    let usuarios = [];          // [{ id, username, email, rol, activo, fecha_registro, ultimo_acceso, online }]
    let yo = null;              // id de la cuenta en sesión
    let panel = null;           // { modo: 'nuevo' | 'editar', id, rol }

    // ── Peticiones ───────────────────────────────────────────────────────────
    async function pedir(url, metodo, cuerpo) {
        let r;
        try {
            r = await fetch(url, {
                method: metodo || 'GET', credentials: 'same-origin',
                headers: cuerpo ? { 'Content-Type': 'application/json' } : undefined,
                body: cuerpo ? JSON.stringify(cuerpo) : undefined,
            });
        } catch (_) {
            return { ok: false, error: 'No se puede conectar con el servidor' };
        }
        let d = {};
        try { d = await r.json(); } catch (_) { /* sin JSON */ }
        // La sesión ya no es de admin (salió, o otro admin le quitó el rol): el servidor decide qué mostrar
        if (r.status === 401 || (r.status === 403 && /admin/i.test(d.error || ''))) { location.reload(); return { ok: false, error: '' }; }
        if (!r.ok || d.ok === false) return Object.assign({}, d, { ok: false, status: r.status, error: d.error || `Error del servidor (${r.status})` });
        return Object.assign({ ok: true }, d);
    }

    // ── Fechas ───────────────────────────────────────────────────────────────
    const pad = n => String(n).padStart(2, '0');
    function fecha(iso) {
        if (!iso) return null;
        const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + 'Z');   // el servidor guarda UTC sin zona
        return isNaN(d) ? null : d;
    }
    const dma = d => `${pad(d.getDate())}/${pad(d.getMonth() + 1)}/${d.getFullYear()}`;
    function textoAcceso(u) {
        if (u.online) return 'Ahora';
        const d = fecha(u.ultimo_acceso);
        if (!d) return 'Nunca';
        const min = Math.round((Date.now() - d.getTime()) / 60000);
        if (min < 1) return 'Hace un momento';
        if (min < 60) return `Hace ${min} min`;
        const hoy = new Date(); hoy.setHours(0, 0, 0, 0);
        if (d >= hoy) return `Hace ${Math.round(min / 60)} h`;
        const ayer = new Date(hoy.getTime() - 86400000);
        if (d >= ayer) return 'Ayer';
        return dma(d);
    }

    // ── Tabla ────────────────────────────────────────────────────────────────
    function filtrados() {
        const q = normalizar($('#v3-usr-buscar').value.trim());
        const rol = $('#v3-usr-rol').value, est = $('#v3-usr-estado').value;
        return usuarios.filter(u =>
            (!q || normalizar(u.username).includes(q) || normalizar(u.email).includes(q)) &&
            (!rol || u.rol === rol) &&
            (!est || (est === 'activa') === !!u.activo));
    }

    function pintarStats() {
        const n = { total: usuarios.length, activas: usuarios.filter(u => u.activo).length,
            admins: usuarios.filter(u => u.rol === 'admin').length, online: usuarios.filter(u => u.online).length };
        Object.entries(n).forEach(([k, v]) => { $(`[data-stat="${k}"]`).textContent = v; });
    }

    function pintarTabla() {
        pintarStats();
        const lista = filtrados();
        const cuerpo = $('#v3-usr-filas');
        if (!usuarios.length) { cuerpo.innerHTML = '<tr><td colspan="7" class="v3-usr-vacio">No hay cuentas.</td></tr>'; return; }
        if (!lista.length) { cuerpo.innerHTML = '<tr><td colspan="7" class="v3-usr-vacio">Ninguna cuenta coincide con la búsqueda o los filtros.</td></tr>'; return; }
        cuerpo.innerHTML = lista.map(u => {
            const propia = u.id === yo;
            const inicial = (String(u.username).replace(/[^A-Za-zÀ-ÿ0-9]/g, '').charAt(0) || 'U').toUpperCase();
            const alta = fecha(u.fecha_registro);
            const sel = panel && panel.modo === 'editar' && panel.id === u.id;
            return `<tr data-id="${escapar(u.id)}" class="${sel ? 'sel' : ''}">
                <td><span class="v3-usr-quien">
                    <span class="v3-usr-avatar" aria-hidden="true">${escapar(inicial)}<i class="${u.online ? 'on' : ''}"></i></span>
                    <strong>${escapar(u.username)}</strong>${propia ? '<span class="v3-usr-tu">(tú)</span>' : ''}
                    <span class="v3-oculto-accesible">${u.online ? 'En línea' : 'Sin conexión'}</span>
                </span></td>
                <td class="v3-usr-correo">${escapar(u.email)}</td>
                <td><span class="v3-usr-badge ${u.rol === 'admin' ? 'admin' : ''}">${u.rol === 'admin' ? 'Administrador' : 'Registrado'}</span></td>
                <td><span class="v3-usr-badge ${u.activo ? 'activa' : 'off'}">${u.activo ? 'Activa' : 'Desactivada'}</span></td>
                <td class="v3-usr-gris">${alta ? dma(alta) : '—'}</td>
                <td class="v3-usr-gris" data-acceso>${escapar(textoAcceso(u))}</td>
                <td class="v3-usr-acciones">
                    <button type="button" class="v3-usr-icono v3-hov" data-accion="editar" aria-label="Editar ${escapar(u.username)}" title="Editar">${SVG_EDITAR}</button>
                    <button type="button" class="v3-usr-icono v3-hov peligro" data-accion="borrar" aria-label="Eliminar ${escapar(u.username)}"
                        title="${propia ? 'No puedes eliminar tu propia cuenta' : 'Eliminar'}" ${propia ? 'disabled' : ''}>${SVG_BORRAR}</button>
                </td>
            </tr>`;
        }).join('');
    }

    function mostrarErrorPagina(msg) {
        const el = $('#v3-usr-error');
        el.textContent = msg || '';
        el.hidden = !msg;
    }

    async function cargar() {
        const d = await pedir('/api/admin/usuarios');
        if (!d.ok) {
            mostrarErrorPagina(d.status === 503 ? 'La base de datos de usuarios (MongoDB) no está disponible. Inténtalo más tarde.' : d.error);
            if (!usuarios.length) $('#v3-usr-filas').innerHTML = '<tr><td colspan="7" class="v3-usr-vacio">No se pudieron cargar las cuentas.</td></tr>';
            return false;
        }
        mostrarErrorPagina('');
        usuarios = (d.usuarios || []).sort((a, b) => (b.rol === 'admin') - (a.rol === 'admin') || String(a.username).localeCompare(b.username, 'es'));
        yo = d.yo || null;
        pintarTabla();
        return true;
    }

    // Punto «en línea» en vivo (sin recargar la tabla entera)
    async function refrescarOnline() {
        if (document.hidden || !usuarios.length) return;
        const d = await pedir('/api/admin/usuarios/online');
        if (!d.ok) return;
        const porId = new Map((d.usuarios || []).map(x => [x.id, x]));
        let cambios = false;
        usuarios.forEach(u => {
            const x = porId.get(u.id);
            if (x && (!!x.online !== !!u.online || x.ultimo_acceso !== u.ultimo_acceso)) {
                u.online = !!x.online;
                if (x.ultimo_acceso !== undefined) u.ultimo_acceso = x.ultimo_acceso || '';
                cambios = true;
            }
        });
        // Cuentas nuevas o borradas por otro admin: recargar la lista
        if (porId.size !== usuarios.length || (d.usuarios || []).some(x => x.id && !usuarios.find(u => u.id === x.id))) { cargar(); return; }
        if (cambios) pintarTabla();
        else $$('#v3-usr-filas tr[data-id]').forEach(tr => {   // los «Hace N min» avanzan
            const u = usuarios.find(x => x.id === tr.dataset.id);
            if (u) tr.querySelector('[data-acceso]').textContent = textoAcceso(u);
        });
    }

    // ── Panel lateral: editar y alta ─────────────────────────────────────────
    const form = $('#v3-usr-form');
    const panelEl = $('#v3-usr-panel');

    function errorForm(msg) {
        const el = $('#v3-usr-form-error');
        el.textContent = msg || '';
        el.hidden = !msg;
    }

    function ponerRol(rol) {
        panel.rol = rol;
        $$('[data-rol]', form).forEach(b => b.setAttribute('aria-checked', String(b.dataset.rol === rol)));
    }

    function abrirPanel(modo, u) {
        panel = { modo, id: u ? u.id : null, rol: u ? u.rol : 'registrado', original: u || null };
        const propia = !!u && u.id === yo;
        $('#v3-usr-panel-titulo').textContent = modo === 'nuevo' ? 'Nueva cuenta' : 'Editar cuenta';
        form.username.value = u ? u.username : '';
        form.email.value = u ? u.email : '';
        form.password.value = '';
        form.password.placeholder = modo === 'nuevo' ? 'Mínimo 6 caracteres' : 'Déjala vacía para no cambiarla';
        form.activo.checked = u ? !!u.activo : true;
        form.activo.disabled = propia;
        ponerRol(panel.rol);
        $('[data-rol="registrado"]', form).disabled = propia;
        $('#v3-usr-propia').hidden = !propia;
        $('#v3-usr-guardar').textContent = modo === 'nuevo' ? 'Crear cuenta' : 'Guardar';
        errorForm('');
        panelEl.hidden = false;
        pintarTabla();
        form.username.focus();
    }

    function cerrarPanel() {
        panel = null;
        panelEl.hidden = true;
        pintarTabla();
    }

    $$('[data-rol]', form).forEach(b => b.addEventListener('click', () => { if (!b.disabled) ponerRol(b.dataset.rol); }));
    $$('[data-accion="cerrar-panel"]', panelEl).forEach(b => b.addEventListener('click', cerrarPanel));
    $('#v3-usr-nuevo').addEventListener('click', () => abrirPanel('nuevo'));

    form.addEventListener('submit', async e => {
        e.preventDefault();
        if (!panel) return;
        const username = form.username.value.trim(), email = form.email.value.trim().toLowerCase();
        const password = form.password.value, activo = form.activo.checked;
        const o = panel.original;
        // Validaciones (mismas reglas que el registro y Mi cuenta)
        if (!username) return errorForm('Escribe un nombre de usuario');
        if ((!o || username !== o.username) && !RE_USUARIO.test(username)) return errorForm('Usuario: 3-32 caracteres (letras, números, _ . -)');
        if (!email) return errorForm('Escribe un correo electrónico');
        if ((!o || email !== o.email) && !RE_EMAIL.test(email)) return errorForm('Correo electrónico no válido');
        if (panel.modo === 'nuevo' && !password) return errorForm('Escribe una contraseña');
        if (password && password.length < 6) return errorForm('La contraseña debe tener al menos 6 caracteres');

        const btn = $('#v3-usr-guardar');
        btn.disabled = true;
        try {
            let d;
            if (panel.modo === 'nuevo') {
                d = await pedir('/api/admin/usuarios', 'POST', { username, email, password, rol: panel.rol, activo });
                if (!d.ok) return errorForm(d.error);
                aviso(`Cuenta «${username}» creada`);
            } else {
                const cambios = {};
                if (username !== o.username) cambios.username = username;
                if (email !== o.email) cambios.email = email;
                if (panel.rol !== o.rol) cambios.rol = panel.rol;
                if (activo !== !!o.activo) cambios.activo = activo;
                if (password) cambios.password_nueva = password;
                if (!Object.keys(cambios).length) { cerrarPanel(); aviso('Sin cambios'); return; }
                d = await pedir(`/api/admin/usuarios/${encodeURIComponent(o.id)}`, 'PATCH', cambios);
                if (!d.ok) return errorForm(d.error);
                aviso(`Cuenta «${username}» actualizada`);
                // Cuenta propia renombrada: recargar para que la cabecera y la sesión lo muestren
                if (o.id === yo && (cambios.username || cambios.email)) { location.reload(); return; }
            }
            cerrarPanel();
            await cargar();
        } finally {
            btn.disabled = false;
        }
    });

    // ── Borrar con confirmación ──────────────────────────────────────────────
    const dlg = $('#v3-usr-dlg-borrar');
    let resolverBorrar = null;
    function confirmarBorrado(u) {
        $('#v3-usr-borrar-titulo').textContent = `Eliminar la cuenta «${u.username}»`;
        $('#v3-usr-borrar-texto').textContent = 'Se borrarán la cuenta, su historial de rutas y su sesión de obstáculos guardada. No se puede deshacer.';
        dlg.hidden = false;
        $('[data-accion="no-borrar"]', dlg).focus();
        return new Promise(res => { resolverBorrar = res; });
    }
    function cerrarConfirmar(si) {
        dlg.hidden = true;
        const r = resolverBorrar; resolverBorrar = null;
        if (r) r(si);
    }
    dlg.addEventListener('click', e => {
        const b = e.target.closest('[data-accion]');
        if (b) cerrarConfirmar(b.dataset.accion === 'si-borrar');
    });
    dlg.addEventListener('mousedown', e => { if (e.target === dlg) cerrarConfirmar(false); });

    async function borrar(u) {
        if (u.id === yo) { aviso('No puedes eliminar tu propia cuenta', 'warning'); return; }
        if (!(await confirmarBorrado(u))) return;
        const d = await pedir(`/api/admin/usuarios/${encodeURIComponent(u.id)}`, 'DELETE');
        if (!d.ok) { aviso(d.error, 'error', 4000); return; }
        if (panel && panel.id === u.id) cerrarPanel();
        aviso(`Cuenta «${u.username}» eliminada`);
        await cargar();
    }

    $('#v3-usr-filas').addEventListener('click', e => {
        const b = e.target.closest('[data-accion]');
        const tr = e.target.closest('tr[data-id]');
        if (!b || !tr) return;
        const u = usuarios.find(x => x.id === tr.dataset.id);
        if (!u) return;
        if (b.dataset.accion === 'editar') abrirPanel('editar', u);
        else if (b.dataset.accion === 'borrar') borrar(u);
    });

    ['#v3-usr-buscar', '#v3-usr-rol', '#v3-usr-estado'].forEach(s => $(s).addEventListener('input', pintarTabla));
    document.addEventListener('keydown', e => {
        if (e.key !== 'Escape') return;
        if (!dlg.hidden) { e.stopPropagation(); cerrarConfirmar(false); }
        else if (!panelEl.hidden) cerrarPanel();
    });

    cargar();
    setInterval(refrescarOnline, REFRESCO_ONLINE_MS);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refrescarOnline(); });
    window.v3Usuarios = { cargar, refrescarOnline, lista: () => usuarios };   // para depurar y pruebas
})();
