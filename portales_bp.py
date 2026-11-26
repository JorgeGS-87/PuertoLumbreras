"""
portales_bp.py
Blueprint de búsqueda de portales (numeración postal): búsqueda por calle y
número, listado de números de una calle, portal más cercano a unas
coordenadas, y estado de la capa.
Extraído de app.py como parte de la reorganización en blueprints (paso 5/9).
"""
import pandas as pd
from flask import Blueprint, jsonify, request

import state
from utils_geo import distanciaLatLon, _normalizar_nombre_via

import logging
log = logging.getLogger(__name__)

portales_bp = Blueprint('portales_bp', __name__)


@portales_bp.route('/api/buscar-portal')
def buscar_portal():
    """
    Busca portales (calle + número) en el GeoJSON de numeración postal.

    Query params:
      q      → texto libre, ej. "Hernán Cortés 3" o "CALLE GRANADA 12"
      nombre → nombre de vía (sin número)
      numero → número de portal
    """
    if state.portales_gdf is None:
        return jsonify({'error': 'Capa de portales no cargada', 'resultados': []}), 503

    q      = request.args.get('q', '').strip()
    nombre = request.args.get('nombre', '').strip()
    numero = request.args.get('numero', '').strip()

    # ── Parsear query libre ─────────────────────────────────────────────────
    if q and not nombre:
        partes = q.rsplit(None, 1)
        if len(partes) == 2 and partes[-1].isdigit():
            nombre, numero = partes[0], partes[-1]
        else:
            nombre = q

    if not nombre:
        return jsonify({'resultados': []})

    nombre_norm = _normalizar_nombre_via(nombre)
    numero_norm = numero.strip() if numero else ''

    log.debug("Búsqueda portal: nombre=%r norm=%r numero=%r", nombre, nombre_norm, numero_norm)

    df = state.portales_gdf.copy()

    # ── Filtro por nombre (contains normalizado) ────────────────────────────
    mask_nombre = df['_nombre_norm'].str.contains(nombre_norm, case=False, na=False, regex=False)
    df = df[mask_nombre]
    log.debug("Tras filtro por nombre: %d coincidencias", len(df))

    # ── Filtro por número si se proporcionó ────────────────────────────────
    if numero_norm:
        mask_numero = df['_numero_str'] == numero_norm
        if not mask_numero.any():
            mask_numero = df['_numero_str'].str.lstrip('0') == numero_norm.lstrip('0')
        if not mask_numero.any():
            try:
                num_int = int(numero_norm)
                mask_numero = df['numero'].fillna('').astype(str).str.strip().astype(int) == num_int
            except Exception:
                mask_numero = pd.Series([False] * len(df), index=df.index)

        df = df[mask_numero]
        log.debug("Tras filtro por número %r: %d coincidencias", numero_norm, len(df))

    if df.empty:
        log.debug("Búsqueda de portal sin resultados")
        return jsonify({'resultados': []})

    # ── Construir resultados ────────────────────────────────────────────────
    resultados = []
    for _, row in df.head(20).iterrows():
        coords = row.geometry
        resultados.append({
            'nombre_via': str(row.get('nombre_via', '')),
            'tipo_vial':  str(row.get('tipo_vial',  '')),
            'numero':     str(row.get('numero',     '')),
            'extension':  str(row.get('extension',  '')),
            'cod_postal': str(row.get('cod_postal', '')),
            'municipio':  str(row.get('municipio',  '')),
            'lat': float(coords.y),
            'lon': float(coords.x),
        })

    log.debug("Búsqueda de portal: %d resultado(s)", len(resultados))
    return jsonify({'resultados': resultados})


@portales_bp.route('/api/buscar-portal-numeros')
def buscar_portal_numeros():
    """Devuelve todos los números de portal disponibles para una calle dada."""
    if state.portales_gdf is None:
        return jsonify({'numeros': []}), 503

    nombre = request.args.get('nombre', '').strip()
    if not nombre:
        return jsonify({'numeros': []})

    nombre_norm = _normalizar_nombre_via(nombre)

    mask = state.portales_gdf['_nombre_norm'].str.contains(nombre_norm, case=False, na=False, regex=False)
    df = state.portales_gdf[mask]

    if df.empty:
        return jsonify({'numeros': []})

    numeros = df['numero'].dropna().astype(str).str.strip().unique()
    try:
        numeros_int = [int(n) if n.isdigit() else n for n in numeros]
        numeros_int.sort(key=lambda x: (isinstance(x, str), x))
        numeros = [str(n) for n in numeros_int]
    except Exception:
        numeros = sorted(numeros)

    return jsonify({'numeros': numeros.tolist() if hasattr(numeros, 'tolist') else list(numeros)})


@portales_bp.route('/api/portal-por-coordenadas')
def portal_por_coordenadas():
    """
    Devuelve el portal más cercano a unas coordenadas dadas.
    Query params: lat, lon, radio (metros, defecto 100).
    """
    if state.portales_gdf is None:
        return jsonify({'error': 'Capa de portales no cargada'}), 503

    try:
        lat   = float(request.args.get('lat'))
        lon   = float(request.args.get('lon'))
        radio = float(request.args.get('radio', 100))
    except (TypeError, ValueError):
        return jsonify({'error': 'Parámetros inválidos'}), 400

    dists = state.portales_gdf.geometry.apply(
        lambda g: distanciaLatLon((lat, lon), (g.y, g.x))
    )
    idx_min  = dists.idxmin()
    dist_min = dists[idx_min]

    if dist_min > radio:
        return jsonify({'resultado': None, 'distancia': dist_min})

    row = state.portales_gdf.loc[idx_min]
    return jsonify({
        'resultado': {
            'nombre_via': row.get('nombre_via', ''),
            'tipo_vial':  row.get('tipo_vial',  ''),
            'numero':     row.get('numero',     ''),
            'cod_postal': row.get('cod_postal', ''),
            'municipio':  row.get('municipio',  ''),
            'provincia':  row.get('provincia',  ''),
            'lat': row.geometry.y,
            'lon': row.geometry.x,
        },
        'distancia': round(dist_min, 1)
    })


@portales_bp.route('/api/portales/estado')
def portales_estado():
    """Devuelve si la capa de portales está cargada y cuántos registros tiene."""
    if state.portales_gdf is None:
        return jsonify({'cargado': False, 'total': 0, 'columnas': []})

    muestra = []
    for _, row in state.portales_gdf.head(3).iterrows():
        muestra.append({
            'nombre_via': str(row.get('nombre_via', '?')),
            'numero':     str(row.get('numero', '?')),
            'tipo_vial':  str(row.get('tipo_vial', '?')),
            'lat': row.geometry.y,
            'lon': row.geometry.x,
        })

    return jsonify({
        'cargado': True,
        'total': len(state.portales_gdf),
        'columnas': list(state.portales_gdf.columns),
        'muestra': muestra
    })