"""
tabla_admin_bp.py
API de /tabla solo para el administrador (fase 6b): edición, importar y procesos.

  POST   /api/tabla/capas/<id>/editar      cambios de la tabla y el mapa (ver edicion_capas.py)
  POST   /api/tabla/capas/<id>/calcular    calculadora de campos (expresión → campo)
  POST   /api/tabla/capas/<id>/deshacer    vuelve a la copia anterior (hasta 20)
  POST   /api/tabla/capas/<id>/original    vías y POIs: los zip de static/data; las demás: como se crearon
  PATCH  /api/tabla/capas/<id>             renombrar una capa de usuario
  DELETE /api/tabla/capas/<id>             eliminar una capa de usuario (su archivo queda en backups/)
  DELETE /api/tabla/capas/<id>/estilo      quitar el estilo QML importado
  POST   /api/tabla/importar/analizar      qué trae un archivo (capas, geometrías, SRC, columnas)
  POST   /api/tabla/importar               importar (capa nueva) o aplicar un QML a una capa
  POST   /api/tabla/procesos               ejecutar un geoproceso (uno a la vez)

Las capas editables son vías, puntos de interés y las capas de usuario (las de
obstáculos y eventos se gestionan en /v3). Cada cambio guarda antes una copia en
backups/capas/, sube la versión de la capa (si el cliente trae una versión vieja:
409) y se avisa por socket a todos. Si cambian las vías se reconstruye el grafo
de rutas; si cambian los POIs, los del mapa.
"""
import os
import shutil
import tempfile

from flask import Blueprint, jsonify, request, session

import almacen_capas
import capas_tabla
import edicion_capas
import importar_capas
import procesos_capas
import state
from auth_utils import _requiere_rol
from expresiones import ErrorExpresion, calcular
from extensions import socketio

import logging
log = logging.getLogger(__name__)

tabla_admin_bp = Blueprint('tabla_admin_bp', __name__)

ACCIONES = {'edicion': 'editó', 'calculo': 'calculó un campo en', 'deshacer': 'deshizo un cambio en',
            'original': 'devolvió al original', 'renombrar': 'renombró', 'estilo': 'cambió el estilo de',
            'importada': 'importó', 'proceso': 'creó', 'nueva': 'creó', 'eliminada': 'eliminó'}


def _usuario():
    return session.get('usuario') or 'admin'


def _error(mensaje, estado=400, **extra):
    return jsonify(dict(extra, error=mensaje)), estado


def _capa_editable(capa_id):
    if not isinstance(capa_id, str) or not capas_tabla.info(capa_id):
        raise almacen_capas.ErrorAlmacen('La capa no existe', 404)
    if not capas_tabla.puede_editar(capa_id, 'admin'):
        raise almacen_capas.ErrorAlmacen('Esta capa no se edita en la tabla (obstáculos y eventos se gestionan en el mapa)', 400)


def _comprobar_version(capa_id, data):
    v = data.get('version') if isinstance(data, dict) else None
    if not isinstance(v, int) or isinstance(v, bool):
        raise almacen_capas.ErrorAlmacen('Falta la versión de la capa', 400)
    actual = almacen_capas.version(capa_id)
    if v != actual:
        m = almacen_capas.meta(capa_id)
        quien = f' ({m.get("modificado_por")}, {str(m.get("modificado_en") or "")[:16].replace("T", " ")})' if m.get('modificado_por') else ''
        raise almacen_capas.ErrorAlmacen(
            f'La capa ha cambiado desde que la abriste{quien}. Recárgala y vuelve a hacer el cambio.', 409)


def aplicar_en_servidor(capa_id):
    """Las vías y los POIs editados pasan a usarse en el servidor (rutas y mapa)."""
    avisos = []
    if capa_id == 'vias':
        if state.vias_es_personalizada:
            return ['Las rutas usan ahora unas vías cargadas con «Cargar vías»: los cambios contarán '
                    'cuando se vuelva a la red por defecto']
        from vias_bp import _cargar_vias_defecto
        gdf, grafo = _cargar_vias_defecto()
        with state._vias_lock:
            state.vias_gdf, state.grafo_vias = gdf, grafo
        avisos.append(f'Grafo de rutas reconstruido ({grafo.number_of_nodes()} nodos)')
    elif capa_id == 'pois':
        dic = almacen_capas.pois_por_tipo() or {}
        with state._puntos_lock:
            manual = state.PuntosDinteres_dic.get('_manual')
            state.PuntosDinteres_dic.clear()
            state.PuntosDinteres_dic.update(dic)
            if manual is not None:
                state.PuntosDinteres_dic['_manual'] = manual
        avisos.append('Puntos de interés del mapa actualizados')
    return avisos


