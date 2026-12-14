/**
 * v3-cuenta.js — Cabecera común de la v3: estado de conexión, menú de cuenta,
 * acceso (modal en Escritorio y página /acceso), Mi cuenta y avisos breves.
 *
 * Usa los endpoints existentes /api/auth/entrar, /registrar, /me, /salir,
 * /actualizar y /cambiar-password. El control de rol real está en el servidor;
 * aquí solo se muestra u oculta lo que corresponde a cada sesión.
 *
 * Expone: window.v3Sesion (estado), window.v3Aviso(texto, tipo),
 * window.v3AbrirAcceso('entrar'|'crear') y el evento 'v3:sesion' en document.
 */
(function () {
    'use strict';

    const $ = (sel, raiz) => (raiz || document).querySelector(sel);
    const $$ = (sel, raiz) => Array.from((raiz || document).querySelectorAll(sel));
    const datos = window.GEORUTA_V3 || {};
    let sesion = Object.assign({ autenticado: false, invitado: true, usuario: 'Invitado', email: '', rol: 'invitado' }, datos.sesion || {});
    window.v3Sesion = sesion;

    const esInvitado = () => !sesion.autenticado || sesion.invitado || sesion.rol === 'invitado';

    // ── Aviso breve ──────────────────────────────────────────────────────────
    let _tAviso = null;
    function aviso(texto, tipo, ms) {
        const el = $('#v3-aviso');
        if (!el) return;
        el.textContent = texto;
        el.dataset.tipo = tipo || 'info';
        el.hidden = false;
        clearTimeout(_tAviso);
        _tAviso = setTimeout(() => { el.hidden = true; }, ms || 2600);
    }
    window.v3Aviso = aviso;
    // Los módulos compartidos con v1 (layer-manager…) avisan con estas funciones
    if (typeof window.showNotification !== 'function') window.showNotification = (m, t) => aviso(m, t);
    if (typeof window.aviso !== 'function') window.aviso = (texto, sub, titulo) => aviso([titulo, texto, sub].filter(Boolean).join(' · '), 'warning', 4000);

    // ── Peticiones ───────────────────────────────────────────────────────────
    async function pedir(url, metodo, cuerpo) {
        let r;
        try {
            r = await fetch(url, {
                method: metodo || 'GET',
                headers: cuerpo ? { 'Content-Type': 'application/json' } : undefined,
                body: cuerpo ? JSON.stringify(cuerpo) : undefined,
                credentials: 'same-origin',
            });
        } catch (_) {
            return { ok: false, error: 'No se puede conectar con el servidor' };
        }
        let d = {};
        try { d = await r.json(); } catch (_) { /* respuesta sin JSON */ }
        if (!r.ok || d.ok === false) return Object.assign({ ok: false, error: d.error || `Error del servidor (${r.status})` }, d, { ok: false });
        return Object.assign({ ok: true }, d);
    }

    async function refrescarSesion() {
        const d = await pedir('/api/auth/me');
        if (d.ok && d.autenticado) {
            sesion = { autenticado: true, invitado: !!d.invitado, usuario: d.usuario || 'Invitado', email: d.email || '', rol: d.rol || 'invitado' };
        } else {
            sesion = { autenticado: false, invitado: true, usuario: 'Invitado', email: '', rol: 'invitado' };
        }
        window.v3Sesion = sesion;
        pintarCuenta();
        document.dispatchEvent(new CustomEvent('v3:sesion', { detail: sesion }));
        // Páginas con control de rol: el servidor decide qué mostrar con la nueva sesión
        if ($('[data-requiere-rol]')) location.reload();
        return sesion;
    }

    // ── Latido (fase 5) ──────────────────────────────────────────────────────
    // Cada minuto, con la pestaña visible y una cuenta: mantiene el punto «en línea»
    // de /usuarios y aplica lo que haya cambiado un admin (rol, nombre; si borró o
    // desactivó la cuenta, el servidor ya ha cerrado la sesión).
    const LATIDO_MS = 60000;
    async function latido() {
        if (esInvitado() || document.hidden) return;
        const d = await pedir('/api/auth/me');
        if (!d.ok && d.error === 'No se puede conectar con el servidor') return;
        const ahora = d.ok && d.autenticado ? { rol: d.rol, usuario: d.usuario, invitado: !!d.invitado } : null;
        if (ahora && ahora.rol === sesion.rol && ahora.usuario === sesion.usuario && !ahora.invitado) return;
        const antes = sesion.rol;
        await refrescarSesion();
        if (!ahora || ahora.invitado) aviso('Tu sesión se ha cerrado. Vuelve a iniciar sesión.', 'warning', 5000);
        else if (ahora.rol !== antes) aviso(`Tu cuenta ahora es: ${NOMBRE_ROL[ahora.rol] || ahora.rol}`, 'info', 5000);
    }

    // ── Cabecera: botón y menú de cuenta ─────────────────────────────────────
    const NOMBRE_ROL = { invitado: 'Invitado', registrado: 'Usuario registrado', admin: 'Administrador' };

    function pintarCuenta() {
        const inv = esInvitado();
        const nombre = inv ? 'Entrar' : sesion.usuario;
        $('#v3-cuenta-nombre') && ($('#v3-cuenta-nombre').textContent = nombre);
        $('#v3-cuenta-inicial') && ($('#v3-cuenta-inicial').textContent = inv ? '?' : (sesion.usuario || '?').trim().charAt(0).toUpperCase());
        $('#v3-cuenta-btn')?.setAttribute('aria-label', inv ? 'Cuenta: sin sesión' : `Cuenta: ${sesion.usuario}`);
        $('#v3-cuenta-quien-nombre') && ($('#v3-cuenta-quien-nombre').textContent = sesion.usuario);
        $('#v3-cuenta-quien-rol') && ($('#v3-cuenta-quien-rol').textContent = NOMBRE_ROL[sesion.rol] || sesion.rol);
        $$('[data-sin-sesion]').forEach(el => { el.hidden = !inv; });
        $$('[data-con-sesion]').forEach(el => { el.hidden = inv; });
        $$('[data-solo-admin]').forEach(el => { el.hidden = sesion.rol !== 'admin'; });
    }

    function abrirMenuCuenta(abrir) {
        const menu = $('#v3-cuenta-menu'), btn = $('#v3-cuenta-btn');
        if (!menu || !btn) return;
        const ab = abrir === undefined ? menu.hidden : abrir;
        menu.hidden = !ab;
        btn.setAttribute('aria-expanded', String(ab));
    }

    // ── Formulario de acceso (modal y página) ────────────────────────────────
    const TEXTOS = {
        entrar: { sub: 'Accede a tus obstáculos e historial.', boton: 'Entrar' },
        crear:  { sub: 'Guarda tus obstáculos e historial.', boton: 'Crear cuenta' },
    };

    function iniciarAcceso(raiz) {
        const form = $('form', raiz);
        const error = $('[data-error]', raiz);
        const enviar = $('[data-enviar]', raiz);
        const enPagina = raiz.dataset.modoAcceso === 'pagina';
        let tab = 'entrar';

        function mostrarError(msg) { error.textContent = msg || ''; error.hidden = !msg; }

        function ponerTab(t) {
            tab = t;
            $$('[data-tab]', raiz).forEach(b => b.setAttribute('aria-selected', String(b.dataset.tab === t)));
            $$('[data-solo-crear]', raiz).forEach(el => { el.hidden = t !== 'crear'; });
            $('[data-sub]', raiz).textContent = TEXTOS[t].sub;
            enviar.textContent = TEXTOS[t].boton;
            enviar.dataset.color = t;
            form.password.autocomplete = t === 'crear' ? 'new-password' : 'current-password';
            mostrarError('');
        }

        function terminar(texto) {
            if (enPagina) {
                location.href = datos.next || '/v3';
                return;
            }
            cerrarDialogo($('#v3-dlg-acceso'));
            aviso(texto);
            refrescarSesion();
        }

        $$('[data-tab]', raiz).forEach(b => b.addEventListener('click', () => { ponerTab(b.dataset.tab); form.email.focus(); }));
        $('[data-accion="cerrar"]', raiz)?.addEventListener('click', () => cerrarDialogo($('#v3-dlg-acceso')));
        $('[data-accion="invitado"]', raiz).addEventListener('click', async () => {
            if (!enPagina && sesion.autenticado) { cerrarDialogo($('#v3-dlg-acceso')); return; }   // ya es invitado
            const d = await pedir('/api/auth/entrar', 'POST', { invitado: true });
            if (!d.ok) { mostrarError(d.error); return; }
            if (enPagina) location.href = datos.next || '/v3';
            else { cerrarDialogo($('#v3-dlg-acceso')); refrescarSesion(); }
        });

        form.addEventListener('submit', async e => {
            e.preventDefault();
            const email = form.email.value.trim(), password = form.password.value, username = form.username.value.trim();
            if (tab === 'crear' && !username) return mostrarError('Escribe un nombre de usuario');
            if (!email || !password) return mostrarError('Escribe el correo y la contraseña');
            if (tab === 'crear' && password.length < 6) return mostrarError('La contraseña debe tener al menos 6 caracteres');
            mostrarError('');
            enviar.disabled = true;
            try {
                if (tab === 'crear') {
                    const r = await pedir('/api/auth/registrar', 'POST', { username, email, password });
                    if (!r.ok) return mostrarError(r.error);
                }
                const d = await pedir('/api/auth/entrar', 'POST', { email, password });
                if (!d.ok) return mostrarError(d.error);
                form.reset();
                terminar(tab === 'crear' ? 'Cuenta creada. Sesión iniciada' : 'Sesión iniciada');
            } finally {
                enviar.disabled = false;
            }
        });

        raiz._v3PonerTab = ponerTab;
        ponerTab('entrar');
    }

    // ── Diálogos ─────────────────────────────────────────────────────────────
    let _focoPrevio = null;
    function abrirDialogo(velo, foco) {
        if (!velo) return;
        _focoPrevio = document.activeElement;
        velo.hidden = false;
        (foco || $('input, button', velo))?.focus();
    }
    function cerrarDialogo(velo) {
        if (!velo || velo.hidden) return;
        velo.hidden = true;
        _focoPrevio?.focus?.();
    }

    window.v3AbrirAcceso = function (tab) {
        const velo = $('#v3-dlg-acceso');
        const raiz = velo && $('[data-v3-acceso]', velo);
        if (!raiz) return;
        abrirMenuCuenta(false);
        raiz._v3PonerTab(tab === 'crear' ? 'crear' : 'entrar');
        abrirDialogo(velo, tab === 'crear' ? raiz.querySelector('[name=username]') : raiz.querySelector('[name=email]'));
    };

    // ── Mi cuenta ────────────────────────────────────────────────────────────
    function iniciarMiCuenta() {
        const velo = $('#v3-dlg-cuenta');
        if (!velo) return;
        const fDatos = $('form[data-form="datos"]', velo), fPass = $('form[data-form="password"]', velo);
        const msg = (f, tipo, texto) => {
            $('[data-error]', f).hidden = tipo !== 'error' || !texto;
            $('[data-ok]', f).hidden = tipo !== 'ok' || !texto;
            $(tipo === 'ok' ? '[data-ok]' : '[data-error]', f).textContent = texto || '';
        };
        $('[data-accion="cerrar"]', velo).addEventListener('click', () => cerrarDialogo(velo));
        velo.addEventListener('mousedown', e => { if (e.target === velo) cerrarDialogo(velo); });

        fDatos.addEventListener('submit', async e => {
            e.preventDefault();
            msg(fDatos, 'error', '');
            const btn = $('[data-enviar]', fDatos); btn.disabled = true;
            const d = await pedir('/api/auth/actualizar', 'PATCH', { username: fDatos.username.value.trim(), email: fDatos.email.value.trim() });
            btn.disabled = false;
            if (!d.ok) return msg(fDatos, 'error', d.error);
            msg(fDatos, 'ok', 'Datos guardados');
            refrescarSesion();
        });
        fPass.addEventListener('submit', async e => {
            e.preventDefault();
            msg(fPass, 'error', '');
            if (fPass.password_nueva.value.length < 6) return msg(fPass, 'error', 'La nueva contraseña debe tener al menos 6 caracteres');
            const btn = $('[data-enviar]', fPass); btn.disabled = true;
            const d = await pedir('/api/auth/cambiar-password', 'POST', {
                password_actual: fPass.password_actual.value, password_nueva: fPass.password_nueva.value });
            btn.disabled = false;
            if (!d.ok) return msg(fPass, 'error', d.error);
            fPass.reset();
            msg(fPass, 'ok', 'Contraseña actualizada');
        });

        window.v3AbrirMiCuenta = function () {
            abrirMenuCuenta(false);
            fDatos.username.value = sesion.usuario || '';
            fDatos.email.value = sesion.email || '';
            const rol = $('#v3-mc-rol', velo);
            rol.textContent = NOMBRE_ROL[sesion.rol] || sesion.rol;
            rol.dataset.rol = sesion.rol;
            [fDatos, fPass].forEach(f => msg(f, 'error', ''));
            fPass.reset();
            abrirDialogo(velo, fDatos.username);
        };
    }

    async function salir() {
        abrirMenuCuenta(false);
        await pedir('/api/auth/salir', 'POST');
        // Se vuelve a invitado también en el servidor (si no, la sesión queda vacía)
        await pedir('/api/auth/entrar', 'POST', { invitado: true });
        aviso('Sesión cerrada');
        refrescarSesion();
    }

    // ── Estado de conexión: En línea / Tiempo real ───────────────────────────
    function estado(id, on) { const el = $(id); if (el) el.dataset.estado = on ? 'on' : 'off'; }
    function iniciarEstado() {
        const red = () => estado('#v3-estado-red', navigator.onLine);
        window.addEventListener('online', red);
        window.addEventListener('offline', red);
        red();
        if (typeof window.io === 'function') {
            try {
                const s = window.io({ transports: ['websocket', 'polling'] });
                s.on('connect', () => estado('#v3-estado-rt', true));
                s.on('disconnect', () => estado('#v3-estado-rt', false));
                s.on('connect_error', () => estado('#v3-estado-rt', false));
                window.v3Socket = s;          // para las fases con tiempo real (capa compartida…)
            } catch (_) { estado('#v3-estado-rt', false); }
        }
    }

    // ── Arranque ─────────────────────────────────────────────────────────────
    function iniciar() {
        pintarCuenta();
        setInterval(latido, LATIDO_MS);
        document.addEventListener('visibilitychange', () => { if (!document.hidden) latido(); });
        iniciarEstado();
        $$('[data-v3-acceso]').forEach(iniciarAcceso);
        iniciarMiCuenta();

        $('#v3-cuenta-btn')?.addEventListener('click', e => { e.stopPropagation(); abrirMenuCuenta(); });
        $('#v3-cuenta-menu')?.addEventListener('click', e => {
            const b = e.target.closest('[data-accion]');
            if (!b) return;
            const acc = b.dataset.accion;
            if (acc === 'entrar' || acc === 'crear') window.v3AbrirAcceso(acc);
            else if (acc === 'mi-cuenta') window.v3AbrirMiCuenta?.();
            else if (acc === 'salir') salir();
        });
        document.addEventListener('click', e => {
            if (!e.target.closest('#v3-cuenta')) abrirMenuCuenta(false);
        });
        $('#v3-dlg-acceso')?.addEventListener('mousedown', e => { if (e.target.id === 'v3-dlg-acceso') cerrarDialogo(e.target); });
        document.addEventListener('keydown', e => {
            if (e.key !== 'Escape') return;
            abrirMenuCuenta(false);
            cerrarDialogo($('#v3-dlg-acceso'));
            cerrarDialogo($('#v3-dlg-cuenta'));
        });

        // /acceso: si se llega con ?tab=crear, abrir esa pestaña
        const enPagina = $('[data-modo-acceso="pagina"]');
        if (enPagina) {
            enPagina._v3PonerTab(new URLSearchParams(location.search).get('tab') === 'crear' ? 'crear' : 'entrar');
            enPagina.querySelector('[name=email]')?.focus();
        }
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', iniciar, { once: true });
    else iniciar();
})();
