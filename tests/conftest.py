import os, sys

# Modo debug para que app.py no exija SECRET_KEY real ni cookies seguras
os.environ.setdefault('FLASK_DEBUG', 'true')
os.environ.setdefault('FLASK_SECRET_KEY', 'clave-de-test')
os.environ.setdefault('SQLALCHEMY_DATABASE_URI', 'sqlite:///:memory:')

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))