def _avisar(capa_id, accion, nombre=None, **extra):
    """Socket a todos: /tabla recarga la capa; /v3 las vías o los POIs."""
    datos = {'capa': capa_id, 'accion': accion, 'texto': ACCIONES.get(accion, accion), 'autor': _usuario(),
             'nombre': nombre or (capas_tabla.info(capa_id) or {}).get('nombre', capa_id)}
    if accion != 'eliminada' and (capa_id in capas_tabla.EDITABLES_BASE or almacen_capas.es_usuario(capa_id)):
        datos['version'] = almacen_capas.version(capa_id)
    datos.update(extra)
    socketio.emit('tabla_capa_actualizada', datos)


def _respuesta_cambio(capa_id, accion, **extra):
    avisos = aplicar_en_servidor(capa_id)
    _avisar(capa_id, accion)
    log.info('Tabla: %s %s %s', _usuario(), accion, capa_id)
    return jsonify(dict(extra, ok=True, capa=capa_id, version=almacen_capas.version(capa_id),
                        deshacer=almacen_capas.n_deshacer(capa_id), avisos=avisos))


def _gdf_y_tipos(capa_id):
    gdf = capas_tabla.cargar(capa_id, 'admin', _usuario())
    return gdf, dict(gdf.attrs.get('tipos') or almacen_capas.tipos_de(gdf))


def _guardar_editado(capa_id, gdf, tipos):
    """gdf en 4258 → SRC de la capa → archivo (con copia previa)."""
    src = almacen_capas.src_de(capa_id)
    if gdf.crs is not None and gdf.crs.to_string() != src:
        gdf = gdf.to_crs(src)
    almacen_capas.guardar(capa_id, gdf, _usuario(), tipos)


def _manejar(funcion):
    try:
        return funcion()
    except (almacen_capas.ErrorAlmacen,) as e:
        return _error(str(e), e.estado)
    except capas_tabla.CapaNoDisponible as e:
        return _error(str(e), e.estado)
    except ErrorExpresion as e:
        return jsonify(e.como_dict()), 400
    except procesos_capas.ErrorProceso as e:
        return _error(str(e), e.estado)
    except (edicion_capas.ErrorEdicion, importar_capas.ErrorImportar) as e:
        return _error(str(e), 400)


# ── Edición ──────────────────────────────────────────────────────────────────

@tabla_admin_bp.route('/api/tabla/capas/<capa_id>/editar', methods=['POST'])
@_requiere_rol('admin')
def editar(capa_id):
    def hacer():
        _capa_editable(capa_id)
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return _error('Datos no válidos')
        with almacen_capas._lock:
            _comprobar_version(capa_id, data)
            gdf, tipos = _gdf_y_tipos(capa_id)
            info = capas_tabla.info(capa_id)
            nuevo, tipos, resumen = edicion_capas.aplicar(gdf, tipos, data.get('cambios'), info['geom'],
                                                          capas_tabla.PROTEGIDOS.get(capa_id, ()))
            _guardar_editado(capa_id, nuevo, tipos)
        return _respuesta_cambio(capa_id, 'edicion', resumen=resumen)
    return _manejar(hacer)


@tabla_admin_bp.route('/api/tabla/capas/<capa_id>/calcular', methods=['POST'])
@_requiere_rol('admin')
def calcular_campo(capa_id):
    """{version, campo, tipo (solo si el campo es nuevo), expresion, fids (opcional)}"""
    def hacer():
        _capa_editable(capa_id)
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return _error('Datos no válidos')
        with almacen_capas._lock:
            _comprobar_version(capa_id, data)
            gdf, tipos = _gdf_y_tipos(capa_id)
            campo = data.get('campo')
            cambios = {'modificados': []}
            if campo not in tipos:
                if data.get('tipo') not in edicion_capas.TIPOS:
                    return _error('Elige el tipo del campo nuevo')
                campo = edicion_capas.validar_nombre_campo(campo, list(tipos))
                cambios['campos_nuevos'] = [{'nombre': campo, 'tipo': data['tipo']}]
                tipo = data['tipo']
            else:
                tipo = tipos[campo]
            valores = calcular(data.get('expresion'), gdf).set_axis(gdf['fid'].astype(int).tolist())
            fids = data.get('fids')
            if fids is not None:
                if not isinstance(fids, list) or not all(isinstance(f, int) and not isinstance(f, bool) for f in fids):
                    return _error('fids debe ser una lista de enteros')
                valores = valores[valores.index.isin(fids)]
            if valores.empty:
                return _error('No hay objetos a los que aplicar el cálculo')
            convertidos = edicion_capas.valores_calculados(valores, tipo, campo)
            cambios['modificados'] = [{'fid': int(f), 'props': {campo: v}} for f, v in zip(valores.index, convertidos)]
            nuevo, tipos, _ = edicion_capas.aplicar(gdf, tipos, cambios, capas_tabla.info(capa_id)['geom'],
                                                    capas_tabla.PROTEGIDOS.get(capa_id, ()), limite=None)
            _guardar_editado(capa_id, nuevo, tipos)
        return _respuesta_cambio(capa_id, 'calculo', campo=campo, n=len(convertidos))
    return _manejar(hacer)


