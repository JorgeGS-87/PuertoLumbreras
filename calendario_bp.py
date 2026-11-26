"""
calendario_bp.py
Blueprint del calendario de tipos de día (lectivo/laborable/festivo/evento).
Extraído de app.py como parte de la reorganización en blueprints (paso 7/9).
"""
import json
import os
from datetime import datetime

from flask import Blueprint, jsonify, request

from auth_utils import _requiere_rol

calendario_bp = Blueprint('calendario_bp', __name__)

# calendario.json se busca primero junto al script; si no, en static/data/
_base_dir = os.path.dirname(os.path.abspath(__file__))
_candidates = [
    os.path.join(_base_dir, 'calendario.json'),
    os.path.join(_base_dir, 'static', 'data', 'calendario.json'),
]
CALENDARIO_PATH = next((p for p in _candidates if os.path.exists(p)), _candidates[0])

_TIPOS_DIAS = {'lectivo', 'laborable', 'festivo', 'evento'}


def _cargar_calendario_disk():
    if os.path.exists(CALENDARIO_PATH):
        try:
            with open(CALENDARIO_PATH, 'r', encoding='utf-8') as f:
                return json.load(f).get('dias', {})
        except Exception:
            pass
    return {}


def _guardar_calendario_disk(dias):
    with open(CALENDARIO_PATH, 'w', encoding='utf-8') as f:
        json.dump({'dias': dias}, f, ensure_ascii=False, indent=2)


def _defecto_para_fecha(fecha_str):
    """Array por defecto para 'YYYY-MM-DD'. L-V → lectivo+laborable, S-D → []."""
    try:
        dow = datetime.strptime(fecha_str, '%Y-%m-%d').weekday()
        return ['lectivo', 'laborable'] if dow < 5 else []
    except ValueError:
        return []


@calendario_bp.route('/api/calendario')
def api_get_calendario():
    return jsonify({'dias': _cargar_calendario_disk()})


@calendario_bp.route('/api/calendario', methods=['POST'])
@_requiere_rol('admin')
def api_set_calendario():
    data = request.get_json(force=True, silent=True) or {}
    dias = data.get('dias', {})
    if not isinstance(dias, dict):
        return jsonify({'error': 'Formato inválido'}), 400

    dias_limpios = {}
    for k, v in dias.items():
        if isinstance(v, list):
            arr = [t for t in v if t in _TIPOS_DIAS]
        elif isinstance(v, str) and v in _TIPOS_DIAS:
            arr = [v]
        else:
            continue
        # Solo guardar si se desvía del defecto para ese día
        if arr != _defecto_para_fecha(k):
            dias_limpios[k] = arr

    _guardar_calendario_disk(dias_limpios)
    return jsonify({'ok': True, 'total': len(dias_limpios)})