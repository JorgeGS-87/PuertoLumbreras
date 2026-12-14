"""
procesos_capas.py
Geoprocesos de /tabla (fase 6b, solo admin). Cada uno crea una capa nueva en
DB/capas (la ven todos en solo lectura; si sale de una capa solo para
registrados, solo la ven los registrados).

  buffer        zona a una distancia (m) de cada objeto, o una sola zona (disolver)
  recortar      parte de los objetos que cae dentro de una capa de polígonos
  interseccion  trozos comunes con una capa de polígonos (atributos de las dos)
  diferencia    lo que queda fuera de una capa de polígonos
  disolver      une los objetos (todos o por los valores de un campo)
  combinar      junta varias capas del mismo tipo de geometría en una
  nueva         capa vacía con los campos que se indiquen
  reproyectar   la misma capa guardada en otro SRC (GPKG y Shapefile se exportan en él)

Las medidas se hacen en EPSG:25830. Un proceso a la vez (_en_marcha) y con
límites de entrada, de salida y de distancia.
"""
import threading

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

import almacen_capas
import importar_capas
from edicion_capas import TIPOS, ErrorEdicion, validar_nombre_campo

SRC = 'EPSG:4258'
SRC_METRICO = 'EPSG:25830'
MAX_ENTRADA = 50000
MAX_RESULTADO = 100000
MAX_DISTANCIA_M = 5000
MAX_COMBINAR = 10
PROCESOS = {
    'buffer': 'Buffer', 'recortar': 'Recortar', 'interseccion': 'Intersección', 'diferencia': 'Diferencia',
    'disolver': 'Disolver', 'combinar': 'Combinar capas', 'nueva': 'Nueva capa vacía', 'reproyectar': 'Reproyectar',
}
_en_marcha = threading.Lock()
_actual = {'proceso': None, 'usuario': None}


class ErrorProceso(ValueError):
    def __init__(self, mensaje, estado=400):
        super().__init__(mensaje)
        self.estado = estado


def en_marcha():
    return dict(_actual) if _actual['proceso'] else None


def _numero(v, nombre):
    if isinstance(v, bool):
        raise ErrorProceso(f'{nombre}: se esperaba un número')
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ErrorProceso(f'{nombre}: se esperaba un número')
    if not np.isfinite(x):
        raise ErrorProceso(f'{nombre}: se esperaba un número')
    return x


def _tipos_de(gdf, base=None):
    tipos = dict(base or {})
    calculados = almacen_capas.tipos_de(gdf)
    return {c: tipos.get(c, calculados[c]) for c in calculados}


def _con_fid(gdf, tipos):
    gdf = gdf.reset_index(drop=True)
    gdf = gdf[[c for c in gdf.columns if c not in ('fid', 'geometry')] + ['geometry']]
    gdf.insert(0, 'fid', np.arange(1, len(gdf) + 1, dtype='int64'))
    if len(gdf) > MAX_RESULTADO:
        raise ErrorProceso(f'El resultado tiene demasiados objetos ({len(gdf)}; como máximo {MAX_RESULTADO})')
    gdf.attrs['tipos'] = {c: tipos[c] for c in gdf.columns if c in tipos}
    return gdf


def _solo_familia(gdf, familia):
    geoms = gdf.geometry.map(lambda g: importar_capas._partes_de_familia(g, familia))
    gdf = gdf.set_geometry(geoms)
    return gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty]


class Entrada:
    """Una capa de entrada: GeoDataFrame en 4258 (ya filtrado por la selección),
    su información (nombre, geom) y si es solo para registrados."""
    def __init__(self, capa_id, gdf, info, fids=None):
        if fids:
            gdf = gdf[gdf['fid'].isin(fids)]
        if len(gdf) > MAX_ENTRADA:
            raise ErrorProceso(f'«{info["nombre"]}» tiene demasiados objetos para procesarla ({len(gdf)}; como máximo {MAX_ENTRADA})')
        self.id, self.gdf, self.info = capa_id, gdf, info
        self.tipos = dict(gdf.attrs.get('tipos') or {})
        self.nombre = info['nombre'] + (' (selección)' if fids else '')
        self.solo_registrados = 'invitado' not in info['roles']