@tabla_admin_bp.route('/api/tabla/capas/<capa_id>/deshacer', methods=['POST'])
@_requiere_rol('admin')
def deshacer(capa_id):
    def hacer():
        _capa_editable(capa_id)
        with almacen_capas._lock:
            _comprobar_version(capa_id, request.get_json(silent=True))
            almacen_capas.deshacer(capa_id, _usuario())
        return _respuesta_cambio(capa_id, 'deshacer')
    return _manejar(hacer)


@tabla_admin_bp.route('/api/tabla/capas/<capa_id>/original', methods=['POST'])
@_requiere_rol('admin')
def volver_al_original(capa_id):
    def hacer():
        _capa_editable(capa_id)
        with almacen_capas._lock:
            _comprobar_version(capa_id, request.get_json(silent=True))
            almacen_capas.volver_al_original(capa_id, _usuario())
        return _respuesta_cambio(capa_id, 'original')
    return _manejar(hacer)


@tabla_admin_bp.route('/api/tabla/capas/<capa_id>', methods=['PATCH'])
@_requiere_rol('admin')
def renombrar(capa_id):
    def hacer():
        _capa_editable(capa_id)
        data = request.get_json(silent=True) or {}
        nombre = data.get('nombre')
        if not isinstance(nombre, str) or not nombre.strip() or len(nombre.strip()) > 80:
            return _error('Escribe un nombre (hasta 80 caracteres)')
        almacen_capas.renombrar(capa_id, nombre.strip(), _usuario())
        _avisar(capa_id, 'renombrar')
        return jsonify({'ok': True, 'capa': capa_id, 'nombre': nombre.strip(), 'version': almacen_capas.version(capa_id)})
    return _manejar(hacer)


@tabla_admin_bp.route('/api/tabla/capas/<capa_id>', methods=['DELETE'])
@_requiere_rol('admin')
def eliminar(capa_id):
    def hacer():
        _capa_editable(capa_id)
        nombre = capas_tabla.info(capa_id)['nombre']
        almacen_capas.eliminar_capa_usuario(capa_id)
        _avisar(capa_id, 'eliminada', nombre=nombre)
        log.info('Tabla: %s eliminó la capa %s (%s)', _usuario(), capa_id, nombre)
        return jsonify({'ok': True, 'capa': capa_id})
    return _manejar(hacer)


@tabla_admin_bp.route('/api/tabla/capas/<capa_id>/estilo', methods=['DELETE'])
@_requiere_rol('admin')
def quitar_estilo(capa_id):
    def hacer():
        _capa_editable(capa_id)
        almacen_capas.actualizar_meta(capa_id, qml=None, estilo_web=None)
        almacen_capas.marcar_cambio(capa_id, _usuario())
        _avisar(capa_id, 'estilo')
        return jsonify({'ok': True, 'capa': capa_id, 'version': almacen_capas.version(capa_id)})
    return _manejar(hacer)


# ── Importar ─────────────────────────────────────────────────────────────────

def _con_archivo(trabajo):
    """Guarda el archivo subido en una carpeta temporal y llama a trabajo(prep, nombre)."""
    archivo = request.files.get('archivo')
    if not archivo or not archivo.filename:
        raise importar_capas.ErrorImportar('Elige un archivo')
    if request.content_length and request.content_length > importar_capas.MAX_BYTES + 1024 * 1024:
        raise importar_capas.ErrorImportar(f'El archivo pasa de {importar_capas.MAX_BYTES // (1024 * 1024)} MB')
    ext = importar_capas.extension(archivo.filename)
    carpeta = tempfile.mkdtemp(prefix='tabla_imp_')
    try:
        ruta = os.path.join(carpeta, 'entrada' + ext)
        archivo.save(ruta)
        prep = importar_capas.preparar(ruta, ext, carpeta)
        return trabajo(prep, archivo.filename)
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)


