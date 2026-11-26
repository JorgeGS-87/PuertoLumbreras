"""
utils_zip.py
Extracción segura de archivos ZIP: protección contra Zip Slip y zip bombs.
Extraído de app.py como parte de la reorganización en blueprints (paso 1/9).
"""
import os
import zipfile

# Límites pensados para capas GIS de un municipio (shapefiles/GeoJSON de unos
# pocos MB); ampliar si en el futuro se manejan capas mucho más grandes.
_ZIP_MAX_ARCHIVOS      = 200
_ZIP_MAX_TAMANO_TOTAL  = 300 * 1024 * 1024   # 300 MB descomprimidos
_ZIP_MAX_RATIO         = 100                  # ratio máx. tamaño_descomprimido / tamaño_comprimido


class ZipInseguroError(Exception):
    """Se lanza cuando un ZIP contiene una entrada peligrosa o excede los límites."""
    pass


def _extraer_zip_seguro(zip_path, destino):
    """
    Extrae zip_path en destino validando cada entrada contra:
      - Path traversal (Zip Slip): ninguna ruta puede salir de `destino`.
      - Rutas absolutas o símbolos de unidad (Windows).
      - Número máximo de archivos.
      - Tamaño total descomprimido máximo.
      - Ratio de compresión sospechoso (zip bomb).
    Lanza ZipInseguroError con un mensaje claro si algo no pasa la validación;
    no deja ficheros parciales sueltos en `destino` si falla a mitad.
    """
    destino_abs = os.path.realpath(destino)
    os.makedirs(destino_abs, exist_ok=True)

    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()

        if len(infos) > _ZIP_MAX_ARCHIVOS:
            raise ZipInseguroError(
                f'El ZIP contiene {len(infos)} archivos — máximo permitido: {_ZIP_MAX_ARCHIVOS}.'
            )

        tamano_total = 0
        for info in infos:
            nombre = info.filename

            # Rechazar rutas absolutas y unidades de Windows (C:\...)
            if os.path.isabs(nombre) or (len(nombre) > 1 and nombre[1] == ':'):
                raise ZipInseguroError(f'Entrada con ruta absoluta no permitida: "{nombre}"')

            # Resolver la ruta final y comprobar que sigue dentro de destino_abs
            destino_final = os.path.realpath(os.path.join(destino_abs, nombre))
            if not (destino_final == destino_abs or
                    destino_final.startswith(destino_abs + os.sep)):
                raise ZipInseguroError(f'Entrada intenta escribir fuera de la carpeta destino: "{nombre}"')

            tamano_total += info.file_size
            if tamano_total > _ZIP_MAX_TAMANO_TOTAL:
                raise ZipInseguroError(
                    f'El contenido descomprimido supera el límite de '
                    f'{_ZIP_MAX_TAMANO_TOTAL // (1024*1024)} MB.'
                )

            # Ratio de compresión sospechoso → probable zip bomb
            if info.compress_size > 0:
                ratio = info.file_size / info.compress_size
                if ratio > _ZIP_MAX_RATIO:
                    raise ZipInseguroError(
                        f'Entrada "{nombre}" tiene una ratio de compresión anómala '
                        f'({ratio:.0f}x) — posible archivo malicioso.'
                    )

        # Todas las entradas son seguras → extraer
        escritos = 0
        for info in infos:
            if info.is_dir():
                os.makedirs(os.path.join(destino_abs, info.filename), exist_ok=True)
                continue
            ruta = os.path.join(destino_abs, info.filename)
            os.makedirs(os.path.dirname(ruta), exist_ok=True)
            with z.open(info) as src, open(ruta, 'wb') as dst:
                while True:
                    bloque = src.read(1024 * 1024)
                    if not bloque:
                        break
                    escritos += len(bloque)
                    if escritos > _ZIP_MAX_TAMANO_TOTAL:
                        raise ZipInseguroError('El contenido descomprimido supera el límite permitido.')
                    dst.write(bloque)

    return destino_abs