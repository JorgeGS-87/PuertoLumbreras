"""
El formato ANTIGUO de /api/calcular-ruta (v1/v2) debe dar exactamente la misma
respuesta que antes de la Fase 2 de v3. Referencia: tests/data/rutas_referencia.json,
generada con tests/generar_referencia_rutas.py antes de los cambios.
"""
import json
import os

import pytest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REFERENCIA = os.path.join(RAIZ, 'tests', 'data', 'rutas_referencia.json')
with open(REFERENCIA, encoding='utf-8') as _f:
    CASOS = json.load(_f)


@pytest.mark.parametrize('caso', CASOS, ids=[c['nombre'] for c in CASOS])
def test_formato_antiguo_sin_cambios(client_rutas, caso):
    r = client_rutas.post('/api/calcular-ruta', json=caso['payload'])
    assert r.status_code == caso['status']
    assert r.get_json() == caso['respuesta']