@tabla_admin_bp.route('/api/tabla/importar/analizar', methods=['POST'])
@_requiere_rol('admin')
def importar_analizar():
    def hacer():
        def trabajo(prep, nombre):
            d = importar_capas.analizar(prep)
            d['nombre'] = importar_capas.nombre_base(nombre)
            d['src_permitidos'] = importar_capas.SRC_PERMITIDOS
            return jsonify(d)
        return _con_archivo(trabajo)
    return _manejar(hacer)


@tabla_admin_bp.route('/api/tabla/importar', methods=['POST'])
@_requiere_rol('admin')
def importar():
    """multipart: archivo + capa, familia, src, x, y (CSV), nombre, solo_registrados;
    para un .qml: destino (la capa a la que se aplica)."""
    f = request.form

    def hacer():
        def trabajo(prep, nombre_archivo):
            if prep['tipo'] == 'qml':
                destino = f.get('destino')
                _capa_editable(destino)
                gdf = capas_tabla.cargar(destino, 'admin', _usuario())
                texto, estilo, avisos = importar_capas.leer_qml(prep['ruta'], [c for c in gdf.columns if c != 'geometry'])
                almacen_capas.actualizar_meta(destino, qml=texto, estilo_web=estilo)
                almacen_capas.marcar_cambio(destino, _usuario())
                _avisar(destino, 'estilo')
                return jsonify({'ok': True, 'capa': destino, 'estilo': estilo, 'avisos': avisos})
            gdf, familia, avisos = importar_capas.leer(
                prep, capa=f.get('capa') or None, familia=f.get('familia') or None, src=f.get('src') or None,
                x=f.get('x') or None, y=f.get('y') or None)
            nombre = (f.get('nombre') or '').strip()[:80] or importar_capas.nombre_base(nombre_archivo)
            capa_id = almacen_capas.crear_capa_usuario(
                gdf, nombre=nombre, geom=familia, src=importar_capas.SRC, origen='importada',
                detalle=f'Importada de «{os.path.basename(nombre_archivo)[:120]}».', autor=_usuario(),
                solo_registrados=f.get('solo_registrados') in ('1', 'true', 'on'))
            _avisar(capa_id, 'importada')
            log.info('Tabla: %s importó %s (%d objetos) como %s', _usuario(), nombre_archivo, len(gdf), capa_id)
            return jsonify({'ok': True, 'capa': capa_id, 'nombre': nombre, 'n': len(gdf), 'avisos': avisos}), 201
        return _con_archivo(trabajo)
    return _manejar(hacer)


# ── Procesos ─────────────────────────────────────────────────────────────────

def _abrir_entrada(capa_id, fids):
    if not isinstance(capa_id, str) or not capas_tabla.info(capa_id):
        raise procesos_capas.ErrorProceso('Elige una capa de entrada')
    if fids is not None and (not isinstance(fids, list) or not all(isinstance(x, int) and not isinstance(x, bool) for x in fids)):
        raise procesos_capas.ErrorProceso('Selección no válida')
    gdf = capas_tabla.cargar(capa_id, 'admin', _usuario())
    return procesos_capas.Entrada(capa_id, gdf, capas_tabla.info(capa_id), fids or None)


@tabla_admin_bp.route('/api/tabla/procesos', methods=['POST'])
@_requiere_rol('admin')
def procesos():
    def hacer():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return _error('Datos no válidos')
        if procesos_capas.en_marcha():
            return _error('Ya hay un proceso en marcha: espera a que termine', 409)
        capa_id, nombre, n = procesos_capas.ejecutar(data.get('proceso'), data, _abrir_entrada, _usuario())
        _avisar(capa_id, 'nueva' if data.get('proceso') == 'nueva' else 'proceso', nombre=nombre)
        log.info('Tabla: %s ejecutó %s → %s (%d objetos)', _usuario(), data.get('proceso'), capa_id, n)
        return jsonify({'ok': True, 'capa': capa_id, 'nombre': nombre, 'n': n}), 201
    return _manejar(hacer)
