/**
 * v3-momento-reglas.js — Reglas de Momento ligadas al calendario (solo v3, fase 4).
 *
 * La simulación de v1 (time.js, PERIODOS_CRITICOS) decide solo por día de la
 * semana y hora. En la v3 también cuenta el tipo de día que ya calcula el
 * calendario (tiposDia de calendar-manager.js):
 *   · Colegios: solo en días lectivos.   · Oficinas: solo en días laborables.
 *   · En festivo no hay horario escolar ni laboral.
 *   · Un festivo entre semana se comporta como domingo (misa, ocio, farmacias
 *     cerradas…); sábado y domingo siguen siendo sábado y domingo.
 *
 * Sin DOM ni Leaflet: lo prueba tests/test_momento_reglas.py con Deno.
 * Expone window.V3MomentoReglas.
 */
(function (raiz) {
    'use strict';

    // Mismos factores que time.js (_factorInterno)
    const FACTOR = { alta: 1.6, media: 1.3, baja: 1.1 };
    // Tipo de día que necesita cada categoría para estar activa
    const REQUIERE = { colegios: 'lectivo', oficinas: 'laborable' };
    const LETRA = ['', 'L', 'M', 'X', 'J', 'V', 'S', 'D'];

    const esFestivo = tipos => Array.isArray(tipos) && tipos.includes('festivo');

    /** Día (1 = lunes … 7 = domingo) con el que se evalúan los horarios semanales. */
    function diaEfectivo(fecha, tipos) {
        const d = fecha.getDay() || 7;
        return esFestivo(tipos) && d <= 5 ? 7 : d;
    }

    /** ¿Puede estar activa la categoría ese tipo de día? */
    function categoriaPermitida(categoria, tipos) {
        const req = REQUIERE[categoria];
        if (!req) return true;
        return Array.isArray(tipos) && tipos.includes(req) && !esFestivo(tipos);
    }

    /** Factor de la categoría en esa fecha y hora (1 si no está activa). */
    function factorCategoria(categoria, config, fecha, tipos) {
        if (!config || !categoriaPermitida(categoria, tipos)) return 1;
        if (!config.dias.includes(diaEfectivo(fecha, tipos))) return 1;
        const hora = fecha.getHours() + fecha.getMinutes() / 60;
        const h = config.horarios.find(x => hora >= x.inicio && hora <= x.fin);
        return h ? (FACTOR[h.intensidad] || 1) : 1;
    }

    // ── Texto del horario generado desde los datos ("L-V 8-9, 13:30-14:30 h") ──
    function textoHora(h) {
        const hh = Math.floor(h), mm = Math.round((h - hh) * 60);
        return mm ? `${hh}:${String(mm).padStart(2, '0')}` : String(hh);
    }
    function textoDias(dias) {
        const d = [...dias].sort((a, b) => a - b);
        if (d.length === 7) return 'Todos los días';
        const tramos = [];
        let ini = d[0], fin = d[0];
        for (let i = 1; i <= d.length; i++) {
            if (d[i] === fin + 1) { fin = d[i]; continue; }
            tramos.push(ini === fin ? LETRA[ini] : (fin === ini + 1 ? `${LETRA[ini]}, ${LETRA[fin]}` : `${LETRA[ini]}-${LETRA[fin]}`));
            ini = fin = d[i];
        }
        return tramos.join(', ');
    }
    function textoHorario(config) {
        const franjas = [...config.horarios].sort((a, b) => a.inicio - b.inicio)
            .map(h => `${textoHora(h.inicio)}-${textoHora(h.fin)}`).join(', ');
        return `${textoDias(config.dias)} ${franjas} h`;
    }

    raiz.V3MomentoReglas = { FACTOR, REQUIERE, diaEfectivo, categoriaPermitida, factorCategoria, textoHorario, textoDias };
})(typeof window !== 'undefined' ? window : globalThis);
