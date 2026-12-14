/**
 * v3-momento.js — Panel Momento de la v3 (fase 4).
 *
 * Reutiliza la simulación de v1 (time.js: aplicarSimulacionTemporal,
 * desactivarSimulacionTemporal, estadoTemporal, PERIODOS_CRITICOS) y el
 * calendario (calendar-manager.js: tiposDia, TIPOS_DIA, _calendarioDias).
 *
 * Un solo reloj: la fecha y hora de Momento son la salida de Cómo llegar
 * (window.v3RutaReloj / evento 'v3:reloj'). Al activar con «Salir ahora», la
 * ruta pasa a «Salir a las» con esa hora; con «Llegar a las», Momento usa la
 * salida estimada (solo lectura). Con la simulación activa, construirPayloadRuta()
 * añade a la petición el factor de cada tramo congestionado (como en v1) y la
 * ruta se recalcula al terminar cada simulación ('v3:incidencias' tipo momento).
 *
 * Solo v3: las categorías respetan el tipo de día del calendario
 * (window.momentoCategoriaPermitida, reglas en v3-momento-reglas.js).
 * Admin: «Editar calendario» (POST /api/calendario, solo admin en el servidor).
 */
(function () {
    'use strict';
    if (typeof map === 'undefined' || typeof L === 'undefined') return;
    const R = window.V3MomentoReglas;
    if (!R || typeof aplicarSimulacionTemporal !== 'function' || typeof tiposDia !== 'function') {
        console.warn('[v3] Momento: faltan time.js, calendar-manager.js o v3-momento-reglas.js');
        return;
    }

    const $ = (sel, raiz) => (raiz || document).querySelector(sel);
    const $$ = (sel, raiz) => Array.from((raiz || document).querySelectorAll(sel));
    const aviso = (t, tipo) => window.v3Aviso?.(t, tipo);
    const escapar = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const pad = n => String(n).padStart(2, '0');
    const ymd = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    const hm = d => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    const DIAS = ['domingo', 'lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado'];
    const DIAS_CORTOS = ['dom', 'lun', 'mar', 'mié', 'jue', 'vie', 'sáb'];
    const MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];
    const NOMBRES = {
        colegios: 'Colegios', iglesias: 'Iglesias', oficinas: 'Oficinas', ocio: 'Ocio y restauración',
        farmacias: 'Farmacias', gasolineras: 'Gasolineras', monumentos: 'Monumentos',
    };
    const esAdmin = () => (window.v3Sesion && window.v3Sesion.rol) === 'admin';
    const est = () => window.estadoTemporal;
    const inFecha = $('#v3-mom-fecha'), inHora = $('#v3-mom-hora');
    let fechaSim = null;          // momento de la simulación activa
    let primeraVez = true;        // aviso solo al activar (no en cada recálculo)

    function fechaDe(f, h) {
        if (!f || !h) return null;
        const [a, m, d] = f.split('-').map(Number), [hh, mi] = h.split(':').map(Number);
        const r = new Date(a, m - 1, d, hh, mi);
        return isNaN(r) ? null : r;
    }

    // El momento que se ve (y se simula) sale del reloj de Cómo llegar
    function momentoDeReloj() {
        const r = window.v3RutaReloj?.leer() || { tiempo: 'ahora' };
        if (r.tiempo === 'llegar') {
            return { fecha: r.salidaEstimada || fechaDe(r.fecha, r.hora) || new Date(), soloLectura: true, estimada: !!r.salidaEstimada };
        }
        if (r.tiempo === 'salir') {
            const f = fechaDe(r.fecha, r.hora);
            if (f) return { fecha: f };
        }
        return { fecha: new Date(), ahora: true };
    }

    // Tipo de día legible: «lunes 14/12 · Lectivo + Laborable»
    function textoDia(f) {
        const tipos = tiposDia(f);
        const etq = tipos.length ? tipos.map(t => (typeof TIPOS_DIA !== 'undefined' && TIPOS_DIA[t]?.label) || t).join(' + ') : 'Sin tipo';
        const domingo = R.diaEfectivo(f, tipos) === 7 && f.getDay() !== 0 ? ' (cuenta como domingo)' : '';
        return `${DIAS[f.getDay()][0].toUpperCase() + DIAS[f.getDay()].slice(1)} ${pad(f.getDate())}/${pad(f.getMonth() + 1)} · ${etq}${domingo}`;
    }

    function pintar() {
        const m = momentoDeReloj(), f = m.fecha, activo = !!est()?.activo;
        if (document.activeElement !== inFecha) inFecha.value = ymd(f);
        if (document.activeElement !== inHora) inHora.value = hm(f);
        inFecha.disabled = inHora.disabled = !!m.soloLectura;
        const nota = $('#v3-mom-nota');
        nota.textContent = m.soloLectura
            ? (m.estimada ? `Con «Llegar a las» se usa la salida estimada (${hm(f)}). Cambia la hora en Cómo llegar.`
                : 'Con «Llegar a las» se usará la salida estimada en cuanto se calcule la ruta.')
            : (m.ahora ? 'Ahora mismo (Cómo llegar: «Salir ahora»).' : '');
        nota.hidden = !nota.textContent;
        $('#v3-mom-dia').textContent = textoDia(f);
        $('#v3-mom-activar').disabled = activo;
        $('#v3-mom-desactivar').disabled = !activo;
        $('#v3-mom-activar').textContent = activo ? 'Activa' : 'Activar';
        pintarCategorias(activo && fechaSim ? fechaSim : f);
    }

    function pintarCategorias(f) {
        const tipos = tiposDia(f);
        $('#v3-mom-cats').innerHTML = Object.entries(PERIODOS_CRITICOS).map(([k, cfg]) => {
            const factor = R.factorCategoria(k, cfg, f, tipos);
            let estado = '';
            if (factor > 1) estado = `<span class="v3-mom-badge on">${factor >= 1.6 ? 'Alta' : factor >= 1.3 ? 'Media' : 'Baja'}</span>`;
            else if (!R.categoriaPermitida(k, tipos)) estado = `<span class="v3-mom-badge off">${k === 'colegios' ? 'Sin clase' : 'No laborable'}</span>`;
            return `<div class="v3-mom-cat" data-cat="${k}"><i style="background:${cfg.color}"></i>
                <strong>${escapar(NOMBRES[k] || k)}</strong>${estado}
                <span>${escapar(R.textoHorario(cfg))}</span></div>`;
        }).join('');
    }

    // ── Simulación ───────────────────────────────────────────────────────────
    window.momentoCategoriaPermitida = tipo => (fechaSim ? R.categoriaPermitida(tipo, tiposDia(fechaSim)) : true);

    function simular(f) {
        const e = est();
        const tipos = tiposDia(f);
        fechaSim = f;
        e.dia = R.diaEfectivo(f, tipos);
        e.hora = f.getHours() + f.getMinutes() / 60;
        e.fecha = f;
        e.activo = true;
        window.v3CapasMomento?.(true);
        const res = $('#v3-mom-resumen');
        res.textContent = 'Calculando la simulación…';
        res.hidden = false;
        pintar();
        aplicarSimulacionTemporal();
    }

    window.onSimulacionTemporalAplicada = info => {
        if (!est()?.activo || !fechaSim) return;
        const f = fechaSim;
        $('#v3-mom-resumen').textContent = info.puntos
            ? `${info.puntos} puntos de interés con actividad · ${info.viasDirectas} vías congestionadas y ${info.viasPropagadas} cercanas`
            : 'Sin actividad en ese momento: ninguna vía congestionada.';
        $('#v3-pildora-texto').textContent = `Simulación · ${DIAS_CORTOS[f.getDay()]} ${pad(f.getDate())}/${pad(f.getMonth() + 1)} ${hm(f)}`;
        $('#v3-pildora-momento').hidden = false;
        if (primeraVez) { aviso(`Simulación activa: ${DIAS[f.getDay()]} ${hm(f)}`, 'info'); primeraVez = false; }
        document.dispatchEvent(new CustomEvent('v3:incidencias', { detail: { tipo: 'momento' } }));
    };

    function activar() {
        const m = momentoDeReloj();
        primeraVez = true;
        // Un solo reloj: «Salir ahora» pasa a «Salir a las» con la hora simulada
        if (m.ahora) window.v3RutaReloj?.fijar({ tiempo: 'salir', fecha: ymd(m.fecha), hora: hm(m.fecha) });
        simular(m.fecha);
    }

    function desactivar(silencioso) {
        if (!est()?.activo) return;
        fechaSim = null;
        desactivarSimulacionTemporal();
        window.v3CapasMomento?.(false);
        $('#v3-pildora-momento').hidden = true;
        $('#v3-mom-resumen').hidden = true;
        pintar();
        if (!silencioso) aviso('Simulación desactivada', 'info');
        document.dispatchEvent(new CustomEvent('v3:incidencias', { detail: { tipo: 'momento' } }));
    }

    // Cambia la hora de Cómo llegar → Momento la sigue (y se vuelve a simular)
    let tSim = null;
    document.addEventListener('v3:reloj', () => {
        pintar();
        if (!est()?.activo) return;
        clearTimeout(tSim);
        tSim = setTimeout(() => {
            const f = momentoDeReloj().fecha;
            if (!fechaSim || f.getTime() !== fechaSim.getTime()) simular(f);
        }, 400);
    });
    document.addEventListener('v3:vias', () => { if (est()?.activo && fechaSim) simular(fechaSim); });

    // Editar fecha u hora en Momento = cambiar la salida de Cómo llegar
    function cambiarDesdePanel() {
        if (!inFecha.value || !inHora.value) return;
        window.v3RutaReloj?.fijar({ tiempo: 'salir', fecha: inFecha.value, hora: inHora.value });
    }
    inFecha.addEventListener('change', cambiarDesdePanel);
    inHora.addEventListener('change', cambiarDesdePanel);
    $('#v3-mom-ahora').addEventListener('click', () => {
        const ahora = new Date();
        // Con la simulación activa, la hora queda fija (la de ahora); si no, «Salir ahora»
        if (est()?.activo) window.v3RutaReloj?.fijar({ tiempo: 'salir', fecha: ymd(ahora), hora: hm(ahora) });
        else window.v3RutaReloj?.fijar({ tiempo: 'ahora' });
        pintar();
    });
    $('#v3-mom-activar').addEventListener('click', activar);
    $('#v3-mom-desactivar').addEventListener('click', () => desactivar());
    $('#v3-pildora-cerrar').addEventListener('click', () => desactivar());
    document.addEventListener('v3:panel', e => { if (e.detail === 'momento') pintar(); });
    // Con «Salir ahora», la hora que se ve avanza con el reloj
    setInterval(() => { if (window.v3Estado?.panel === 'momento' && momentoDeReloj().ahora) pintar(); }, 30000);

    // ── Editar calendario (admin) ────────────────────────────────────────────
    const dlg = $('#v3-dlg-calendario');
    const TIPOS = (typeof TIPOS_DIA !== 'undefined') ? TIPOS_DIA : {};
    const ORDEN = (typeof ORDEN_TIPOS !== 'undefined') ? ORDEN_TIPOS : ['lectivo', 'laborable', 'festivo', 'evento'];
    let copia = {}, mes = null, tipoSel = 'lectivo';

    const clave = f => `${f.getFullYear()}-${pad(f.getMonth() + 1)}-${pad(f.getDate())}`;
    function porDefecto(f) {
        if (typeof _esFestivoFijo === 'function' && _esFestivoFijo(f)) return ['festivo'];
        const d = f.getDay();
        return d === 0 || d === 6 ? ['festivo'] : ['lectivo', 'laborable'];
    }
    const tiposDe = f => (clave(f) in copia ? copia[clave(f)] : porDefecto(f));
    const fondo = tipos => {
        if (!tipos.length) return '#ffffff';
        const c = tipos.map(t => TIPOS[t]?.color || '#ccc');
        if (c.length === 1) return c[0];
        const paso = 100 / c.length;
        return `linear-gradient(90deg, ${c.map((x, i) => `${x} ${i * paso}% ${(i + 1) * paso}%`).join(', ')})`;
    };

    function abrirCalendario() {
        if (!esAdmin()) { aviso('Solo el administrador puede editar el calendario', 'warning'); return; }
        copia = JSON.parse(JSON.stringify(typeof _calendarioDias !== 'undefined' ? _calendarioDias : {}));
        const f = fechaSim || momentoDeReloj().fecha;
        mes = new Date(f.getFullYear(), f.getMonth(), 1);
        $('#v3-cal-error').hidden = true;
        pintarTiposCal();
        pintarCal();
        dlg.hidden = false;
        $('#v3-cal-tipos [aria-checked="true"]')?.focus();
    }
    function pintarTiposCal() {
        $('#v3-cal-tipos').innerHTML = ORDEN.map(t => `<button type="button" role="radio" class="v3-cal-tipo" data-tipo="${t}"
                aria-checked="${t === tipoSel}"><i style="background:${TIPOS[t]?.color || '#ccc'}"></i>${escapar(TIPOS[t]?.label || t)}</button>`).join('') +
            `<button type="button" role="radio" class="v3-cal-tipo" data-tipo="reset" aria-checked="${tipoSel === 'reset'}"><i style="background:#fff;border:1px solid #d4d4d0"></i>Por defecto</button>`;
    }
    function pintarCal() {
        $('#v3-cal-mes').textContent = `${MESES[mes.getMonth()][0].toUpperCase() + MESES[mes.getMonth()].slice(1)} ${mes.getFullYear()}`;
        const hoy = clave(new Date());
        const primero = (mes.getDay() + 6) % 7;                      // lunes = 0
        const dias = new Date(mes.getFullYear(), mes.getMonth() + 1, 0).getDate();
        let html = ['L', 'M', 'X', 'J', 'V', 'S', 'D'].map(d => `<span class="v3-cal-cab">${d}</span>`).join('');
        html += '<span></span>'.repeat(primero);
        for (let d = 1; d <= dias; d++) {
            const f = new Date(mes.getFullYear(), mes.getMonth(), d), k = clave(f), tipos = tiposDe(f);
            const etq = tipos.length ? tipos.map(t => TIPOS[t]?.label || t).join(' + ') : 'sin tipo';
            html += `<button type="button" class="v3-cal-dia${k === hoy ? ' hoy' : ''}${k in copia ? ' propio' : ''}" data-dia="${k}"
                style="background:${fondo(tipos)}" aria-label="${d} de ${MESES[mes.getMonth()]}: ${escapar(etq)}${k in copia ? ' (cambiado)' : ''}"
                title="${escapar(etq)}"><span>${d}</span></button>`;
        }
        $('#v3-cal-rejilla').innerHTML = html;
    }
    function alternarDia(k) {
        const [a, m, d] = k.split('-').map(Number), f = new Date(a, m - 1, d);
        if (tipoSel === 'reset') { delete copia[k]; pintarCal(); return; }
        const arr = tiposDe(f).slice();
        const i = arr.indexOf(tipoSel);
        if (i >= 0) arr.splice(i, 1); else arr.push(tipoSel);
        arr.sort((x, y) => ORDEN.indexOf(x) - ORDEN.indexOf(y));
        const def = porDefecto(f);
        if (arr.length === def.length && arr.every((t, j) => t === def[j])) delete copia[k]; else copia[k] = arr;
        pintarCal();
    }
    async function guardarCalendario() {
        const btn = $('[data-accion="cal-guardar"]', dlg), err = $('#v3-cal-error');
        btn.disabled = true;
        try {
            const r = await fetch('/api/calendario', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                credentials: 'same-origin', body: JSON.stringify({ dias: copia }) });
            let d = {};
            try { d = await r.json(); } catch (_) { /* sin JSON */ }
            if (!r.ok || d.error) throw new Error(d.error || (r.status === 401 || r.status === 403 ? 'Solo el administrador puede editar el calendario' : `Error ${r.status}`));
            _calendarioDias = copia;                                    // calendar-manager.js
            if (typeof _guardarEnLocalStorage === 'function') _guardarEnLocalStorage();
            dlg.hidden = true;
            aviso('Calendario guardado', 'info');
            pintar();
            if (est()?.activo && fechaSim) simular(fechaSim);
            document.dispatchEvent(new CustomEvent('v3:incidencias', { detail: { tipo: 'calendario' } }));
        } catch (e) {
            err.textContent = e.message || 'No se pudo guardar el calendario';
            err.hidden = false;
        } finally {
            btn.disabled = false;
        }
    }
    dlg.addEventListener('click', async e => {
        const t = e.target.closest('[data-tipo]');
        if (t) { tipoSel = t.dataset.tipo; pintarTiposCal(); return; }
        const dia = e.target.closest('[data-dia]');
        if (dia) { alternarDia(dia.dataset.dia); return; }
        const b = e.target.closest('[data-accion]');
        if (!b) return;
        const a = b.dataset.accion;
        if (a === 'cerrar-cal') dlg.hidden = true;
        else if (a === 'cal-anterior') { mes = new Date(mes.getFullYear(), mes.getMonth() - 1, 1); pintarCal(); }
        else if (a === 'cal-siguiente') { mes = new Date(mes.getFullYear(), mes.getMonth() + 1, 1); pintarCal(); }
        else if (a === 'cal-guardar') guardarCalendario();
        else if (a === 'cal-restablecer') {
            const r = await window.v3Confirmar('Restablecer el calendario',
                'Se quitan todos los cambios y vuelven los valores por defecto (se aplica al pulsar Guardar).',
                [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Restablecer', tipo: 'peligro' }]);
            if (r === 'si') { copia = {}; pintarCal(); }
        }
    });
    dlg.addEventListener('mousedown', e => { if (e.target === dlg) dlg.hidden = true; });
    dlg.addEventListener('keydown', e => { if (e.key === 'Escape' && !window.v3ConfirmarAbierto?.()) { e.stopPropagation(); dlg.hidden = true; } });
    $('#v3-mom-calendario').addEventListener('click', abrirCalendario);
    document.addEventListener('v3:menu', e => { if (e.detail === 'calendario') abrirCalendario(); });

    pintar();
    console.info('[v3] Momento listo');
})();
