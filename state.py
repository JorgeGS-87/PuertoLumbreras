"""
state.py
Estado global compartido de capas GIS cargadas en memoria: vías, grafo de
routing, puntos de interés y portales. Vive en un módulo aparte para que
cualquier blueprint pueda leerlo y modificarlo de forma coherente.

IMPORTANTE: siempre se accede como `state.nombre_variable` (import state),
nunca como `from state import nombre_variable` — esa forma copiaría el
valor en el momento del import y dejaría de ver las reasignaciones
posteriores hechas por otros módulos.
Extraído de app.py como parte de la reorganización en blueprints (paso 4/9).
"""
import threading as _threading

# ── Locks ──────────────────────────────────────────────────────────────────
_vias_lock     = _threading.RLock()   # protege vias_gdf, grafo_vias, vias_es_personalizada
_puntos_lock   = _threading.RLock()   # protege PuntosDinteres_dic
_pois_shp_lock = _threading.Lock()    # protege operaciones sobre la capa _manual de POIs

# ── Capas en memoria ─────────────────────────────────────────────────────────
vias_gdf              = None   # GeoDataFrame de las vías cargadas ya limpias
grafo_vias            = None   # Grafo de NetworkX construido a partir de vias_gdf
vias_es_personalizada = False  # True si vias_gdf proviene de una capa subida por el usuario
PuntosDinteres_dic    = {}
portales_gdf          = None   # GeoDataFrame de portales (Num_portal.geojson)