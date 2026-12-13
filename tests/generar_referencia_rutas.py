"""
tests/generar_referencia_rutas.py
Guarda en tests/data/rutas_referencia.json las respuestas de /api/calcular-ruta
con el formato ANTIGUO de petición (tipo_vehiculo + emergencia + opciones,
obstáculos, pesos de Momento, coeficiente y factor global de eventos).

Se generó el 13/12/2026 ANTES de los cambios de la Fase 2 de v3.
test_rutas_referencia.py exige que esas mismas peticiones den hoy la misma
respuesta, para que v1/v2 no cambien.
No volver a generarlo salvo que se cambie a propósito el comportamiento del motor.

Uso:  .venv\\Scripts\\python.exe tests\\generar_referencia_rutas.py
"""
import json
import logging
import os
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
os.chdir(RAIZ)
os.environ['TRAFICO_PROVEEDOR'] = ''            # sin tráfico real: resultado determinista
os.environ.setdefault('FLASK_DEBUG', 'true')
os.environ.setdefault('FLASK_SECRET_KEY', 'clave-de-test')
os.environ.setdefault('SQLALCHEMY_DATABASE_URI', 'sqlite:///:memory:')
SALIDA = os.path.join(RAIZ, 'tests', 'data', 'rutas_referencia.json')

PAREJAS = {
    'centro_corta': ({'lat': 37.55838, 'lon': -1.81129}, {'lat': 37.56300, 'lon': -1.81037}),
    'a_la_estacion': ({'lat': 37.55838, 'lon': -1.81129}, {'lat': 37.58000, 'lon': -1.73520}),
    'salud_francés': ({'lat': 37.56152, 'lon': -1.80857}, {'lat': 37.55146, 'lon': -1.81352}),
}


def casos(client):
    """Lista de (nombre, payload). Los obstáculos se colocan a mitad de la ruta de turismo."""
    out = []
    for nombre, (o, d) in PAREJAS.items():
        base = {'origen': o, 'destino': d}
        coords = client.post('/api/calcular-ruta', json=base).get_json()['ruta']['geometry']['coordinates']
        mitad = coords[len(coords) // 2]
        cuarto = coords[len(coords) // 4]
        obs = lambda nivel, c=mitad: [{'lat': c[1], 'lon': c[0], 'radio': 7, 'nivel': nivel}]
        seg = [{'s': coords[i], 'e': coords[i + 1], 'factor_momento': 2.0} for i in range(2, min(12, len(coords) - 1))]
        variantes = {
            'coche':                {},
            'camion':               {'tipo_vehiculo': 'camion'},
            'emerg':                {'emergencia': True},
            'emerg_sin_vel':        {'emergencia': True, 'emerg_velocidad': False},
            'emerg_sin_sentido':    {'emergencia': True, 'emerg_sentido': False},
            'emerg_libre':          {'emergencia': True, 'emerg_velocidad': False, 'emerg_giros': False, 'emerg_sentido': False},
            'camion_emerg_libre':   {'tipo_vehiculo': 'camion', 'emergencia': True, 'emerg_velocidad': False,
                                     'emerg_giros': False, 'emerg_sentido': False},
            'obstaculo_n1':         {'obstaculos': obs(1)},
            'obstaculo_n3':         {'obstaculos': obs(3)},
            'obst_n2_x2_coef_ev':   {'obstaculos': obs(2) + obs(2, cuarto), 'coef_temporal': 1.3,
                                     'factor_eventos_global': 2.5, 'pesos': seg,
                                     'modo_tiempo': 'salir', 'momento_dia': 3, 'momento_hora': 8.5},
        }
        for v, extra in variantes.items():
            out.append((f'{nombre}/{v}', dict(base, **extra)))
    # Errores del formato antiguo
    o, d = PAREJAS['centro_corta']
    out.append(('error/tipo_vehiculo_invalido', {'origen': o, 'destino': d, 'tipo_vehiculo': 'moto'}))
    out.append(('error/sin_destino', {'origen': o}))
    return out


def preparar():
    logging.disable(logging.CRITICAL)
    from app import app
    import capas_init
    import state
    if state.grafo_vias is None:
        capas_init.cargar_capas_arranque()
    return app.test_client()


def main():
    client = preparar()
    datos = []
    for nombre, payload in casos(client):
        r = client.post('/api/calcular-ruta', json=payload)
        datos.append({'nombre': nombre, 'payload': payload, 'status': r.status_code, 'respuesta': r.get_json()})
        print(f'{r.status_code}  {nombre:40} {datos[-1]["respuesta"].get("mensaje") or datos[-1]["respuesta"].get("error")}')
    os.makedirs(os.path.dirname(SALIDA), exist_ok=True)
    with open(SALIDA, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)
    print(f'{len(datos)} respuestas guardadas en {os.path.relpath(SALIDA, RAIZ)}')


if __name__ == '__main__':
    main()
