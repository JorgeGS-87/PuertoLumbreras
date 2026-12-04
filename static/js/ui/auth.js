// =============================================================================
// js/ui/auth.js
// Gestión de autenticación, rol global, y modal de cuenta de usuario.
// Pestañas dinámicas según rol:
//   • Invitado  → Iniciar sesión | Registrarse
//   • Registrado → Mi cuenta (cambiar nombre/email/contraseña) | Cerrar sesión
//   • Admin     → Mi cuenta | Administrar usuarios | Cerrar sesión
// =============================================================================


// ==================== ROL GLOBAL ====================

window._userRol = 'invitado';

function _aplicarPermisos(rol, usuario) {
    window._userRol = rol;
    
    if (window._rt?.reconnect) window._rt.reconnect();
    if (typeof _actualizarListaEventos === 'function') _actualizarListaEventos();
    if (rol === 'invitado') {
        if (typeof historialReiniciar === 'function') historialReiniciar();
        if (window._capaCompartidaActiva && typeof _cerrarCapaCompartida === 'function') _cerrarCapaCompartida();
    }

    const nameEl   = document.getElementById('user-name');
    const rolBadge = document.getElementById('user-rol-badge');
    const userIcon = document.getElementById('user-icon');
    if (nameEl)   nameEl.textContent   = usuario || 'Invitado';
    if (rolBadge) rolBadge.textContent = rol;
    const iconos = { invitado: '👤', registrado: '🙋', admin: '🔑' };
    if (userIcon) userIcon.textContent = iconos[rol] || '👤';

    const esReg   = (rol === 'registrado' || rol === 'admin');
    const esAdmin = (rol === 'admin');

    const _show = (id, v) => { const el = document.getElementById(id); if (el) el.style.display = v ? '' : 'none'; };
    const _showB = (id, v) => { const el = document.getElementById(id); if (el) el.style.display = v ? 'block' : 'none'; };
    const _showG = (id, v) => { const el = document.getElementById(id); if (el) el.style.display = v ? 'grid'  : 'none'; };

    _show('btn-tabla-vias',          esReg);
    _show('btn-tabla-puntos',        esReg);
    _show('btn-editar',              esAdmin);
    _show('btn-config-campos',       esReg);
    _showB('admin-vias-controls',    esReg);
    _showB('admin-puntos-controls',  esAdmin);
    _show('btn-calendario-momento',  esAdmin);
    if (!esReg) _show('btn-tabla-obstaculos-layer', false);
    _showG('obstaculos-import-export-top',  esReg);
    _showG('obstaculos-registrado-controls', esReg);
    if (!esReg) _show('btn-tabla-obstaculos', false);
    _showG('obstaculos-admin-controls', esReg);
    _show('layer-eventos',           esAdmin);
    _show('layer-compartida',        esReg);
    _showB('admin-eventos-controls', esAdmin);
    _show('msw-btn-evento',          esAdmin);
    _show('msw-btn-obstaculo',       true);
    _show('pois-controles-registrado', esReg);

    if (rol === 'invitado' && typeof cerrarTabla === 'function') cerrarTabla();
    if (typeof initSesionPersistencia === 'function') initSesionPersistencia();

    // Actualizar cabecera del modal si está abierto
    _actualizarHeaderModal(rol, usuario);

    // Recalcular pestañas y contenido del modal de cuenta según el nuevo rol.
    // Sin esto, si el modal ya se había renderizado como "Mi cuenta" (registrado/admin)
    // y luego se cierra sesión, el formulario de email/contraseña podía quedar
    // visible para Invitado aunque la cabecera ya mostrara "Invitado".
    if (typeof _renderizarTabsCuenta === 'function') _renderizarTabsCuenta();
}


// ==================== MODAL DE CUENTA ====================

let _cuentaTabActual = null;

function abrirModalCuenta() {
    const modal = document.getElementById('cuenta-modal');
    if (!modal) return;
    modal.classList.add('open');
    _renderizarTabsCuenta();
}

// Mantener compatibilidad con el nombre anterior usado en el HTML
function abrirModalRegistro() { abrirModalCuenta(); }