def _union_poligonos(entrada):
    if entrada.info['geom'] != 'poligono':
        raise ErrorProceso(f'«{entrada.info["nombre"]}» debe ser una capa de polígonos')
    if entrada.gdf.empty:
        raise ErrorProceso(f'«{entrada.nombre}» no tiene objetos')
    return shapely.union_all(entrada.gdf.to_crs(SRC_METRICO).geometry.to_numpy())


def buffer(e, distancia, disolver=False):
    d = _numero(distancia, 'Distancia')
    if not 0 < d <= MAX_DISTANCIA_M:
        raise ErrorProceso(f'La distancia debe estar entre 0 y {MAX_DISTANCIA_M} m')
    if e.gdf.empty:
        raise ErrorProceso(f'«{e.nombre}» no tiene objetos')
    m = e.gdf.to_crs(SRC_METRICO)
    zonas = m.geometry.buffer(d, resolution=8)
    if disolver:
        g = gpd.GeoDataFrame({'n_objetos': [len(m)], 'distancia_m': [d]},
                             geometry=[shapely.union_all(zonas.to_numpy())], crs=SRC_METRICO)
        tipos = {'n_objetos': 'entero', 'distancia_m': 'decimal'}
    else:
        g = m.drop(columns=['fid']).set_geometry(zonas)
        g.insert(0, 'fid_origen', m['fid'].values)
        tipos = dict(e.tipos, fid_origen='entero')
    nombre = f'Buffer {d:g} m · {e.nombre}'
    detalle = f'Zona a {d:g} m de «{e.nombre}»' + (' (disuelta en una sola)' if disolver else '') + '.'
    return g.to_crs(SRC), 'poligono', tipos, nombre, detalle


def recortar(e, recorte):
    u = _union_poligonos(recorte)
    m = e.gdf.to_crs(SRC_METRICO)
    m = m.set_geometry(m.geometry.intersection(u))
    m = _solo_familia(m, e.info['geom'])
    return (m.to_crs(SRC), e.info['geom'], e.tipos, f'{e.nombre} recortada por {recorte.nombre}',
            f'Parte de «{e.nombre}» dentro de «{recorte.nombre}».')


def diferencia(e, otra):
    u = _union_poligonos(otra)
    m = e.gdf.to_crs(SRC_METRICO)
    m = m.set_geometry(m.geometry.difference(u))
    m = _solo_familia(m, e.info['geom'])
    return (m.to_crs(SRC), e.info['geom'], e.tipos, f'{e.nombre} menos {otra.nombre}',
            f'Parte de «{e.nombre}» fuera de «{otra.nombre}».')


def interseccion(e, otra):
    _union_poligonos(otra)                      # comprueba que es de polígonos y no está vacía
    a = e.gdf.to_crs(SRC_METRICO)
    b = otra.gdf.to_crs(SRC_METRICO)
    pares = gpd.sjoin(a[['fid', 'geometry']], b[['geometry']], how='inner', predicate='intersects')
    if pares.empty:
        raise ErrorProceso('Las capas no se cruzan: el resultado estaría vacío')
    ga = a.geometry.loc[pares.index].to_numpy()
    gb = b.geometry.loc[pares['index_right']].to_numpy()
    trozos = shapely.intersection(ga, gb)
    datos_a = a.drop(columns=['geometry']).loc[pares.index].reset_index(drop=True).rename(columns={'fid': 'fid_a'})
    datos_b = b.drop(columns=['geometry']).loc[pares['index_right']].reset_index(drop=True).rename(columns={'fid': 'fid_b'})
    renombre_b = {c: (c + '_2' if c in datos_a.columns else c) for c in datos_b.columns}
    datos_b = datos_b.rename(columns=renombre_b)
    g = gpd.GeoDataFrame(pd.concat([datos_a, datos_b], axis=1), geometry=trozos, crs=SRC_METRICO)
    g = _solo_familia(g, e.info['geom'])
    tipos = dict(e.tipos, fid_a='entero', fid_b='entero')
    tipos.update({renombre_b[c]: t for c, t in otra.tipos.items() if c in renombre_b})
    return (g.to_crs(SRC), e.info['geom'], tipos, f'Intersección de {e.nombre} y {otra.nombre}',
            f'Trozos de «{e.nombre}» dentro de «{otra.nombre}», con los atributos de las dos.')


