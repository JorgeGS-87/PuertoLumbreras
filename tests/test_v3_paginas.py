"""Control de rol en servidor de las páginas v3 (/v3, /acceso, /tabla, /usuarios)
y comprobación de que las interfaces anteriores (/, /v2, /v2.0, /v2.1) no cambian."""
import pytest


@pytest.fixture()
def client():
    """Cliente nuevo por test: cada uno empieza sin sesión."""
    from app import app
    return app.test_client()


def _con_rol(client, rol):
    with client.session_transaction() as s:
        s['autenticado'] = True
        s['rol'] = rol
        s['invitado'] = rol == 'invitado'
        s['usuario'] = {'invitado': 'Invitado', 'registrado': 'ana', 'admin': 'admin'}[rol]
        if rol != 'invitado':
            s['email'] = f'{s["usuario"]}@ejemplo.es'


def _rol_en_sesion(client):
    with client.session_transaction() as s:
        return s.get('autenticado'), s.get('rol')


# ── /v3 ──────────────────────────────────────────────────────────────────────

def test_v3_sin_sesion_crea_invitado(client):
    r = client.get('/v3')
    assert r.status_code == 200
    assert _rol_en_sesion(client) == (True, 'invitado')
    html = r.get_data(as_text=True)
    assert 'id="v3-dlg-acceso"' in html and 'v3-escritorio.js' in html


@pytest.mark.parametrize('rol', ['invitado', 'registrado', 'admin'])
def test_v3_abre_con_cualquier_rol_y_no_cambia_la_sesion(client, rol):
    _con_rol(client, rol)
    assert client.get('/v3').status_code == 200
    assert _rol_en_sesion(client) == (True, rol)


def test_v3_pasa_capa_y_seleccion_al_cliente(client):
    html = client.get('/v3?capa=vias&sel=12,40').get_data(as_text=True)
    assert '"capa": "vias"' in html and '"sel": [12, 40]' in html


def test_v3_valida_capa_y_seleccion_del_enlace(client):
    html = client.get('/v3?capa=../etc&sel=1').get_data(as_text=True)
    assert '"capa_invalida": true' in html and '"sel"' not in html
    html = client.get('/v3?capa=pois&sel=3,x,4').get_data(as_text=True)
    assert '"sel": [3, 4]' in html and '"sel_recortada": true' in html
    largo = ','.join(str(i) for i in range(1, 400))
    html = client.get(f'/v3?capa=vias&sel={largo}').get_data(as_text=True)
    assert '"sel": [1, 2,' in html and ', 200]' in html and '"sel_recortada": true' in html


def test_tabla_valida_capa_y_filtro(client):
    html = client.get('/tabla?capa=VIAS;drop&filtro=' + 'x' * 600).get_data(as_text=True)
    assert '"capa"' not in html and '"filtro"' not in html


def _params_v3(html):
    import json, re
    m = re.search(r'window\.GEORUTA_V3 = (\{.*?\});\s*\n', html)
    assert m, 'GEORUTA_V3 no encontrado'
    return json.loads(m.group(1))['params']


def test_v3_enlace_de_ruta_valido(client):
    html = client.get('/v3?o=37.55838,-1.81129&d=37.56300,-1.81037&v=camion&e=1&eo=vs'
                      '&t=llegar&h=2026-12-14T08:30').get_data(as_text=True)
    params = _params_v3(html)
    assert params['ruta'] == {'o': [37.55838, -1.81129], 'd': [37.563, -1.81037], 'v': 'camion',
                              'e': '1', 'eo': 'vs', 't': 'llegar', 'h': '2026-12-14T08:30'}
    assert 'ruta_invalidos' not in params
    assert 'v3-ruta.js' in html and 'route-manager.js' in html and 'qrcode-generator.js' in html


def test_v3_enlace_de_ruta_ignora_parametros_invalidos(client):
    html = client.get('/v3?o=abc&d=95,-1.8&v=moto&e=2&eo=vxz&t=ayer&h=2026-13-40T25:00'
                      '&x=<script>').get_data(as_text=True)
    params = _params_v3(html)
    assert 'ruta' not in params
    assert sorted(params['ruta_invalidos']) == sorted(['o', 'd', 'v', 'e', 'eo', 't', 'h'])
    assert '<script>' not in html.split('window.GEORUTA_V3', 1)[1].split('</script>', 1)[0]


