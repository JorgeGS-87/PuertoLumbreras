"""
paginas_bp.py
Blueprint de páginas HTML principales (escritorio y móvil) y service worker.
Extraído de app.py como parte de la reorganización en blueprints (paso 9/9).
"""
import os
import re
from datetime import datetime
from functools import wraps

from flask import (Blueprint, current_app, redirect, render_template, request,
                   session, url_for)

paginas_bp = Blueprint('paginas_bp', __name__)


@paginas_bp.route('/')
def index():
    ua = request.headers.get('User-Agent', '')
    es_movil = any(x in ua for x in ['Mobile', 'Android', 'iPhone', 'iPad'])
    if es_movil:
        # En móvil, si no hay sesión activa, se crea una de invitado
        # automáticamente para que el JS no muestre el modal de registro.
        if not session.get('autenticado'):
            session['autenticado'] = True
            session['usuario']     = 'Invitado'
            session['invitado']    = True
            session['rol']         = 'invitado'
        return render_template('mobile.html')

    # Escritorio: exige sesión (aunque sea de invitado)
    if not session.get('autenticado'):
        return redirect(url_for('auth_bp.login_page'))
    return render_template('index.html')


# ── Interfaz v2: una URL por versión, todas con la misma plantilla ────────────
# index_v2.html condiciona con ui_minor lo que añade cada versión menor.
# Una versión nueva (v2.2...) añade aquí su ruta explícita.

def _render_v2(ui_version, ui_minor):
    if not session.get('autenticado'):
        return redirect(url_for('auth_bp.login_page'))
    return render_template('index_v2.html', ui_version=ui_version, ui_minor=ui_minor)


@paginas_bp.route('/v2')
def index_v2():
    """/v2 sin versión menor: redirige a la v2.0. La v1 sigue en /."""
    return redirect(url_for('paginas_bp.index_v2_0'))


@paginas_bp.route('/v2.0')
def index_v2_0():
    """v2.0: tema modernizado, campos escribibles y nombres de calle."""
    return _render_v2('2.0', 0)


@paginas_bp.route('/v2.1')
def index_v2_1():
    """v2.1: v2.0 + clics en el mapa al estilo Google Maps."""
    return _render_v2('2.1', 1)


# ── Interfaz v3 ────────────────────────────────────────────────────────────────
# Plantillas en templates/v3/ y estáticos en static/v3/. El control de rol se hace
# aquí, en el servidor: ocultar algo en el cliente no basta.

_ROLES = ('invitado', 'registrado', 'admin')


def _sesion_invitado_si_falta():
    """Crea una sesión de invitado si no hay ninguna (como hace / en móvil)."""
    if not session.get('autenticado'):
        session['autenticado'] = True
        session['usuario']     = 'Invitado'
        session['invitado']    = True
        session['rol']         = 'invitado'


def _destino_seguro(valor, defecto='/v3'):
    """Solo rutas internas (evita redirecciones abiertas con ?next=). Se rechazan
    también espacios y caracteres de control: el navegador quita \\t y \\n de la URL
    y "/\\t/evil.example" acabaría siendo "//evil.example"."""
    if (valor and len(valor) <= 500 and valor.startswith('/') and not valor.startswith('//')
            and '\\' not in valor and not any(ord(c) <= 0x20 or ord(c) == 0x7f for c in valor)
            and not valor.startswith('/acceso')):
        return valor
    return defecto


def pagina_v3_con_invitado(f):
    """Página v3 abierta a todos: sin sesión, se entra como invitado."""
    @wraps(f)
    def envoltura(*args, **kwargs):
        _sesion_invitado_si_falta()
        return f(*args, **kwargs)
    return envoltura


def pagina_v3_requiere_rol(*roles):
    """Página v3 restringida: sin sesión → /acceso?next=…; con otro rol → 403."""
    def decorador(f):
        @wraps(f)
        def envoltura(*args, **kwargs):
            if not session.get('autenticado'):
                return redirect(url_for('paginas_bp.acceso_v3', next=request.full_path.rstrip('?')))
            if session.get('rol') not in roles:
                return render_template('v3/403.html', **_contexto_v3()), 403
            return f(*args, **kwargs)
        return envoltura
    return decorador


def _contexto_v3():
    """Datos de sesión que necesitan las plantillas v3 (nunca la contraseña ni el id)."""
    rol = session.get('rol') if session.get('rol') in _ROLES else 'invitado'
    return {
        'v3_sesion': {
            'autenticado': bool(session.get('autenticado')),
            'invitado':    bool(session.get('invitado', True)) or rol == 'invitado',
            'usuario':     session.get('usuario', 'Invitado'),
            'email':       session.get('email', ''),
            'rol':         rol,
        }
    }


