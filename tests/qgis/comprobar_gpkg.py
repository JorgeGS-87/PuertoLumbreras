"""Comprueba con las librerías de QGIS un .gpkg exportado por /tabla.
Uso (con el Python de QGIS):
    "C:\\Program Files\\QGIS 3.34.12\\bin\\python-qgis-ltr.bat" tests/qgis/comprobar_gpkg.py ARCHIVO.gpkg [PNG]
Escribe en la salida un JSON con, por capa: si es válida, nº de objetos, SRC, si
carga su estilo por defecto (layer_styles), tipo de renderer y nº de categorías,
título y licencias de los metadatos; y si el proyecto incrustado se abre y con qué
capas. Con PNG, además dibuja el proyecto (para mirarlo).
Lo usa tests/test_v3_tabla.py (se salta si QGIS no está instalado)."""
import json
import os
import sys

from qgis.core import (QgsApplication, QgsMapRendererParallelJob, QgsMapSettings, QgsProject,
                       QgsProviderRegistry, QgsVectorLayer)
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor

QgsApplication.setPrefixPath(os.environ.get('QGIS_PREFIX_PATH', r'C:\Program Files\QGIS 3.34.12\apps\qgis-ltr'), True)
app = QgsApplication([], False)
app.initQgis()
ruta = os.path.abspath(sys.argv[1])
png = sys.argv[2] if len(sys.argv) > 2 else None
out = {'archivo': os.path.basename(ruta), 'capas': {}}
for sub in QgsProviderRegistry.instance().providerMetadata('ogr').querySublayers(ruta):
    nombre = sub.name()
    if nombre == 'layer_styles':
        continue
    capa = QgsVectorLayer(f'{ruta}|layername={nombre}', nombre, 'ogr')
    _, ok = capa.loadDefaultStyle()
    r = capa.renderer()
    out['capas'][nombre] = {
        'valida': capa.isValid(), 'n': capa.featureCount(), 'src': capa.crs().authid(), 'estilo': ok,
        'renderer': r.type() if r else None, 'categorias': len(r.categories()) if hasattr(r, 'categories') else None,
        'titulo': capa.metadata().title(), 'licencias': capa.metadata().licenses()}
proyecto = QgsProject.instance()
leido = proyecto.read(f'geopackage:{ruta}?projectName=GeoRuta')
out['proyecto'] = {'leido': leido, 'capas': {}}
if leido:
    for capa in proyecto.mapLayers().values():
        out['proyecto']['capas'][capa.name()] = {
            'valida': capa.isValid(), 'n': capa.featureCount(),
            'renderer': capa.renderer().type() if capa.renderer() else None, 'titulo': capa.metadata().title()}
    if png:
        capas = [n.layer() for n in proyecto.layerTreeRoot().findLayers() if n.isVisible()]
        ajustes = QgsMapSettings()
        ajustes.setLayers(capas)
        ajustes.setDestinationCrs(proyecto.crs())
        ajustes.setExtent(capas[0].extent() if capas else proyecto.viewSettings().defaultViewExtent())
        ajustes.setOutputSize(QSize(1000, 800))
        ajustes.setBackgroundColor(QColor('#f2efe8'))
        trabajo = QgsMapRendererParallelJob(ajustes)
        trabajo.start()
        trabajo.waitForFinished()
        trabajo.renderedImage().save(png)
print(json.dumps(out, ensure_ascii=False))
app.exitQgis()
