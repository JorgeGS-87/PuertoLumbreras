"""Momento en la v3 (fase 4): las categorías de time.js respetan el tipo de día del
calendario. Se ejecutan los JS reales (time.js con sus PERIODOS_CRITICOS y
v3-momento-reglas.js) con Deno; si Deno no está instalado, el test se omite."""
import json
import os
import shutil
import subprocess
import tempfile

import pytest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DENO = shutil.which('deno')

# Entorno mínimo para cargar time.js fuera del navegador (no se usa el mapa)
_STUBS = """
globalThis.window = globalThis;
globalThis.document = { readyState: 'complete', getElementById: () => null, querySelector: () => null };
const _capa = { addTo() { return this; }, clearLayers() {}, addLayer() {} };
globalThis.L = { layerGroup: () => Object.create(_capa) };
globalThis.map = { addLayer() {} };
globalThis.showNotification = () => {};
"""

_PRUEBA = """
const R = window.V3MomentoReglas;
const P = PERIODOS_CRITICOS;
const lunes = new Date(2026, 11, 14, 8, 30);          // lunes 14/12/2026 08:30
const sabado = new Date(2026, 11, 19, 12, 30);
const LECTIVO = ['lectivo', 'laborable'], FESTIVO = ['festivo'], SOLO_LABORABLE = ['laborable'];
const res = {
    categorias: Object.keys(P),
    colegio_lectivo: R.factorCategoria('colegios', P.colegios, lunes, LECTIVO),
    colegio_festivo: R.factorCategoria('colegios', P.colegios, lunes, FESTIVO),
    colegio_no_lectivo: R.factorCategoria('colegios', P.colegios, lunes, SOLO_LABORABLE),
    oficina_lectivo: R.factorCategoria('oficinas', P.oficinas, lunes, LECTIVO),
    oficina_festivo: R.factorCategoria('oficinas', P.oficinas, lunes, FESTIVO),
    gasolinera_festivo: R.factorCategoria('gasolineras', P.gasolineras, lunes, FESTIVO),
    dia_lunes_festivo: R.diaEfectivo(lunes, FESTIVO),
    dia_sabado: R.diaEfectivo(sabado, FESTIVO),
    iglesia_lunes_festivo_11h: R.factorCategoria('iglesias', P.iglesias, new Date(2026, 11, 14, 11, 0), FESTIVO),
    texto_colegios: R.textoHorario(P.colegios),
    texto_ocio: R.textoHorario(P.ocio),
};
console.log(JSON.stringify(res));
"""


def _leer(ruta):
    with open(os.path.join(RAIZ, ruta), encoding='utf-8') as f:
        return f.read()


@pytest.fixture(scope='module')
def resultado():
    if not DENO:
        pytest.skip('Deno no está instalado')
    codigo = '\n'.join([_STUBS, _leer('static/js/temporal/time.js'),
                        _leer('static/v3/js/v3-momento-reglas.js'), _PRUEBA])
    with tempfile.TemporaryDirectory() as tmp:
        ruta = os.path.join(tmp, 'prueba_momento.js')
        with open(ruta, 'w', encoding='utf-8') as f:
            f.write(codigo)
        r = subprocess.run([DENO, 'run', '--quiet', ruta], capture_output=True, text=True,
                           encoding='utf-8', timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_siete_categorias_de_time_js(resultado):
    assert resultado['categorias'] == ['colegios', 'iglesias', 'oficinas', 'ocio',
                                       'farmacias', 'gasolineras', 'monumentos']


def test_misma_hora_lectivo_y_festivo_dan_factores_distintos_para_colegios(resultado):
    assert resultado['colegio_lectivo'] == 1.6
    assert resultado['colegio_festivo'] == 1
    assert resultado['colegio_lectivo'] != resultado['colegio_festivo']


def test_colegios_solo_en_lectivo_y_oficinas_solo_en_laborable(resultado):
    assert resultado['colegio_no_lectivo'] == 1          # laborable sin clases (vacaciones)
    assert resultado['oficina_lectivo'] == 1.6
    assert resultado['oficina_festivo'] == 1


def test_festivo_entre_semana_es_domingo(resultado):
    assert resultado['dia_lunes_festivo'] == 7
    assert resultado['dia_sabado'] == 6                  # el sábado sigue siendo sábado
    assert resultado['iglesia_lunes_festivo_11h'] == 1.3
    assert resultado['gasolinera_festivo'] == 1.6        # todos los días


def test_texto_de_horarios_sale_de_los_datos(resultado):
    assert resultado['texto_colegios'] == 'L-V 8-9, 13:30-14:30, 17-17:30 h'
    assert resultado['texto_ocio'] == 'V-D 12-15, 20-24 h'