@paginas_bp.route('/v3')
@pagina_v3_con_invitado
def escritorio_v3():
    """Escritorio v3. /v3?capa=…&sel=… abre el mapa con esa capa y selección.
    Enlace de ruta compartida: /v3?o=lat,lon&d=lat,lon&v=coche|camion|pie&e=1&eo=vgs
    &t=salir|llegar&h=AAAA-MM-DDTHH:MM (hora local de Europe/Madrid, sin zona)."""
    params = _capa_y_seleccion(request.args)
    ruta, invalidos = _ruta_compartida(request.args)
    if ruta:
        params['ruta'] = ruta
    if invalidos:
        params['ruta_invalidos'] = invalidos
    # Créditos: la atribución de TomTom solo se muestra si el tráfico real está activo
    tomtom = (os.environ.get('TRAFICO_PROVEEDOR', '').lower() == 'tomtom'
              and bool(os.environ.get('TOMTOM_API_KEY', '').strip()))
    return render_template('v3/escritorio.html', v3_params=params, v3_tomtom=tomtom, **_contexto_v3())


def _ruta_compartida(args):
    """Valida los parámetros de un enlace de ruta. Devuelve (ruta, nombres_invalidos);
    los parámetros no válidos se ignoran (la página avisa)."""
    ruta, invalidos = {}, []

    def punto(texto):
        try:
            lat, lon = (float(x) for x in texto.split(','))
        except (ValueError, AttributeError):
            return None
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return [round(lat, 6), round(lon, 6)]
        return None

    for clave in ('o', 'd'):
        if clave in args:
            p = punto(args.get(clave, '')[:60])
            if p:
                ruta[clave] = p
            else:
                invalidos.append(clave)
    validadores = {
        'v':  lambda x: x in ('coche', 'camion', 'pie'),
        'e':  lambda x: x in ('0', '1'),
        'eo': lambda x: len(x) <= 3 and set(x) <= set('vgs'),
        't':  lambda x: x in ('ahora', 'salir', 'llegar'),
    }
    for clave, ok in validadores.items():
        if clave in args:
            valor = args.get(clave, '')[:10]
            if ok(valor):
                ruta[clave] = valor
            else:
                invalidos.append(clave)
    if 'h' in args:
        texto = args.get('h', '')[:16]
        try:
            datetime.strptime(texto, '%Y-%m-%dT%H:%M')
            ruta['h'] = texto
        except ValueError:
            invalidos.append('h')
    return ruta, invalidos


MAX_SEL_ENLACE = 200
_RE_CAPA = re.compile(r'^[a-z0-9_]{1,40}$')


def _capa_y_seleccion(args):
    """?capa=<id>&sel=fid,fid… (enlaces de /tabla). La capa solo con [a-z_]; la
    selección, hasta MAX_SEL_ENLACE enteros. Lo que no cumple se descarta y se avisa."""
    params = {}
    capa = args.get('capa', '')
    if capa:
        if _RE_CAPA.match(capa):
            params['capa'] = capa
        else:
            params['capa_invalida'] = True
    sel = args.get('sel', '')
    if sel and 'capa' in params:
        trozos = sel[:4000].split(',')
        fids = []
        for t in trozos:
            t = t.strip()
            if t.isdigit() and len(t) <= 12:
                fids.append(int(t))
        if fids:
            params['sel'] = fids[:MAX_SEL_ENLACE]
        if len(fids) != len(trozos) or len(fids) > MAX_SEL_ENLACE:
            params['sel_recortada'] = True
    return params


@paginas_bp.route('/acceso')
def acceso_v3():
    """Página de acceso v3 (iniciar sesión, crear cuenta o entrar como invitado)."""
    destino = _destino_seguro(request.args.get('next'))
    return render_template('v3/acceso.html', v3_next=destino, **_contexto_v3())


@paginas_bp.route('/tabla')
@pagina_v3_con_invitado
def tabla_v3():
    """Tabla de atributos v3 (?capa=…&filtro=…). Invitado y registrado: solo lectura."""
    params = {}
    if _RE_CAPA.match(request.args.get('capa', '')):
        params['capa'] = request.args['capa']
    filtro = request.args.get('filtro', '')
    if filtro and len(filtro) <= 500:
        params['filtro'] = filtro
    ctx = _contexto_v3()
    return render_template('v3/tabla.html', v3_params=params,
                           v3_solo_lectura=ctx['v3_sesion']['rol'] != 'admin', **ctx)


@paginas_bp.route('/usuarios')
@pagina_v3_requiere_rol('admin')
def usuarios_v3():
    """Administración de usuarios v3 — solo admin."""
    return render_template('v3/usuarios.html', **_contexto_v3())


@paginas_bp.route('/mobile')
def mobile():
    return render_template('mobile.html')


@paginas_bp.route('/sw.js')
def service_worker():
    return current_app.send_static_file('sw.js')