function cerrarModalCuenta()  {
    document.getElementById('cuenta-modal')?.classList.remove('open');
    _cuentaTabActual = null;
}
function cerrarModalRegistro() { cerrarModalCuenta(); }

function _actualizarHeaderModal(rol, usuario) {
    const iconos = { invitado: '👤', registrado: '🙋', admin: '🔑' };
    const el = document.getElementById('cuenta-header-icon');
    const nm = document.getElementById('cuenta-header-nombre');
    const rl = document.getElementById('cuenta-header-rol');
    if (el) el.textContent = iconos[rol] || '👤';
    if (nm) nm.textContent = usuario || 'Invitado';
    if (rl) rl.textContent = rol;
}

function _renderizarTabsCuenta() {
    const rol     = window._userRol || 'invitado';
    const tabsEl  = document.getElementById('cuenta-tabs');
    const bodyEl  = document.getElementById('cuenta-body');
    if (!tabsEl || !bodyEl) return;

    const tabs = _tabsParaRol(rol);
    if (!_cuentaTabActual || !tabs.find(t => t.id === _cuentaTabActual))
        _cuentaTabActual = tabs[0]?.id;

    tabsEl.innerHTML = tabs.map(t => `
        <div class="cuenta-tab ${t.id === _cuentaTabActual ? 'activa' : ''}"
             onclick="_cambiarTabCuenta('${t.id}')">
            ${t.icono} ${t.label}
        </div>`).join('');

    _renderizarBodyCuenta(_cuentaTabActual);
}

function _tabsParaRol(rol) {
    if (rol === 'invitado') return [
        { id: 'login',    icono: '🔐', label: 'Iniciar sesión' },
        { id: 'registro', icono: '✍️',  label: 'Registrarse' },
    ];
    if (rol === 'admin') return [
        { id: 'cuenta',  icono: '👤', label: 'Mi cuenta' },
        { id: 'admin',   icono: '🔑', label: 'Usuarios' },
    ];
    return [
        { id: 'cuenta', icono: '👤', label: 'Mi cuenta' },
    ];
}

function _cambiarTabCuenta(tabId) {
    _cuentaTabActual = tabId;
    _renderizarTabsCuenta();
}

function _renderizarBodyCuenta(tabId) {
    const bodyEl = document.getElementById('cuenta-body');
    if (!bodyEl) return;
    const renders = {
        login:    _htmlLogin,
        registro: _htmlRegistro,
        cuenta:   _htmlCuenta,
        admin:    _htmlAdmin,
    };
    bodyEl.innerHTML = (renders[tabId] || (() => ''))();

    // Post-render hooks
    if (tabId === 'admin') _cargarAdminUsuarios();
}


// ── Pestaña: Iniciar sesión ───────────────────────────────────────────────────

function _htmlLogin() {
    return `
        <div class="cm-section-title">🔐 Iniciar sesión</div>
        <div id="cm-login-msg" class="cm-msg"></div>
        <div class="cm-field">
            <label class="cm-label">Email</label>
            <input id="cm-login-email" class="cm-input" type="email" placeholder="tu@email.com"
                onkeydown="if(event.key==='Enter') cmLogin()">
        </div>
        <div class="cm-field">
            <label class="cm-label">Contraseña</label>
            <div class="cm-input-wrap">
                <input id="cm-login-pw" class="cm-input" type="password" placeholder="••••••••"
                    onkeydown="if(event.key==='Enter') cmLogin()">
                <button class="cm-pw-toggle" onclick="cmTogglePw('cm-login-pw',this)" tabindex="-1">👁️</button>
            </div>
        </div>
        <button class="cm-btn cm-btn-primary" onclick="cmLogin()">🔐 Entrar</button>
        <p style="text-align:center;font-size:12px;color:#95a5a6;margin-top:14px;">
            ¿No tienes cuenta?
            <a href="#" style="color:#3498db;" onclick="event.preventDefault();_cambiarTabCuenta('registro')">Regístrate aquí</a>
        </p>`;
}

