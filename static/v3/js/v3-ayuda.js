/**
 * v3-ayuda.js — Panel Ayuda de la v3 (fase 4): subvistas Documentación,
 * Contacto y Créditos dentro del panel («‹ Ayuda» para volver), URL de los
 * servicios OGC con el origen real de la página (también detrás del túnel) y
 * entradas del menú ☰ (evento 'v3:menu' ayuda-…). El contenido está en la plantilla.
 */
(function () {
    'use strict';
    const $ = (sel, raiz) => (raiz || document).querySelector(sel);
    const $$ = (sel, raiz) => Array.from((raiz || document).querySelectorAll(sel));
    const seccion = $('#v3-panel [data-seccion="ayuda"]');
    if (!seccion) return;

    function verVista(nombre) {
        $$('.v3-ayuda-vista', seccion).forEach(v => { v.hidden = v.dataset.vista !== nombre; });
        const titulos = { inicio: 'Ayuda', documentacion: 'Documentación', contacto: 'Contacto', creditos: 'Créditos' };
        if (window.v3Estado?.panel === 'ayuda') $('#v3-panel-titulo').textContent = titulos[nombre] || 'Ayuda';
        const vista = $(`.v3-ayuda-vista[data-vista="${nombre}"]`, seccion);
        (vista?.querySelector('.v3-volver') || vista?.querySelector('a, button'))?.focus();
    }
    seccion.addEventListener('click', e => {
        const b = e.target.closest('[data-ayuda]');
        if (b) { verVista(b.dataset.ayuda); return; }
        const copiar = e.target.closest('[data-copiar]');
        if (copiar) {
            const campo = copiar.parentElement.querySelector('input');
            const hecho = () => { copiar.textContent = 'Copiado'; setTimeout(() => { copiar.textContent = 'Copiar'; }, 1500); };
            navigator.clipboard?.writeText(campo.value).then(hecho, () => { campo.select(); try { document.execCommand('copy'); hecho(); } catch (_) { /* a mano */ } });
        }
    });
    // URL de los servicios con el origen real de la página
    $$('[data-ogc]', seccion).forEach(i => { i.value = `${location.origin}${i.dataset.ogc}?SERVICE=${i.dataset.ogc.slice(1).toUpperCase()}&REQUEST=GetCapabilities`; });

    // Al abrir el panel desde el rail, se empieza por el inicio
    document.addEventListener('v3:panel', e => { if (e.detail === 'ayuda' && !abriendoVista) verVista('inicio'); });
    let abriendoVista = false;
    document.addEventListener('v3:menu', e => {
        const m = /^ayuda-(documentacion|contacto|creditos)$/.exec(e.detail || '');
        if (!m) return;
        abriendoVista = true;
        if (window.v3Estado?.panel !== 'ayuda') window.v3AbrirPanel?.('ayuda');
        abriendoVista = false;
        verVista(m[1]);
    });
})();
