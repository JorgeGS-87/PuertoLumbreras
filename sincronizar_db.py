"""
sincronizar_db.py
Descarga capas desde Overpass (OpenStreetMap) hacia DB/originales/ con metadatos.
No toca el grafo de rutas: el motor sigue usando sus capas actuales.

Uso manual:   python sincronizar_db.py            (todas)
              python sincronizar_db.py vias pois  (algunas)
"""
import hashlib
import json
import logging
import os
import sys
import threading
from datetime import datetime, timezone

import requests

log = logging.getLogger(__name__)

BASE_DIR     = os.path.dirname(os.path.abspath(__file__))
ORIG_DIR     = os.path.join(BASE_DIR, 'DB', 'originales')
OVERPASS_URL = os.environ.get('OVERPASS_URL', 'https://overpass-api.de/api/interpreter')
USER_AGENT   = 'GeoRuta/1.0 (proyecto TFT, Puerto Lumbreras)'
# Recuadro aproximado (sur, oeste, norte, este). Configurable con DB_BBOX.
BBOX = tuple(float(x) for x in os.environ.get('DB_BBOX', '37.45,-1.92,37.62,-1.69').split(','))

CAPAS = {
    'vias': {
        'fuente':   'OpenStreetMap (Overpass API)',
        'licencia': 'ODbL © OpenStreetMap contributors',
        'filtro':   'way["highway"]({bbox});',
        'salida':   'out geom tags;',
    },
    'pois': {
        'fuente':   'OpenStreetMap (Overpass API)',
        'licencia': 'ODbL © OpenStreetMap contributors',
        'filtro':   'nwr["amenity"]({bbox});nwr["shop"]({bbox});nwr["tourism"]({bbox});',
        'salida':   'out center tags;',
    },
}

_detener = threading.Event()
os.makedirs(ORIG_DIR, exist_ok=True)


def _ahora():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')

def _ruta_geo(nombre):
    return os.path.join(ORIG_DIR, f'{nombre}.geojson')

def _ruta_meta(nombre):
    return os.path.join(ORIG_DIR, f'{nombre}.meta.json')

def _leer_meta(ruta):
    if not os.path.isfile(ruta):
        return None
    with open(ruta, encoding='utf-8') as f:
        return json.load(f)

def _escribir_meta(ruta, meta):
    with open(ruta, 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

def _escribir_atomico(ruta, blob):
    tmp = ruta + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(blob)
    os.replace(tmp, ruta)   # nunca deja un GeoJSON a medias


def _consulta(cfg):
    s, w, n, e = BBOX
    bb = f'{s},{w},{n},{e}'
    return '[out:json][timeout:90];(' + cfg['filtro'].format(bbox=bb) + ');' + cfg['salida']

def _descargar(cfg):
    r = requests.post(OVERPASS_URL, data={'data': _consulta(cfg)},
                      headers={'User-Agent': USER_AGENT}, timeout=150)
    r.raise_for_status()
    d = r.json()
    if 'elements' not in d:   # Overpass responde 200 con un 'remark' si agota el tiempo
        raise RuntimeError('Overpass sin elementos: ' + str(d.get('remark', ''))[:200])
    return d['elements']

def _a_geojson(elementos, nombre):
    feats = []
    for el in elementos:
        ident = f"{el['type']}/{el['id']}"
        props = dict(el.get('tags', {}))
        props['osm_id'] = ident
        if nombre == 'vias':
            geom = el.get('geometry') or []
            if el['type'] != 'way' or len(geom) < 2:
                continue
            g = {'type': 'LineString', 'coordinates': [[p['lon'], p['lat']] for p in geom]}
        else:
            if el['type'] == 'node':
                lat, lon = el.get('lat'), el.get('lon')
            else:
                c = el.get('center') or {}
                lat, lon = c.get('lat'), c.get('lon')
            if lat is None or lon is None:
                continue
            g = {'type': 'Point', 'coordinates': [lon, lat]}
        feats.append({'type': 'Feature', 'id': ident, 'properties': props, 'geometry': g})
    feats.sort(key=lambda f: f['id'])   # orden estable: el hash no cambia por el orden de Overpass
    return {'type': 'FeatureCollection', 'features': feats}


def sincronizar(nombre):
    """Descarga una capa. Devuelve (ok, meta). Si falla, conserva la copia anterior."""
    cfg  = CAPAS[nombre]
    meta = _leer_meta(_ruta_meta(nombre)) or {
        'capa': nombre, 'fuente': cfg['fuente'], 'licencia': cfg['licencia'],
        'url': OVERPASS_URL, 'bbox': list(BBOX),
    }
    ahora = _ahora()
    try:
        fc   = _a_geojson(_descargar(cfg), nombre)
        blob = json.dumps(fc, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        h    = hashlib.sha256(blob).hexdigest()
        cambio = h != meta.get('sha256') or not os.path.isfile(_ruta_geo(nombre))
        if cambio:
            _escribir_atomico(_ruta_geo(nombre), blob)
            meta.update(bbox=list(BBOX), descargada_en=ahora, sha256=h, elementos=len(fc['features']))
        meta.update(comprobada_en=ahora, ultimo_error=None, cambio_en_comprobacion=cambio)
        log.info("Capa %s: %d elementos (%s)", nombre, len(fc['features']),
                 'actualizada' if cambio else 'sin cambios')
        ok = True
    except Exception as e:
        log.exception("Fallo al sincronizar %s; se conserva la copia anterior", nombre)
        meta.update(comprobada_en=ahora, ultimo_error=str(e)[:300])
        ok = False
    _escribir_meta(_ruta_meta(nombre), meta)
    return ok, meta


def _necesita(nombre, intervalo_s):
    meta = _leer_meta(_ruta_meta(nombre))
    if not meta or not meta.get('comprobada_en') or not os.path.isfile(_ruta_geo(nombre)):
        return True
    ult = datetime.fromisoformat(meta['comprobada_en'])
    if meta.get('ultimo_error'):
        return (datetime.now(timezone.utc) - ult).total_seconds() >= 3600
    return (datetime.now(timezone.utc) - ult).total_seconds() >= intervalo_s

def _ciclo(intervalo_s):
    while not _detener.is_set():
        for nombre in CAPAS:
            if _necesita(nombre, intervalo_s):
                sincronizar(nombre)
            _detener.wait(5)          # pausa entre consultas: cortesía con Overpass
        _detener.wait(min(intervalo_s, 3600))

def iniciar(intervalo_horas):
    """Arranca el ciclo en segundo plano. Con 0 o negativo, no hace nada."""
    if intervalo_horas <= 0:
        return None
    t = threading.Thread(target=_ciclo, args=(intervalo_horas * 3600,),
                         name='db-sync', daemon=True)
    t.start()
    return t

def detener():
    _detener.set()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    objetivos = sys.argv[1:] or list(CAPAS)
    for n in objetivos:
        if n not in CAPAS:
            print(f'Capa desconocida: {n}. Opciones: {", ".join(CAPAS)}')
            continue
        ok, meta = sincronizar(n)
        print(n, 'OK' if ok else 'ERROR')
        print(json.dumps(meta, ensure_ascii=False, indent=2))