async function cmLogin() {
    const email = document.getElementById('cm-login-email')?.value.trim();
    const pw    = document.getElementById('cm-login-pw')?.value;
    const msg   = document.getElementById('cm-login-msg');
    if (!email || !pw) { _cmMsg(msg, 'Introduce email y contraseña.', 'error'); return; }

    const btn = document.querySelector('#cuenta-body .cm-btn-primary');
    if (btn) { btn.disabled = true; btn.textContent = '⏳ Entrando…'; }

    const res  = await fetch('/api/auth/entrar', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password: pw })
    });
    const data = await res.json();

    if (!res.ok || data.error) {
        _cmMsg(msg, data.error || 'Credenciales incorrectas.', 'error');
        if (btn) { btn.disabled = false; btn.textContent = '🔐 Entrar'; }
        return;
    }

    _aplicarPermisos(data.rol, data.usuario);
    window._cuentaDatos = { nombre: data.usuario, email: email, rol: data.rol };
    cerrarModalCuenta();
    showNotification(`✅ Bienvenido, ${data.usuario}`, 'success');
}


// ── Pestaña: Registrarse ──────────────────────────────────────────────────────

function _htmlRegistro() {
    return `
        <div class="cm-section-title">✍️ Crear cuenta</div>
        <div id="cm-reg-msg" class="cm-msg"></div>
        <div class="cm-field">
            <label class="cm-label">Nombre de usuario</label>
            <input id="cm-reg-user" class="cm-input" type="text" placeholder="ej. maria_lopez">
        </div>
        <div class="cm-field">
            <label class="cm-label">Email</label>
            <input id="cm-reg-email" class="cm-input" type="email" placeholder="tu@email.com">
        </div>
        <div class="cm-field">
            <label class="cm-label">Contraseña</label>
            <div class="cm-input-wrap">
                <input id="cm-reg-pw" class="cm-input" type="password" placeholder="Mín. 6 caracteres"
                    onkeydown="if(event.key==='Enter') cmRegistrar()">
                <button class="cm-pw-toggle" onclick="cmTogglePw('cm-reg-pw',this)" tabindex="-1">👁️</button>
            </div>
        </div>
        <button class="cm-btn cm-btn-primary" onclick="cmRegistrar()">✅ Crear cuenta</button>
        <p style="text-align:center;font-size:12px;color:#95a5a6;margin-top:14px;">
            ¿Ya tienes cuenta?
            <a href="#" style="color:#3498db;" onclick="event.preventDefault();_cambiarTabCuenta('login')">Inicia sesión</a>
        </p>`;
}

async function cmRegistrar() {
    const user  = document.getElementById('cm-reg-user')?.value.trim();
    const email = document.getElementById('cm-reg-email')?.value.trim();
    const pw    = document.getElementById('cm-reg-pw')?.value;
    const msg   = document.getElementById('cm-reg-msg');
    if (!user || !email || !pw) { _cmMsg(msg, 'Rellena todos los campos.', 'error'); return; }
    if (pw.length < 6)          { _cmMsg(msg, 'La contraseña debe tener al menos 6 caracteres.', 'error'); return; }

    const btn = document.querySelector('#cuenta-body .cm-btn-primary');
    if (btn) { btn.disabled = true; btn.textContent = '⏳ Creando cuenta…'; }

    const res  = await fetch('/api/auth/registrar', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: user, email, password: pw })
    });
    const data = await res.json();

    if (!res.ok || data.error) {
        _cmMsg(msg, data.error || 'No se pudo registrar.', 'error');
        if (btn) { btn.disabled = false; btn.textContent = '✅ Crear cuenta'; }
        return;
    }

    // Si el backend devuelve rol y usuario, aplicar permisos directamente.
    // Si no (algunos backends devuelven solo {message}), hacer login automático.
    if (data.rol && data.usuario) {
        _aplicarPermisos(data.rol, data.usuario);
        cerrarModalCuenta();
        showNotification(`✅ Cuenta creada. Bienvenido, ${data.usuario}`, 'success');
    } else {
        // Auto-login con las credenciales recién introducidas
        const loginRes  = await fetch('/api/auth/entrar', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ email, password: pw })
        });
        const loginData = await loginRes.json();
        if (loginRes.ok && !loginData.error) {
            _aplicarPermisos(loginData.rol, loginData.usuario);
            cerrarModalCuenta();
            showNotification(`✅ Cuenta creada. Bienvenido, ${loginData.usuario}`, 'success');
        } else {
            // Registro OK pero login falló: mostrar mensaje y redirigir a login
            _cmMsg(msg, '✅ Cuenta creada. Inicia sesión para continuar.', 'success');
            setTimeout(() => _cambiarTabCuenta('login'), 1800);
        }
    }
}


