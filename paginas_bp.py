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


@paginas_bp.route('/v2')
def index_v2():
    """Versión 2 de la interfaz de escritorio (tema modernizado). La v1 sigue en /."""
    if not session.get('autenticado'):
        return redirect(url_for('auth_bp.login_page'))
    return render_template('index_v2.html')


@paginas_bp.route('/mobile')
def mobile():
    return render_template('mobile.html')


@paginas_bp.route('/sw.js')
def service_worker():
    return current_app.send_static_file('sw.js')