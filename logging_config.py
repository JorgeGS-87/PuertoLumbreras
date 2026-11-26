"""Configuración única de logging. Se llama una vez, al principio de app.py."""
import logging
import os
from logging.handlers import RotatingFileHandler


def configurar_logging():
    root = logging.getLogger()
    if getattr(root, '_georuta_ok', False):
        return
    debug = os.environ.get('FLASK_DEBUG', 'false').strip().lower() in ('1', 'true', 'yes')
    nivel = os.environ.get('LOG_LEVEL', 'DEBUG' if debug else 'INFO').upper()
    fmt = logging.Formatter('%(asctime)s %(levelname)-8s %(name)s: %(message)s',
                            '%Y-%m-%d %H:%M:%S')

    root.setLevel(nivel)
    consola = logging.StreamHandler()
    consola.setFormatter(fmt)
    root.addHandler(consola)

    # Fichero rotativo (2 MB x 5) solo fuera de debug: con el reloader de
    # Werkzeug hay dos procesos escribiendo y en Windows falla la rotación.
    if not debug:
        os.makedirs('logs', exist_ok=True)
        fh = RotatingFileHandler('logs/georuta.log', maxBytes=2_000_000,
                                 backupCount=5, encoding='utf-8')
        fh.setFormatter(fmt)
        root.addHandler(fh)

    # Librerías ruidosas
    for nombre in ('engineio', 'socketio'):
        logging.getLogger(nombre).setLevel(logging.WARNING)

    
    import warnings
    warnings.filterwarnings('ignore', message="errors='ignore' is deprecated",
                            category=FutureWarning)

    root._georuta_ok = True