// ── Pestaña: Mi cuenta ────────────────────────────────────────────────────────

// Cache de datos del usuario actual (nombre, email, rol)
window._cuentaDatos = window._cuentaDatos || { nombre: '', email: '', rol: '' };

function _htmlCuenta() {
    const nombre = window._cuentaDatos.nombre || document.getElementById('user-name')?.textContent || '';
    const email  = window._cuentaDatos.email  || '';

    return `
        <div id="cm-cuenta-msg" class="cm-msg"></div>

        <div class="cm-field">
            <label class="cm-label">Nombre de usuario</label>
            <input id="cm-nuevo-nombre" class="cm-input" type="text" value="${_esc(nombre)}" disabled>
        </div>
        <div class="cm-field">
            <label class="cm-label">Email</label>
            <input id="cm-nuevo-email" class="cm-input" type="email" value="${_esc(email)}" disabled>
        </div>

        <div style="display:flex;gap:8px;margin-bottom:4px;">
            <button id="cm-btn-editar" class="cm-btn cm-btn-ghost" onclick="_cmModoEditar(true)" style="flex:1;">Editar perfil</button>
            <button id="cm-btn-guardar" class="cm-btn cm-btn-primary" onclick="cmGuardarDatos()" style="flex:1;display:none;">Guardar cambios</button>
            <button id="cm-btn-cancelar" class="cm-btn cm-btn-ghost" onclick="_cmModoEditar(false)" style="flex:1;display:none;">Cancelar</button>
        </div>

        <hr class="cm-sep">
        <div class="cm-section-title">🔒 Cambiar contraseña</div>
        <div id="cm-pw-msg" class="cm-msg"></div>

        <div class="cm-field">
            <label class="cm-label">Contraseña actual</label>
            <div class="cm-input-wrap">
                <input id="cm-pw-actual" class="cm-input" type="password" placeholder="Tu contraseña actual">
                <button class="cm-pw-toggle" onclick="cmTogglePw('cm-pw-actual',this)" tabindex="-1">👁️</button>
            </div>
        </div>
        <div class="cm-field">
            <label class="cm-label">Nueva contraseña</label>
            <div class="cm-input-wrap">
                <input id="cm-pw-nueva" class="cm-input" type="password" placeholder="Mín. 6 caracteres"
                    onkeydown="if(event.key==='Enter') cmCambiarPassword()">
                <button class="cm-pw-toggle" onclick="cmTogglePw('cm-pw-nueva',this)" tabindex="-1">👁️</button>
            </div>
        </div>
        <button class="cm-btn cm-btn-ghost" onclick="cmCambiarPassword()">🔒 Cambiar contraseña</button>

        <hr class="cm-sep">
        <button class="cm-btn cm-btn-danger" onclick="cerrarSesion()">⏻ Cerrar sesión</button>`;
}

function _cmModoEditar(activar) {
    const nombre    = document.getElementById('cm-nuevo-nombre');
    const email     = document.getElementById('cm-nuevo-email');
    const btnEditar  = document.getElementById('cm-btn-editar');
    const btnGuardar = document.getElementById('cm-btn-guardar');
    const btnCancel  = document.getElementById('cm-btn-cancelar');
    if (!nombre) return;

    nombre.disabled = !activar;
    email.disabled  = !activar;

    if (btnEditar)  btnEditar.style.display  = activar ? 'none' : '';
    if (btnGuardar) btnGuardar.style.display = activar ? ''     : 'none';
    if (btnCancel)  btnCancel.style.display  = activar ? ''     : 'none';

    if (activar) nombre.focus();
}

