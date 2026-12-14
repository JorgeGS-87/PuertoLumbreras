"""
capas_init.py
Carga de las capas por defecto al arrancar el servidor: vías (y su grafo),
puntos de interés y portales.
Extraído de app.py como parte de la reorganización en blueprints (paso 9/9).
"""
import os

import state
from puntos_bp import leer_puntos_zip
from utils_geo import EPSG4258, _normalizar_nombre_via
from vias_bp import _cargar_vias_defecto

import logging
log = logging.getLogger(__name__)


def cargar_capas_arranque():
    """Carga Vías_PuertoLumbreras.zip, PuntosDinteres.zip y Num_portal.geojson."""
    # ── Vías + grafo ─────────────────────────────────────────────────────────
    try:
        gdf, grafo = _cargar_vias_defecto()
        with state._vias_lock:
            state.vias_gdf, state.grafo_vias = gdf, grafo
    except Exception as e:
        log.exception("No se pudieron cargar las vías por defecto")

    # ── Puntos de interés ────────────────────────────────────────────────────
    # Fase 6b: si existe DB/capas/puntos_interes.gpkg (editado en /tabla), de ahí
    dic_tabla = None
    try:
        import almacen_capas
        dic_tabla = almacen_capas.pois_por_tipo()
    except Exception:
        log.exception("No se pudo leer DB/capas/puntos_interes.gpkg: se usa el zip")
    puntos_path = os.path.join('static', 'data', 'PuntosDinteres.zip')
    if dic_tabla:
        with state._puntos_lock:
            state.PuntosDinteres_dic.update(dic_tabla)
        log.info("Puntos de interés cargados de DB/capas: %d capas", len(dic_tabla))
    elif os.path.exists(puntos_path):
        try:
            nuevo_dic, _, _ = leer_puntos_zip(puntos_path)
            if nuevo_dic:
                with state._puntos_lock:
                    state.PuntosDinteres_dic.update(nuevo_dic)
            log.info("Puntos de interés cargados: %d capas, %d POIs",
                    len(state.PuntosDinteres_dic),
                    sum(len(v) for v in state.PuntosDinteres_dic.values()))
        except Exception as e:
            log.exception("No se pudo cargar PuntosDinteres.zip")

    # ── Portales ─────────────────────────────────────────────────────────────
    portales_path = os.path.join('static', 'data', 'Num_portal.geojson')
    if os.path.exists(portales_path):
        try:
            gdf = EPSG4258(portales_path)
            gdf['_nombre_norm'] = gdf['nombre_via'].apply(_normalizar_nombre_via)
            gdf['_numero_str']  = gdf['numero'].fillna('').astype(str).str.strip()
            state.portales_gdf = gdf
            log.info("Portales cargados: %d registros", len(gdf))
        except Exception as e:
            log.exception("No se pudo cargar Num_portal.geojson")