def disolver(e, campo=None):
    if e.gdf.empty:
        raise ErrorProceso(f'«{e.nombre}» no tiene objetos')
    if campo:
        if campo not in e.gdf.columns or campo in ('fid', 'geometry'):
            raise ErrorProceso(f'La capa no tiene el campo «{campo}»')
        grupos = {}                              # valor (None = NULL) → posiciones
        for i, v in enumerate(e.gdf[campo]):
            grupos.setdefault(almacen_capas.valor_limpio(v), []).append(i)
        geoms = e.gdf.geometry.to_numpy()
        filas = [{campo: valor, 'n_objetos': len(pos), 'geometry': shapely.union_all(geoms[pos])}
                 for valor, pos in grupos.items()]
        g = gpd.GeoDataFrame(filas, geometry='geometry', crs=SRC)
        tipos = {campo: e.tipos.get(campo, 'texto'), 'n_objetos': 'entero'}
        nombre, detalle = f'{e.nombre} disuelta por {campo}', f'«{e.nombre}» unida por los valores de «{campo}».'
    else:
        g = gpd.GeoDataFrame({'n_objetos': [len(e.gdf)]}, geometry=[shapely.union_all(e.gdf.geometry.to_numpy())], crs=SRC)
        tipos = {'n_objetos': 'entero'}
        nombre, detalle = f'{e.nombre} disuelta', f'Todos los objetos de «{e.nombre}» unidos en uno.'
    return g, e.info['geom'], tipos, nombre, detalle


def combinar(entradas):
    if not 2 <= len(entradas) <= MAX_COMBINAR:
        raise ErrorProceso(f'Elige entre 2 y {MAX_COMBINAR} capas')
    familias = {e.info['geom'] for e in entradas}
    if len(familias) > 1:
        raise ErrorProceso('Solo se pueden combinar capas del mismo tipo de geometría')
    tipos = {}
    for e in entradas:
        for c, t in e.tipos.items():
            if c in tipos and tipos[c] != t:
                tipos[c] = 'decimal' if {tipos[c], t} == {'entero', 'decimal'} else 'texto'
            else:
                tipos.setdefault(c, t)
    partes = []
    for e in entradas:
        g = e.gdf.rename(columns={'fid': 'fid_origen'}).copy()
        for c in g.columns:
            if c != 'geometry':
                g[c] = g[c].astype(object)
        g['capa_origen'] = e.nombre
        partes.append(g)
    g = gpd.GeoDataFrame(pd.concat(partes, ignore_index=True), geometry='geometry', crs=SRC)
    for c, t in tipos.items():
        if t == 'texto':
            g[c] = g[c].map(lambda v: None if almacen_capas.valor_limpio(v) is None else str(almacen_capas.valor_limpio(v)))
    tipos.update({'fid_origen': 'entero', 'capa_origen': 'texto'})
    nombres = ', '.join(e.nombre for e in entradas)
    return g, familias.pop(), tipos, f'Combinación de {nombres}'[:80], f'Objetos de {nombres} en una sola capa.'


