import os, sys

# Modo debug para que app.py no exija SECRET_KEY real ni cookies seguras
os.environ.setdefault('FLASK_DEBUG', 'true')
os.environ.setdefault('FLASK_SECRET_KEY', 'clave-de-test')
os.environ.setdefault('SQLALCHEMY_DATABASE_URI', 'sqlite:///:memory:')

# Las capas editables de /tabla (DB/capas) y sus copias (backups/capas) van a
# carpetas temporales: los tests nunca tocan las reales
import tempfile as _tempfile
_TMP_CAPAS = _tempfile.mkdtemp(prefix='georuta_test_capas_')
os.environ['GEORUTA_DIR_CAPAS'] = os.path.join(_TMP_CAPAS, 'capas')
os.environ['GEORUTA_DIR_BACKUPS_CAPAS'] = os.path.join(_TMP_CAPAS, 'backups')

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


import pytest


@pytest.fixture(scope='session')
def client_rutas():
    """Cliente con la red de vías cargada y sin tráfico real (resultado determinista)."""
    os.environ['TRAFICO_PROVEEDOR'] = ''
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    from app import app
    import capas_init
    import state
    if state.grafo_vias is None:
        cwd = os.getcwd()
        os.chdir(raiz)
        try:
            capas_init.cargar_capas_arranque()
        finally:
            os.chdir(cwd)
    assert state.grafo_vias is not None, 'No se pudo cargar la red de vías'
    return app.test_client()