async function cmGuardarDatos() {
    const nombre = document.getElementById('cm-nuevo-nombre')?.value.trim();
    const email  = document.getElementById('cm-nuevo-email')?.value.trim();
    const msg    = document.getElementById('cm-cuenta-msg');
    if (!nombre && !email) { _cmMsg(msg, 'Introduce al menos un campo para actualizar.', 'error'); return; }

    const payload = {};
    if (nombre) payload.username = nombre;
    if (email)  payload.email    = email;

    const res  = await fetch('/api/auth/actualizar', {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    });
    const data = await res.json();

    if (!res.ok || data.error) { _cmMsg(msg, data.error || 'Error al guardar.', 'error'); return; }
    _cmMsg(msg, '✅ Datos actualizados correctamente.', 'success');
    if (nombre) { window._cuentaDatos.nombre = nombre; _aplicarPermisos(window._userRol, nombre); }
    if (email)    window._cuentaDatos.email  = email;
    setTimeout(() => { _cmModoEditar(false); }, 900);
}

async function cmCambiarPassword() {
    const actual = document.getElementById('cm-pw-actual')?.value;
    const nueva  = document.getElementById('cm-pw-nueva')?.value;
    const msg    = document.getElementById('cm-pw-msg');
    if (!actual || !nueva) { _cmMsg(msg, 'Introduce la contraseña actual y la nueva.', 'error'); return; }
    if (nueva.length < 6)  { _cmMsg(msg, 'La nueva contraseña debe tener al menos 6 caracteres.', 'error'); return; }

    const res  = await fetch('/api/auth/cambiar-password', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password_actual: actual, password_nueva: nueva })
    });
    const data = await res.json();

    if (!res.ok || data.error) { _cmMsg(msg, data.error || 'Error al cambiar contraseña.', 'error'); return; }
    _cmMsg(msg, '✅ Contraseña cambiada correctamente.', 'success');
    document.getElementById('cm-pw-actual').value = '';
    document.getElementById('cm-pw-nueva').value  = '';
}


// ── Pestaña: Admin usuarios ───────────────────────────────────────────────────

function _htmlAdmin() {
    return `
        <div class="cm-section-title">👥 Usuarios del sistema</div>
        <div id="cm-admin-msg" class="cm-msg"></div>
        <div id="cm-online-lista" style="margin-bottom:18px;">
            <div style="text-align:center;padding:20px;color:#aab0b7;font-size:13px;">Cargando…</div>
        </div>
        <button class="cm-btn cm-btn-primary" style="width:100%;"
            onclick="window.open('/admin/usuarios','_blank')">
            🔑 Administrar usuarios
        </button>`;
}