def nueva(nombre, geom, campos):
    if geom not in ('punto', 'linea', 'poligono'):
        raise ErrorProceso('Elige el tipo de geometría')
    if not isinstance(campos, list) or len(campos) > 50:
        raise ErrorProceso('Lista de campos no válida (como máximo 50)')
    tipos = {}
    for c in campos:
        if not isinstance(c, dict) or c.get('tipo') not in TIPOS:
            raise ErrorProceso('Cada campo necesita nombre y tipo (entero, decimal o texto)')
        try:
            tipos[validar_nombre_campo(c.get('nombre'), list(tipos))] = c['tipo']
        except ErrorEdicion as err:
            raise ErrorProceso(str(err))
    g = gpd.GeoDataFrame({c: pd.Series(dtype=object) for c in tipos}, geometry=gpd.GeoSeries([], crs=SRC), crs=SRC)
    return g, geom, tipos, nombre, 'Capa creada vacía en /tabla.'


def reproyectar(e, src):
    if src not in importar_capas.SRC_PERMITIDOS:
        raise ErrorProceso('Sistema de referencia no admitido')
    return (e.gdf, e.info['geom'], e.tipos, f'{e.nombre} ({src})',
            f'«{e.nombre}» guardada en {src} ({importar_capas.SRC_PERMITIDOS[src]}).')


def ejecutar(proceso, p, abrir, usuario):
    """Ejecuta un proceso y guarda el resultado como capa nueva.
    p: parámetros del cliente. abrir(capa_id, fids) → Entrada (comprueba permisos).
    Devuelve (capa_id, nombre, n_objetos)."""
    if proceso not in PROCESOS:
        raise ErrorProceso('Proceso desconocido')
    if not _en_marcha.acquire(blocking=False):
        raise ErrorProceso('Ya hay un proceso en marcha: espera a que termine', 409)
    _actual.update(proceso=proceso, usuario=usuario)
    try:
        src_destino = SRC
        entradas = []
        if proceso == 'nueva':
            res = nueva(str(p.get('nombre') or '').strip() or 'Capa nueva', p.get('geom'), p.get('campos') or [])
        elif proceso == 'combinar':
            ids = p.get('capas')
            if not isinstance(ids, list) or len(set(ids)) != len(ids):
                raise ErrorProceso('Elige las capas que quieres combinar (sin repetir)')
            entradas = [abrir(c, None) for c in ids]
            res = combinar(entradas)
        else:
            e = abrir(p.get('capa'), p.get('fids'))
            entradas = [e]
            if proceso == 'buffer':
                res = buffer(e, p.get('distancia'), bool(p.get('disolver')))
            elif proceso == 'disolver':
                res = disolver(e, p.get('campo') or None)
            elif proceso == 'reproyectar':
                res = reproyectar(e, p.get('src'))
                src_destino = p.get('src')
            else:
                otra = abrir(p.get('capa2'), p.get('fids2'))
                entradas.append(otra)
                res = {'recortar': recortar, 'interseccion': interseccion, 'diferencia': diferencia}[proceso](e, otra)
        g, geom, tipos, nombre, detalle = res
        if proceso != 'nueva' and g.empty:
            raise ErrorProceso('El resultado no tiene ningún objeto: no se ha creado la capa')
        nombre_pedido = str(p.get('nombre_resultado') or '').strip()
        nombre = (nombre_pedido or nombre)[:80]
        g = _con_fid(g, _tipos_de(g, tipos))
        tipos_finales = g.attrs['tipos']
        if src_destino != SRC:
            g = g.to_crs(src_destino)
            g.attrs['tipos'] = tipos_finales
        capa_id = almacen_capas.crear_capa_usuario(
            g, nombre=nombre, geom=geom, src=src_destino, origen='nueva' if proceso == 'nueva' else 'proceso',
            detalle=detalle, autor=usuario, solo_registrados=any(e.solo_registrados for e in entradas),
            tipos=tipos_finales)
        return capa_id, nombre, len(g)
    finally:
        _actual.update(proceso=None, usuario=None)
        _en_marcha.release()
