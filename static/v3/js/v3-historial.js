/**
 * v3-historial.js — Panel Historial de la v3 (fase 4).
 *
 * Guardado: cada ruta calculada en Cómo llegar ('v3:ruta') se guarda cuando
 * lleva 3 s sin cambiar, una vez por combinación (origen, destino, vehículo,
 * emergencia) y nunca repitiendo la última entrada. Solo registrados y admin
 * (el servidor responde 401 al invitado).
 *
 * Formato de v1 sin cambios (/api/historial/guardar): `vehiculo` sigue siendo
 * 'emergencia' con emergencia y si no coche/camion/pie; el dato completo va en
 * geojson_ruta.properties.georuta = { vehiculo, emergencia, opciones }, que v1 ignora.
 *
 * Lista: /api/historial devuelve origen_nombre / destino_nombre (calle más
 * cercana para las entradas antiguas con coordenadas). Pulsar una entrada la
 * repite en Cómo llegar (window.v3RutaCargar) con los obstáculos actuales.
 */
(function () {
    'use strict';
    if (typeof map === 'undefined' || typeof L === 'undefined') return;

    const $ = (sel, raiz) => (raiz || document).querySelector(sel);
    const aviso = (t, tipo) => window.v3Aviso?.(t, tipo);
    const escapar = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const ESPERA_MS = 3000;
    const VEHICULO = { coche: 'Turismo', camion: 'Camión', pie: 'A pie' };
    const rol = () => (window.v3Sesion && window.v3Sesion.rol) || 'invitado';
    const conCuenta = () => rol() === 'registrado' || rol() === 'admin';

    const lista = $('#v3-hist-lista');
    let rutas = [];                 // última lista del servidor
    let guardadas = new Set();      // combinaciones guardadas en esta página
    let ultima = null;              // combinación de la entrada más reciente
    let tGuardar = null;

    const r5 = x => Number(x).toFixed(5);
    const clave = (o, d, modo, emerg) => `${r5(o.lat)},${r5(o.lon)}|${r5(d.lat)},${r5(d.lon)}|${modo}|${emerg ? 1 : 0}`;

    // Vehículo y emergencia de una entrada (nuevas: properties.georuta; antiguas: columna vehiculo)
    function datosVehiculo(r) {
        const g = r.geojson_ruta && r.geojson_ruta.properties && r.geojson_ruta.properties.georuta;
        if (g && g.vehiculo) return { modo: g.vehiculo, emerg: !!g.emergencia, opc: g.opciones || null };
        if (r.vehiculo === 'emergencia') return { modo: 'coche', emerg: true, opc: null };   // v1: se perdía si era camión
        return { modo: VEHICULO[r.vehiculo] ? r.vehiculo : 'coche', emerg: false, opc: null };
    }
    function claveDe(r) {
        if (!r.origen_coords || !r.destino_coords) return null;
        const v = datosVehiculo(r);
        return clave({ lat: r.origen_coords[0], lon: r.origen_coords[1] }, { lat: r.destino_coords[0], lon: r.destino_coords[1] }, v.modo, v.emerg);
    }

    // ── Guardar ──────────────────────────────────────────────────────────────
    document.addEventListener('v3:ruta', e => {
        clearTimeout(tGuardar);
        const det = e.detail;
        if (!det || !conCuenta()) return;
        tGuardar = setTimeout(() => guardar(det), ESPERA_MS);
    });

    async function guardar(det) {
        const k = clave(det.origen, det.destino, det.modo, det.emerg);
        if (guardadas.has(k) || k === ultima) return;
        const p = det.ruta.ruta.properties || {};
        const cuerpo = {
            origen_label: det.origen.texto || '',
            destino_label: det.destino.texto || '',
            tiempo_min: p.tiempo_minutos ?? null,
            distancia_km: p.distancia_km ?? null,
            vehiculo: det.emerg ? 'emergencia' : det.modo,
            origen_coords: [det.origen.lat, det.origen.lon],
            destino_coords: [det.destino.lat, det.destino.lon],
            geojson_ruta: {
                type: 'Feature', geometry: det.ruta.ruta.geometry,
                properties: { tiempo_minutos: p.tiempo_minutos ?? null, distancia_km: p.distancia_km ?? null,
                    georuta: { vehiculo: det.modo, emergencia: !!det.emerg, opciones: det.opc } },
            },
        };
        guardadas.add(k);
        try {
            const r = await fetch('/api/historial/guardar', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                credentials: 'same-origin', body: JSON.stringify(cuerpo) });
            if (!r.ok) throw new Error(String(r.status));
            ultima = k;
            if (window.v3Estado?.panel === 'historial') cargar();
        } catch (_) {
            guardadas.delete(k);              // se reintentará con el próximo cálculo
        }
    }

    // ── Lista ────────────────────────────────────────────────────────────────
    const fmtTiempo = min => {
        if (min == null || isNaN(min)) return '';
        const s = Math.round(min * 60);
        if (s < 60) return s + ' s';
        const m = Math.floor(s / 60), r = s % 60;
        if (m >= 60) return `${Math.floor(m / 60)} h ${m % 60} min`;
        return r && m < 10 ? `${m} min ${r} s` : `${Math.round(min)} min`;
    };
    const fmtFecha = iso => {
        if (!iso) return '';
        const d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + 'Z');   // el servidor guarda en UTC
        return isNaN(d) ? '' : d.toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
    };

    function pintar() {
        const invitado = !conCuenta();
        $('#v3-hist-invitado').hidden = !invitado;
        $('#v3-hist-borrar').hidden = invitado || !rutas.length;
        if (invitado) { lista.innerHTML = ''; return; }
        if (!rutas.length) {
            lista.innerHTML = '<div class="v3-pendiente">Aún no hay rutas. Las que calcules en Cómo llegar se guardan aquí solas.</div>';
            return;
        }
        lista.innerHTML = rutas.map((r, i) => {
            const v = datosVehiculo(r);
            const veh = v.emerg ? `${VEHICULO[v.modo] || 'Turismo'} · Emergencia` : (VEHICULO[v.modo] || 'Turismo');
            const repetible = r.origen_coords && r.destino_coords;
            return `<div class="v3-hist-item">
                <button type="button" class="v3-hist-ruta v3-hov" data-i="${i}" ${repetible ? '' : 'disabled'}
                    title="${repetible ? 'Repetir esta ruta' : 'Entrada sin coordenadas'}">
                    <span class="v3-hist-puntos">
                        <span class="v3-hist-o"><i></i><span class="v3-hist-txt">${escapar(r.origen_nombre || r.origen_label || 'Origen')}</span></span>
                        <span class="v3-hist-d"><i></i><span class="v3-hist-txt">${escapar(r.destino_nombre || r.destino_label || 'Destino')}</span></span>
                    </span>
                    <span class="v3-hist-meta">
                        <strong>${escapar(fmtTiempo(r.tiempo_min))}</strong>
                        <span class="${v.emerg ? 'emerg' : ''}">${escapar(veh)}</span>
                        <small>${escapar(fmtFecha(r.fecha))}</small>
                    </span>
                </button>
                <button type="button" class="v3-hist-borrar v3-hov" data-borrar="${r.id}" aria-label="Borrar esta ruta" title="Borrar">${window.v3SvgBorrar || '✕'}</button>
            </div>`;
        }).join('');
    }

    async function cargar() {
        if (!conCuenta()) { rutas = []; pintar(); return; }
        try {
            const r = await fetch('/api/historial', { credentials: 'same-origin' });
            if (!r.ok) throw new Error(String(r.status));
            rutas = (await r.json()).rutas || [];
            ultima = rutas.length ? claveDe(rutas[0]) : null;
        } catch (_) {
            lista.innerHTML = '<div class="v3-pendiente">No se pudo cargar el historial.</div>';
            return;
        }
        pintar();
    }

    lista.addEventListener('click', async e => {
        const b = e.target.closest('[data-borrar]');
        if (b) {
            const r = await fetch(`/api/historial/${encodeURIComponent(b.dataset.borrar)}`, { method: 'DELETE', credentials: 'same-origin' }).catch(() => null);
            if (!r || !r.ok) { aviso('No se pudo borrar la ruta', 'error'); return; }
            guardadas = new Set();
            cargar();
            return;
        }
        const it = e.target.closest('[data-i]');
        if (!it) return;
        const r = rutas[Number(it.dataset.i)];
        if (!r || !r.origen_coords || !r.destino_coords) return;
        const v = datosVehiculo(r);
        window.v3RutaCargar?.({
            origen: { lat: r.origen_coords[0], lon: r.origen_coords[1], texto: r.origen_nombre || r.origen_label || '' },
            destino: { lat: r.destino_coords[0], lon: r.destino_coords[1], texto: r.destino_nombre || r.destino_label || '' },
            modo: v.modo, emerg: v.emerg, opc: v.opc,
        });
    });

    $('#v3-hist-borrar').addEventListener('click', async () => {
        const r = await window.v3Confirmar('Borrar historial', rutas.length === 1 ? 'Se borrará tu ruta guardada.' : `Se borrarán tus ${rutas.length} rutas guardadas.`,
            [{ id: 'no', texto: 'Cancelar' }, { id: 'si', texto: 'Borrar', tipo: 'peligro' }]);
        if (r !== 'si') return;
        const fallos = (await Promise.all(rutas.map(x =>
            fetch(`/api/historial/${x.id}`, { method: 'DELETE', credentials: 'same-origin' }).then(res => res.ok).catch(() => false)))).filter(ok => !ok).length;
        guardadas = new Set();
        if (fallos) aviso(`No se pudieron borrar ${fallos} rutas`, 'error'); else aviso('Historial borrado', 'info');
        cargar();
    });
    $('[data-accion="hist-entrar"]').addEventListener('click', () => window.v3AbrirAcceso?.('entrar'));

    document.addEventListener('v3:panel', e => { if (e.detail === 'historial') cargar(); });
    document.addEventListener('v3:sesion', () => {
        guardadas = new Set(); ultima = null; rutas = [];
        cargar();                        // también para saber cuál es la última entrada
    });

    // «Ver mi historial» en Mi cuenta: en Escritorio abre el panel sin recargar
    document.addEventListener('click', e => {
        const a = e.target.closest('[data-accion="ver-historial"]');
        if (!a || !window.v3AbrirPanel) return;
        e.preventDefault();
        const dlg = $('#v3-dlg-cuenta');
        if (dlg) dlg.hidden = true;
        if (window.v3Estado?.panel !== 'historial') window.v3AbrirPanel('historial');
    });

    if (conCuenta()) cargar();           // última entrada guardada (para no repetirla)
    console.info('[v3] Historial listo');
})();