def test_v3_sin_enlace_de_ruta(client):
    params = _params_v3(client.get('/v3').get_data(as_text=True))
    assert 'ruta' not in params and 'ruta_invalidos' not in params


def test_v3_no_expone_datos_internos_de_la_sesion(client):
    _con_rol(client, 'registrado')
    with client.session_transaction() as s:
        s['user_id'] = '507f1f77bcf86cd799439011'
    html = client.get('/v3').get_data(as_text=True)
    assert '507f1f77bcf86cd799439011' not in html


# ── /acceso ──────────────────────────────────────────────────────────────────

def test_acceso_abierta_sin_sesion(client):
    r = client.get('/acceso')
    assert r.status_code == 200
    assert 'data-modo-acceso="pagina"' in r.get_data(as_text=True)


@pytest.mark.parametrize('destino,esperado', [
    ('/usuarios', '/usuarios'),
    ('//evil.example/x', '/v3'),
    ('https://evil.example/', '/v3'),
    ('/\\evil.example', '/v3'),
])
def test_acceso_solo_redirige_a_rutas_internas(client, destino, esperado):
    html = client.get('/acceso', query_string={'next': destino}).get_data(as_text=True)
    assert f'"next": "{esperado}"' in html


# ── /tabla ───────────────────────────────────────────────────────────────────

def test_tabla_sin_sesion_crea_invitado_y_abre_en_solo_lectura(client):
    r = client.get('/tabla?capa=vias&filtro=highway%3Dprimary')
    assert r.status_code == 200
    assert _rol_en_sesion(client) == (True, 'invitado')
    html = r.get_data(as_text=True)
    assert 'Solo lectura' in html and 'highway=primary' in html


def test_tabla_registrado_solo_lectura(client):
    _con_rol(client, 'registrado')
    assert 'Solo lectura' in client.get('/tabla').get_data(as_text=True)


def test_tabla_admin_puede_editar(client):
    _con_rol(client, 'admin')
    html = client.get('/tabla').get_data(as_text=True)
    assert 'Administrador · edición' in html and 'Solo lectura</span>' not in html
    assert 'title="Solo el administrador"' not in html
    assert 'v3/js/v3-tabla-edicion.js' in html


def test_tabla_no_admin_ve_edicion_desactivada(client):
    _con_rol(client, 'registrado')
    html = client.get('/tabla').get_data(as_text=True)
    assert 'disabled title="Solo el administrador"' in html


# ── /usuarios ────────────────────────────────────────────────────────────────

def test_usuarios_sin_sesion_redirige_a_acceso(client):
    r = client.get('/usuarios')
    assert r.status_code == 302
    assert r.headers['Location'].endswith('/acceso?next=/usuarios')


@pytest.mark.parametrize('rol', ['invitado', 'registrado'])
def test_usuarios_sin_rol_admin_da_403_con_vuelta_al_mapa(client, rol):
    _con_rol(client, rol)
    r = client.get('/usuarios')
    assert r.status_code == 403
    html = r.get_data(as_text=True)
    assert 'Volver al mapa' in html and 'href="/v3"' in html


def test_usuarios_admin_200(client):
    _con_rol(client, 'admin')
    assert client.get('/usuarios').status_code == 200


# ── Interfaces anteriores sin cambios ────────────────────────────────────────

def test_v1_sin_sesion_sigue_yendo_a_login(client):
    r = client.get('/', headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0)'})
    assert r.status_code == 302 and r.headers['Location'].endswith('/login')


def test_v2_sigue_redirigiendo_a_v2_0(client):
    _con_rol(client, 'invitado')
    r = client.get('/v2')
    assert r.status_code == 302 and r.headers['Location'].endswith('/v2.0')


@pytest.mark.parametrize('ruta,version', [('/v2.0', '2.0'), ('/v2.1', '2.1')])
def test_v2x_siguen_igual(client, ruta, version):
    assert client.get(ruta).status_code == 302          # sin sesión, a login como antes
    _con_rol(client, 'invitado')
    html = client.get(ruta).get_data(as_text=True)
    assert f"GEORUTA_UI_VERSION = '{version}'" in html or f"GEORUTA_UI_VERSION = '{version}" in html and 'v3/' not in html
