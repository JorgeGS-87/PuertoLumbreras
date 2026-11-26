/**
 * offline-hooks.js
 * Utilidades de depuración de los módulos offline.
 *
 * La caché del grafo la dispara layer-manager.js llamando directamente a
 * GeoRutaSyncManager.cachearGrafo(); no hace falta interceptar fetch.
 */
(function () {
    'use strict';

    // Ayudas para la consola: _debugOffline.pendientes(), .dijkstraOk(), ...
    window._debugOffline = {
        pendientes: () => OfflineStore.obtenerPendientes(),
        todos:      () => OfflineStore.obtenerTodos(),
        grafoMeta:  () => OfflineStore.cargarMetaGrafo(),
        dijkstraOk: () => DijkstraOffline.estaListo(),
        online:     () => SyncManager.estaOnline(),
        forzarSync: () => SyncManager.sincronizarPendientes(),
    };

    console.info('[offline-hooks] Ayudas de depuración offline instaladas');
})();