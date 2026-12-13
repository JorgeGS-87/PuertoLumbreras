"""
scripts/arreglar_codificacion.py
Corrige textos de POI con la codificación rota (mojibake) en
static/data/PuntosDinteres.zip.

Diagnóstico: algunos textos se guardaron en CP850 (código de página de MS-DOS)
y después se leyeron como Latin-1, así que cada letra acentuada se convirtió en
otro carácter:  Í (0xD6) -> «Ö»,  Ó (0xE0) -> «à»,  í (0xA1) -> «¡»,
ó (0xA2) -> «¢»...  La reparación es  texto.encode('latin-1').decode('cp850').

Solo se toca un texto si:
  1) contiene algún carácter que delata el CP850 leído como Latin-1
     (no aparece en castellano bien escrito), y
  2) el resultado de repararlo solo contiene letras y signos normales.
Si un texto cumple 1) pero no 2), el script se detiene sin escribir nada.

Se modifica únicamente el .dbf, byte a byte y campo a campo; el resto de
ficheros del ZIP (.shp, .shx, .prj, .cpg, .sbn, .sbx) se copian tal cual.
Antes de escribir se guarda una copia en backups/ (no se commitea).

Uso:   python scripts/arreglar_codificacion.py            (solo muestra los cambios)
       python scripts/arreglar_codificacion.py --aplicar  (copia en backups/ y corrige)
Volver a ejecutarlo no cambia nada: los textos ya corregidos no se tocan.
"""
import io
import os
import re
import shutil
import struct
import sys
import zipfile
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZIP_POIS = os.path.join(BASE_DIR, 'static', 'data', 'PuntosDinteres.zip')
DIR_BACKUP = os.path.join(BASE_DIR, 'backups')

# Caracteres que en estos datos solo pueden salir de CP850 leído como Latin-1:
#   ¡ ¢ £ ¤ ¥ ¦ § ¨ µ -> í ó ú ñ Ñ ª º ¿ Á      Ö à -> Í Ó
# y los de control C1 (0x80-0x9F) -> é ü É...
DELATORES = re.compile('[¡¢£¤¥¦§¨µÖà\u0080-\u009f]')
# Lo que se admite en un texto ya reparado
VALIDO = re.compile(r"^[\w\s.,;:/'\"()&@+\-ºª¿?!¡#%*·]*$")


def reparar(texto):
    """Devuelve el texto reparado, o el mismo si no tiene mojibake."""
    if not DELATORES.search(texto):
        return texto
    nuevo = texto.encode('latin-1').decode('cp850')
    if not VALIDO.match(nuevo) or DELATORES.search(nuevo.replace('¡', '')):
        raise ValueError(f'No se puede reparar con seguridad: {texto!r} -> {nuevo!r}')
    return nuevo


def _campos_dbf(dbf):
    n_reg, long_cab, long_reg = struct.unpack('<IHH', dbf[4:12])
    campos, desp = [], 1                     # byte 0 de cada registro: marca de borrado
    for i in range(32, long_cab - 1, 32):
        d = dbf[i:i + 32]
        nombre = d[:11].split(b'\0')[0].decode('utf-8', 'replace')
        tipo, long_campo = chr(d[11]), d[16]
        campos.append((nombre, tipo, desp, long_campo))
        desp += long_campo
    return n_reg, long_cab, long_reg, campos


def corregir_dbf(dbf):
    """Devuelve (dbf_corregido, cambios) con cambios = [(registro, campo, antes, después)]."""
    dbf = bytearray(dbf)
    n_reg, long_cab, long_reg, campos = _campos_dbf(dbf)
    cambios = []
    for r in range(n_reg):
        base = long_cab + r * long_reg
        for nombre, tipo, desp, long_campo in campos:
            if tipo != 'C':
                continue
            ini = base + desp
            crudo = bytes(dbf[ini:ini + long_campo])
            texto = crudo.decode('utf-8').rstrip(' \0')
            nuevo = reparar(texto)
            if nuevo == texto:
                continue
            bytes_nuevo = nuevo.encode('utf-8')
            if len(bytes_nuevo) > long_campo:
                raise ValueError(f'Registro {r}, {nombre}: no cabe en {long_campo} bytes')
            dbf[ini:ini + long_campo] = bytes_nuevo.ljust(long_campo, b' ')
            cambios.append((r, nombre, texto, nuevo))
    return bytes(dbf), cambios


def main():
    aplicar = '--aplicar' in sys.argv[1:]
    with zipfile.ZipFile(ZIP_POIS) as z:
        miembros = [(info, z.read(info)) for info in z.infolist()]

    salida, todos = [], []
    for info, datos in miembros:
        if info.filename.lower().endswith('.dbf'):
            datos, cambios = corregir_dbf(datos)
            todos += [(info.filename, *c) for c in cambios]
        salida.append((info, datos))

    for fichero, r, campo, antes, despues in todos:
        print(f'{fichero} registro {r:>3} {campo:<10} {antes}  ->  {despues}')
    print(f'{len(todos)} textos a corregir.')

    if not todos or not aplicar:
        if todos:
            print('Nada escrito. Para aplicar: python scripts/arreglar_codificacion.py --aplicar')
        return

    os.makedirs(DIR_BACKUP, exist_ok=True)
    copia = os.path.join(DIR_BACKUP, f'PuntosDinteres_{datetime.now():%Y-%m-%d_%H%M%S}_antes_codificacion.zip')
    shutil.copy2(ZIP_POIS, copia)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for info, datos in salida:            # mismo orden, nombres, fechas y compresión
            z.writestr(info, datos)
    tmp = ZIP_POIS + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(buf.getvalue())
    os.replace(tmp, ZIP_POIS)
    print(f'Corregido {os.path.relpath(ZIP_POIS, BASE_DIR)}. Copia del original: {os.path.relpath(copia, BASE_DIR)}')


if __name__ == '__main__':
    main()
