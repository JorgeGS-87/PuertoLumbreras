"""
paginas_bp.py
Blueprint de páginas HTML principales (escritorio y móvil) y service worker.
Extraído de app.py como parte de la reorganización en blueprints (paso 9/9).
"""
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


@paginas_bp.route('/mobile')
def mobile():
    return render_template('mobile.html')


@paginas_bp.route('/sw.js')
def service_worker():
    return current_app.send_static_file('sw.js')