async function _cargarAdminUsuarios() {
    const res = await fetch('/api/admin/usuarios/online', {
    credentials: 'include'
}).catch(() => null);

    if (!res || !res.ok) {
        const msg = document.getElementById('cm-admin-msg');
        if (msg) _cmMsg(msg, 'No se pudo cargar la lista de usuarios.', 'error');
        return;
    }
    const data    = await res.json();
    const lista   = document.getElementById('cm-online-lista');
    if (!lista) return;

    // Orden: 1) conectados, 2) desconectados (pero activos), 3) cuentas desactivadas
    const usuarios = (data.usuarios || []).slice().sort(function (a, b) {
        return _ordenUsuario(a) - _ordenUsuario(b);
    });
    if (!usuarios.length) {
        lista.innerHTML = '<div style="text-align:center;color:#aab0b7;font-size:13px;">Sin usuarios registrados.</div>';
        return;
    }

    const iconosRol = { admin: '🔑', registrado: '🙋' };
    lista.innerHTML = usuarios.map(u => {
        const activo = u.activo !== false;

        // Estado mostrado: Desactivado > En línea > Desconectado
        let estadoLabel, estadoColor, estadoDot;
        if (!activo) {
            estadoLabel = 'Desactivado';
            estadoColor = '#dc2626';
            estadoDot   = '#f87171';
        } else if (u.online) {
            estadoLabel = 'En línea';
            estadoColor = '#16a34a';
            estadoDot   = '#22c55e';
        } else {
            estadoLabel = 'Desconectado';
            estadoColor = '#9ca3af';
            estadoDot   = '#d1d5db';
        }

        const fondo  = !activo ? '#fef2f2' : (u.online ? '#f0fdf4' : '#f8f9fa');
        const borde  = !activo ? '#fecaca' : (u.online ? '#bbf7d0' : '#ecf0f1');

        return `
        <div style="display:flex;align-items:center;gap:10px;
                    padding:9px 12px;border-radius:8px;margin-bottom:6px;
                    background:${fondo};
                    border:1px solid ${borde};
                    ${!activo ? 'opacity:0.75;' : ''}">
            <span style="font-size:18px;">${iconosRol[u.rol] || '👤'}</span>
            <div style="flex:1;min-width:0;">
                <div style="font-weight:600;font-size:13px;color:#2c3e50;
                            white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                    ${_esc(u.username)}
                    <span style="font-size:10px;font-weight:400;color:#7f8c8d;margin-left:4px;">${u.rol}</span>
                </div>
                <div style="font-size:11px;color:#95a5a6;margin-top:1px;">
                    ${u.ultimo_acceso
                        ? 'Último acceso: ' + new Date(u.ultimo_acceso).toLocaleString('es-ES', {day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})
                        : 'Sin actividad registrada'}
                </div>
            </div>
            <span style="display:flex;align-items:center;gap:4px;font-size:11px;font-weight:700;
                         color:${estadoColor};">
                <span style="width:8px;height:8px;border-radius:50%;display:inline-block;
                             background:${estadoDot};"></span>
                ${estadoLabel}
            </span>
        </div>`;
    }).join('');
}

/** Orden de clasificación: conectados (0) < desconectados (1) < desactivados (2). */
function _ordenUsuario(u) {
    if (u.activo === false) return 2;
    return u.online ? 0 : 1;
}

function _esc(s) {
    return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}


// ── Helpers ───────────────────────────────────────────────────────────────────

function _cmMsg(el, texto, tipo) {
    if (!el) return;
    el.textContent  = texto;
    el.className    = 'cm-msg ' + tipo;
}

function cmTogglePw(inputId, btn) {
    const inp = document.getElementById(inputId);
    if (!inp) return;
    const show = inp.type === 'password';
    inp.type        = show ? 'text' : 'password';
    btn.textContent = show ? '🙈' : '👁️';
}

// Compatibilidad con llamadas legacy desde index.html
function confirmarRegistro() { cmLogin(); }


// ==================== CERRAR SESIÓN ====================

async function cerrarSesion() {
    await fetch('/api/auth/salir', { method: 'POST' });
    // Volver a invitado TAMBIÉN en el servidor; si no, la sesión queda vacía
    await fetch('/api/auth/entrar', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ invitado: true })
    }).catch(() => {});
    window._cuentaDatos = { nombre: 'Invitado', email: '', rol: 'invitado' };
    cerrarModalCuenta();
    _aplicarPermisos('invitado', 'Invitado');
    showNotification('Sesión cerrada. Continuando como invitado.', 'info');
}


// ==================== ENDPOINT: actualizar datos de cuenta ====================
// Si el backend no tiene /api/auth/actualizar, añadirlo (ver instrucciones).
// Por ahora la función ya está wired arriba en cmGuardarDatos().


// ==================== INIT ====================

(async function init() {
    try {
        const me = await fetch('/api/auth/me').then(r => r.json());
        window._cuentaDatos = {
            nombre: me.usuario || 'Invitado',
            email:  me.email   || '',
            rol:    me.rol     || 'invitado',
        };
        _aplicarPermisos(me.rol || 'invitado', me.usuario || 'Invitado');
    } catch (e) {
        _aplicarPermisos('invitado', 'Invitado');
        console.warn('No se pudo obtener datos de usuario', e);
    }

    cargarEnMapa('vias');
    cargarEnMapa('puntos');

    if (typeof inicializarSistemaTemporal === 'function') inicializarSistemaTemporal();
})();