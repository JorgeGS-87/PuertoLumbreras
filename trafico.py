"""
trafico.py
Contrato interno de factores de tráfico. rutas_bp.py no sabe de qué proveedor
viene el dato: solo llama a aplicar_trafico_real().

Prioridad por tramo:
  1. Dato real (TomTom Traffic Flow) si hay clave, cuota y confianza suficiente.
  2. factor_momento del cliente (simulación), que rutas_bp aplica si el tramo no está aquí.
  3. Factor 1.0.
"""
import logging
import math
import os
import time

import requests

log = logging.getLogger(__name__)

FACTOR_MAX      = 3.0          # tope de penalización por tráfico
CONFIANZA_MIN   = 0.5          # por debajo, el dato de TomTom se ignora
TTL_SEGUNDOS    = 3 * 3600     # caché por celda (controla la cuota)
CELDA_GRADOS    = 0.0025       # ~250 m de lado a la latitud de Murcia
TIMEOUT_S       = 3

_URL_FLOW = 'https://api.tomtom.com/traffic/services/4/flowSegmentData/absolute/10/json'


class TomTomFlowProvider:
    """Factor de tráfico por punto, con caché por celda. Solo en el servidor."""

    def __init__(self, clave):
        self._clave = clave
        self._cache = {}          # celda -> (factor | None, instante)
        self.peticiones = 0       # contador para vigilar la cuota

    def _celda(self, lat, lon):
        return (math.floor(lat / CELDA_GRADOS), math.floor(lon / CELDA_GRADOS))

    def factor_en(self, lat, lon):
        celda = self._celda(lat, lon)
        entrada = self._cache.get(celda)
        if entrada and time.time() - entrada[1] < TTL_SEGUNDOS:
            return entrada[0]

        factor = None
        try:
            r = requests.get(_URL_FLOW, timeout=TIMEOUT_S, params={
                'point': f'{lat},{lon}', 'unit': 'KMPH', 'key': self._clave})
            self.peticiones += 1
            r.raise_for_status()
            d = r.json()['flowSegmentData']
            v, vl = d.get('currentSpeed'), d.get('freeFlowSpeed')
            if v and vl and v > 0 and d.get('confidence', 0) >= CONFIANZA_MIN:
                factor = min(FACTOR_MAX, max(1.0, vl / v))
        except Exception:
            log.warning("TomTom Flow no disponible en la celda %s; se usa la simulación", celda)

        self._cache[celda] = (factor, time.time())   # también se cachea el fallo
        return factor


_proveedor = None

def _proveedor_activo():
    global _proveedor
    if os.environ.get('TRAFICO_PROVEEDOR', '').lower() != 'tomtom':
        return None
    clave = os.environ.get('TOMTOM_API_KEY', '').strip()
    if not clave:
        return None
    if _proveedor is None:
        _proveedor = TomTomFlowProvider(clave)
    return _proveedor


def aplicar_trafico_real(G, pto_ori, pto_dst, margen_m=300):
    """
    Multiplica el peso de cada arista del corredor origen-destino por el factor
    real de tráfico. Devuelve el conjunto de aristas (u, v) con dato real, para
    que rutas_bp no les aplique además la simulación Momento.
    Si no hay proveedor activo, no hace nada y devuelve un conjunto vacío.
    """
    prov = _proveedor_activo()
    if prov is None:
        return set()

    m = margen_m / 111000.0
    lat_min = min(pto_ori[1], pto_dst[1]) - m
    lat_max = max(pto_ori[1], pto_dst[1]) + m
    lon_min = min(pto_ori[0], pto_dst[0]) - m
    lon_max = max(pto_ori[0], pto_dst[0]) + m

    reales = set()
    for u, v, d in G.edges(data=True):
        mlat = (u[1] + v[1]) / 2
        mlon = (u[0] + v[0]) / 2
        if not (lat_min <= mlat <= lat_max and lon_min <= mlon <= lon_max):
            continue
        f = prov.factor_en(mlat, mlon)
        if f is None:
            continue
        d['weight'] *= f
        reales.add((u, v))

    log.info("Tráfico real: %d tramos con dato, %d peticiones acumuladas",
             len(reales), prov.peticiones)
    return reales