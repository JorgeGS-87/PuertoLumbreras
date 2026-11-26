"""
ogc_bp.py
Blueprint de servicios OGC: WMS 1.3.0 (GetCapabilities, GetMap,
GetFeatureInfo) y WFS 2.0.0 (GetCapabilities, DescribeFeatureType,
GetFeature en GeoJSON o GML 3.2). Uso desde QGIS:
  WMS: http://localhost:5000/wms     WFS: http://localhost:5000/wfs
Extraído de app.py como parte de la reorganización en blueprints (paso 8/9).
"""
import io
import json
from datetime import datetime

import geopandas as gpd
import pandas as pd
from flask import Blueprint, Response, jsonify, request
from pyparsing import line
from shapely.geometry import Point, Polygon as ShapelyPolygon

import state

import re
from xml.sax.saxutils import escape as _xml_escape
from flask import current_app   # si no lo tienes ya

_TIPOS_WFS       = {'vias', 'puntos', 'portales'}
_RE_XML_NAME     = re.compile(r'^[A-Za-z_][\w.\-]*$')
_RE_XML_ILEGAL   = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]')


def _xml_txt(valor):
    """Texto seguro para contenido XML: quita caracteres ilegales y escapa & < >."""
    return _xml_escape(_RE_XML_ILEGAL.sub('', str(valor)))


def _wfs_typename(raw):
    """Devuelve 'vias' | 'puntos' | 'portales', o None si no es válido."""
    tn = (raw or 'vias').split(':')[-1].strip().lower()
    return tn if tn in _TIPOS_WFS else None


def _wms_error(msg, status=400):
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<ServiceExceptionReport version="1.3.0" xmlns="http://www.opengis.net/ogc">'
           f'<ServiceException>{_xml_txt(msg)}</ServiceException>'
           '</ServiceExceptionReport>')
    return Response(xml, mimetype='application/xml', status=status)


def _wfs_error(msg, code='NoApplicableCode', status=400):
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<ows:ExceptionReport version="2.0.0" xmlns:ows="http://www.opengis.net/ows/1.1">'
           f'<ows:Exception exceptionCode="{_xml_txt(code)}">'
           f'<ows:ExceptionText>{_xml_txt(msg)}</ows:ExceptionText>'
           '</ows:Exception></ows:ExceptionReport>')
    return Response(xml, mimetype='application/xml', status=status)

try:
    from matplotlib.figure import Figure
    _MATPLOTLIB_OK = True
except ImportError:
    _MATPLOTLIB_OK = False

ogc_bp = Blueprint('ogc_bp', __name__)


# ==================== WMS ====================

# Colores por tipo de vía (misma paleta que symbology.js)
_COLOR_VIA = {
    'motorway': '#B66963', 'motorway_link': '#B66963',
    'trunk': '#CE8B4F',    'trunk_link': '#CE8B4F',
    'primary': '#CE8B4F',  'primary_link': '#CE8B4F',
    'secondary': '#E7B92E','secondary_link': '#E7B92E',
    'tertiary': '#BDB58B', 'tertiary_link': '#BDB58B',
    'residential': '#C7C5BD', 'unclassified': '#C7C5BD',
    'service': '#C7C5BD',  'living_street': '#C7C5BD',
    'footway': '#45812B',  'pedestrian': '#45812B',
    'cycleway': '#5B75A7', 'track': '#A8987C',
    'path': '#A8987C',     'default': '#D6D6D6',
}


def _hex_to_rgb(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i+2], 16) / 255 for i in (0, 2, 4))


def _wms_capabilities_xml():
    """Genera el XML de GetCapabilities para WMS 1.3.0."""
    layers_xml = ''
    capas = []
    if state.vias_gdf is not None:
        capas.append(('vias', 'Red de Vías OSM', state.vias_gdf.total_bounds))
    if state.PuntosDinteres_dic:
        all_pts = gpd.GeoDataFrame(
            pd.concat(state.PuntosDinteres_dic.values(), ignore_index=True),
            crs='EPSG:4258'
        )
        capas.append(('puntos', 'Puntos de Interés', all_pts.total_bounds))
    if not capas:
        # bbox por defecto (municipio de Puerto Lumbreras)
        capas = [
            ('vias', 'Red de Vías OSM', [-1.88, 37.53, -1.75, 37.60]),
            ('puntos', 'Puntos de Interés', [-1.88, 37.53, -1.75, 37.60]),
            ('obstaculos', 'Obstáculos activos', [-1.88, 37.53, -1.75, 37.60]),
        ]

    for name, title, b in capas:
        layers_xml += f"""
        <Layer queryable="1" opaque="0">
          <Name>{name}</Name>
          <Title>{title}</Title>
          <CRS>EPSG:4258</CRS>
          <CRS>CRS:84</CRS>
          <EX_GeographicBoundingBox>
            <westBoundLongitude>{b[0]:.6f}</westBoundLongitude>
            <eastBoundLongitude>{b[2]:.6f}</eastBoundLongitude>
            <southBoundLatitude>{b[1]:.6f}</southBoundLatitude>
            <northBoundLatitude>{b[3]:.6f}</northBoundLatitude>
          </EX_GeographicBoundingBox>
          <BoundingBox CRS="EPSG:4258"
            minx="{b[1]:.6f}" miny="{b[0]:.6f}"
            maxx="{b[3]:.6f}" maxy="{b[2]:.6f}"/>
        </Layer>"""

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<WMS_Capabilities version="1.3.0"
  xmlns="http://www.opengis.net/wms"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.opengis.net/wms
    http://schemas.opengis.net/wms/1.3.0/capabilities_1_3_0.xsd">
  <Service>
    <Name>WMS</Name>
    <Title>GeoRuta WMS — Puerto Lumbreras</Title>
    <Abstract>Servicio WMS del sistema GeoRuta. Expone la red viaria, puntos de interés y obstáculos sísmicos del municipio de Puerto Lumbreras (Murcia).</Abstract>
    <OnlineResource xlink:href="/wms" xmlns:xlink="http://www.w3.org/1999/xlink"/>
    <ContactInformation>
      <ContactOrganization>GeoRuta — ETSIGCT</ContactOrganization>
    </ContactInformation>
    <Fees>none</Fees>
    <AccessConstraints>none</AccessConstraints>
  </Service>
  <Capability>
    <Request>
      <GetCapabilities>
        <Format>text/xml</Format>
        <DCPType><HTTP><Get><OnlineResource xlink:href="/wms" xmlns:xlink="http://www.w3.org/1999/xlink"/></Get></HTTP></DCPType>
      </GetCapabilities>
      <GetMap>
        <Format>image/png</Format>
        <DCPType><HTTP><Get><OnlineResource xlink:href="/wms" xmlns:xlink="http://www.w3.org/1999/xlink"/></Get></HTTP></DCPType>
      </GetMap>
      <GetFeatureInfo>
        <Format>text/plain</Format>
        <Format>application/json</Format>
        <DCPType><HTTP><Get><OnlineResource xlink:href="/wms" xmlns:xlink="http://www.w3.org/1999/xlink"/></Get></HTTP></DCPType>
      </GetFeatureInfo>
    </Request>
    <Exception><Format>XML</Format></Exception>
    <Layer>
      <Title>GeoRuta — Capas disponibles</Title>
      <CRS>EPSG:4258</CRS>
      <CRS>CRS:84</CRS>
      {layers_xml}
    </Layer>
  </Capability>
</WMS_Capabilities>"""


def _wms_get_map(layer_name, bbox, width, height, styles=''):
    """
    Renderiza la capa en el BBOX solicitado y devuelve bytes PNG.
    bbox = (miny, minx, maxy, maxx) en EPSG:4258 (lat/lon).
    """
    if not _MATPLOTLIB_OK:
        raise RuntimeError('matplotlib no disponible')

    miny, minx, maxy, maxx = bbox
    fig = Figure(figsize=(width / 96, height / 96), dpi=96)
    ax  = fig.add_subplot(111)
    ax.set_facecolor('#f0f0f0')
    ax.set_xlim(minx, maxx)
    ax.set_ylim(miny, maxy)
    ax.axis('off')
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)

    if layer_name == 'vias' and state.vias_gdf is not None:
        for _, row in state.vias_gdf.iterrows():
            hw = str(row.get('highway', 'default') or 'default').lower()
            color = _hex_to_rgb(_COLOR_VIA.get(hw, _COLOR_VIA['default']))
            geom = row.geometry
            lines = [geom] if geom.geom_type == 'LineString' else list(geom.geoms)
            for line in lines:
                xs = [c[0] for c in line.coords]
                ys = [c[1] for c in line.coords]
                ax.plot(xs, ys, color=color, linewidth=0.8, solid_capstyle='round')

    elif layer_name == 'puntos' and state.PuntosDinteres_dic:
        colores = ['#e74c3c', '#3498db', '#2ecc71', '#f39c12', '#9b59b6',
                   '#1abc9c', '#e67e22', '#34495e']
        for i, (nombre, gdf) in enumerate(state.PuntosDinteres_dic.items()):
            color = colores[i % len(colores)]
            pts = gdf[gdf.geometry.intersects(
                ShapelyPolygon([(minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy)])
            )]
            if not pts.empty:
                ax.scatter(pts.geometry.x, pts.geometry.y,
                           c=color, s=10, zorder=5, linewidths=0)

    elif layer_name == 'obstaculos':
        # Los obstáculos se gestionan en el cliente: capa vacía con mensaje
        ax.text((minx+maxx)/2, (miny+maxy)/2,
                'Sin obstáculos activos\n(gestión en cliente)',
                ha='center', va='center', fontsize=8, color='#555')

    buf = io.BytesIO()
    fig.savefig(buf, format='png', bbox_inches='tight', pad_inches=0)
    buf.seek(0)
    return buf.read()


def _wms_get_feature_info(layer_name, bbox, x, y, width, height):
    """Atributos del feature más cercano al píxel (x,y). bbox = (miny, minx, maxy, maxx)."""
    miny, minx, maxy, maxx = bbox
    lon = minx + (x / width)  * (maxx - minx)
    lat = maxy - (y / height) * (maxy - miny)
    punto = Point(lon, lat)
    radio = max((maxx - minx) / width * 5, 0.0002)  # ~5 píxeles

    resultados = []
    if layer_name == 'vias' and state.vias_gdf is not None:
        cerca = state.vias_gdf[state.vias_gdf.distance(punto) <= radio]
        for _, row in cerca.head(3).iterrows():
            resultados.append({k: str(v) for k, v in row.items() if k != 'geometry'})

    elif layer_name == 'puntos' and state.PuntosDinteres_dic:
        for nombre, gdf in state.PuntosDinteres_dic.items():
            cerca = gdf[gdf.distance(punto) <= radio]
            for _, row in cerca.head(2).iterrows():
                props = {k: str(v) for k, v in row.items() if k != 'geometry'}
                props['_capa'] = nombre
                resultados.append(props)

    return resultados


@ogc_bp.route('/wms')
def wms_endpoint():
    """
    Endpoint OGC WMS 1.3.0.
    Parámetros: SERVICE, REQUEST, VERSION, LAYERS, BBOX, WIDTH, HEIGHT,
                CRS/SRS, FORMAT, QUERY_LAYERS, I, J.
    """
    service  = request.args.get('SERVICE', 'WMS').upper()
    req_type = request.args.get('REQUEST', 'GetCapabilities').strip()

    if service != 'WMS':
        return _wms_error('SERVICE debe ser WMS')

    if req_type == 'GetCapabilities':
        return Response(_wms_capabilities_xml(), mimetype='text/xml; charset=utf-8')

    if req_type == 'GetMap':
        if not _MATPLOTLIB_OK:
            return _wms_error('Renderizado no disponible en el servidor', 500)
        try:
            layer  = request.args.get('LAYERS', 'vias').split(',')[0].strip().lower()
            bbox_s = request.args.get('BBOX', '')
            width  = min(max(int(request.args.get('WIDTH',  256)), 64), 2048)
            height = min(max(int(request.args.get('HEIGHT', 256)), 64), 2048)

            if not bbox_s:
                raise ValueError('BBOX requerido')
            try:
                parts = [float(v) for v in bbox_s.split(',')]
            except ValueError:
                raise ValueError('BBOX debe contener 4 valores numéricos')
            if len(parts) != 4:
                raise ValueError('BBOX debe contener 4 valores numéricos')

            try:
                png = _wms_get_map(layer, parts, width, height)
            except Exception:
                current_app.logger.exception('WMS GetMap (render)')
                return _wms_error('Error al generar el mapa', 500)
            return Response(png, mimetype='image/png')

        except ValueError as e:                  # BBOX ausente o mal formado
            return _wms_error(str(e))
        except Exception:
            current_app.logger.exception('WMS GetMap')
            return _wms_error('Error al generar el mapa', 500)

    if req_type == 'GetFeatureInfo':
        try:
            layer  = request.args.get('QUERY_LAYERS', request.args.get('LAYERS', 'vias')).split(',')[0].strip().lower()
            bbox_s = request.args.get('BBOX', '')
            width  = int(request.args.get('WIDTH',  256))
            height = int(request.args.get('HEIGHT', 256))
            i      = int(request.args.get('I', request.args.get('X', 0)))
            j      = int(request.args.get('J', request.args.get('Y', 0)))
            fmt    = request.args.get('INFO_FORMAT', 'application/json').lower()

            parts = [float(v) for v in bbox_s.split(',')]
            resultados = _wms_get_feature_info(layer, parts, i, j, width, height)

            if 'json' in fmt:
                return jsonify({'features': resultados, 'layer': layer})
            lines = [f'Layer: {layer}', f'Features: {len(resultados)}']
            for r in resultados:
                lines.append('---')
                for k, v in r.items():
                    lines.append(f'{k}: {v}')
            return Response('\n'.join(lines), mimetype='text/plain; charset=utf-8')

        except Exception:
            current_app.logger.exception('WMS GetFeatureInfo')
            return Response('Petición GetFeatureInfo no válida', mimetype='text/plain', status=400)

    return _wms_error(f'REQUEST no soportado: {req_type}')


# ==================== WFS ====================

def _wfs_capabilities_xml():
    """Genera el XML de GetCapabilities para WFS 2.0.0."""
    feature_types = ''
    tipos = []
    if state.vias_gdf is not None:
        b = state.vias_gdf.total_bounds
        tipos.append(('georuta:vias', 'Red de Vías OSM',
                      f'{b[1]:.6f} {b[0]:.6f}', f'{b[3]:.6f} {b[2]:.6f}'))
    if state.PuntosDinteres_dic:
        all_pts = gpd.GeoDataFrame(
            pd.concat(state.PuntosDinteres_dic.values(), ignore_index=True), crs='EPSG:4258')
        b = all_pts.total_bounds
        tipos.append(('georuta:puntos', 'Puntos de Interés',
                      f'{b[1]:.6f} {b[0]:.6f}', f'{b[3]:.6f} {b[2]:.6f}'))
    if state.portales_gdf is not None:
        b = state.portales_gdf.total_bounds
        tipos.append(('georuta:portales', 'Numeración Postal',
                      f'{b[1]:.6f} {b[0]:.6f}', f'{b[3]:.6f} {b[2]:.6f}'))
    if not tipos:
        tipos = [('georuta:vias', 'Red de Vías OSM', '37.53 -1.88', '37.60 -1.75')]

    for ft_name, ft_title, ll, ur in tipos:
        feature_types += f"""
    <FeatureType>
      <Name>{ft_name}</Name>
      <Title>{ft_title}</Title>
      <DefaultCRS>urn:ogc:def:crs:EPSG::4258</DefaultCRS>
      <OtherCRS>urn:ogc:def:crs:EPSG::4326</OtherCRS>
      <ows:WGS84BoundingBox>
        <ows:LowerCorner>{ll}</ows:LowerCorner>
        <ows:UpperCorner>{ur}</ows:UpperCorner>
      </ows:WGS84BoundingBox>
      <OutputFormats>
        <Format>application/json</Format>
        <Format>text/xml; subtype=gml/3.2</Format>
      </OutputFormats>
    </FeatureType>"""

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<wfs:WFS_Capabilities version="2.0.0"
  xmlns:wfs="http://www.opengis.net/wfs/2.0"
  xmlns:ows="http://www.opengis.net/ows/1.1"
  xmlns:ogc="http://www.opengis.net/ogc"
  xmlns:gml="http://www.opengis.net/gml/3.2"
  xmlns:xlink="http://www.w3.org/1999/xlink"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.opengis.net/wfs/2.0
    http://schemas.opengis.net/wfs/2.0/wfs.xsd">
  <ows:ServiceIdentification>
    <ows:Title>GeoRuta WFS — Puerto Lumbreras</ows:Title>
    <ows:Abstract>Servicio WFS del sistema GeoRuta. Expone la red viaria, puntos de interés y numeración postal del municipio de Puerto Lumbreras (Murcia).</ows:Abstract>
    <ows:ServiceType>WFS</ows:ServiceType>
    <ows:ServiceTypeVersion>2.0.0</ows:ServiceTypeVersion>
    <ows:Fees>none</ows:Fees>
    <ows:AccessConstraints>none</ows:AccessConstraints>
  </ows:ServiceIdentification>
  <ows:ServiceProvider>
    <ows:ProviderName>GeoRuta — ETSIGCT</ows:ProviderName>
  </ows:ServiceProvider>
  <ows:OperationsMetadata>
    <ows:Operation name="GetCapabilities">
      <ows:DCP><ows:HTTP><ows:Get xlink:href="/wfs"/></ows:HTTP></ows:DCP>
    </ows:Operation>
    <ows:Operation name="DescribeFeatureType">
      <ows:DCP><ows:HTTP><ows:Get xlink:href="/wfs"/></ows:HTTP></ows:DCP>
    </ows:Operation>
    <ows:Operation name="GetFeature">
      <ows:DCP><ows:HTTP><ows:Get xlink:href="/wfs"/></ows:HTTP></ows:DCP>
      <ows:Parameter name="outputFormat">
        <ows:AllowedValues>
          <ows:Value>application/json</ows:Value>
          <ows:Value>text/xml; subtype=gml/3.2</ows:Value>
        </ows:AllowedValues>
      </ows:Parameter>
    </ows:Operation>
  </ows:OperationsMetadata>
  <FeatureTypeList>
    {feature_types}
  </FeatureTypeList>
</wfs:WFS_Capabilities>"""


def _wfs_describe_feature_type(typename):
    """Genera el esquema XSD de atributos para el FeatureType indicado."""
    tn = typename.split(':')[-1].lower() if typename else 'vias'
    gdf = None
    geom_type = 'gml:LineStringPropertyType'
    if tn == 'vias' and state.vias_gdf is not None:
        gdf = state.vias_gdf
    elif tn == 'puntos' and state.PuntosDinteres_dic:
        gdf = gpd.GeoDataFrame(
            pd.concat(state.PuntosDinteres_dic.values(), ignore_index=True), crs='EPSG:4258')
        geom_type = 'gml:PointPropertyType'
    elif tn == 'portales' and state.portales_gdf is not None:
        gdf = state.portales_gdf
        geom_type = 'gml:PointPropertyType'

    elements = f'<xs:element name="geometry" type="{geom_type}" minOccurs="0"/>\n'
    if gdf is not None:
        for col in gdf.columns:
            if col == 'geometry'or not _RE_XML_NAME.match(str(col)):
                continue
            dtype = str(gdf[col].dtype)
            xs_type = 'xs:integer' if 'int' in dtype else \
                      'xs:decimal' if 'float' in dtype else 'xs:string'
            elements += f'        <xs:element name="{col}" type="{xs_type}" minOccurs="0" nillable="true"/>\n'

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<xs:schema
  targetNamespace="http://georuta.local"
  xmlns:georuta="http://georuta.local"
  xmlns:gml="http://www.opengis.net/gml/3.2"
  xmlns:xs="http://www.w3.org/2001/XMLSchema"
  elementFormDefault="qualified" version="1.0">
  <xs:import namespace="http://www.opengis.net/gml/3.2"
    schemaLocation="http://schemas.opengis.net/gml/3.2.1/gml.xsd"/>
  <xs:element name="{tn}" type="georuta:{tn}Type" substitutionGroup="gml:AbstractFeature"/>
  <xs:complexType name="{tn}Type">
    <xs:complexContent>
      <xs:extension base="gml:AbstractFeatureType">
        <xs:sequence>
        {elements}
        </xs:sequence>
      </xs:extension>
    </xs:complexContent>
  </xs:complexType>
</xs:schema>"""


def _wfs_get_feature_geojson(typename, bbox_str=None, count=None, property_names=None):
    """FeatureCollection GeoJSON de la capa indicada, filtrable por BBOX y COUNT."""
    tn = typename.split(':')[-1].lower() if typename else 'vias'

    if tn == 'vias':
        gdf = state.vias_gdf
    elif tn == 'puntos':
        gdf = (gpd.GeoDataFrame(pd.concat(state.PuntosDinteres_dic.values(), ignore_index=True),
                                crs='EPSG:4258')
               if state.PuntosDinteres_dic else None)
    elif tn == 'portales':
        gdf = state.portales_gdf
    else:
        gdf = None

    if gdf is None:
        return {'type': 'FeatureCollection', 'features': [],
                'totalFeatures': 0, 'numberMatched': 0, 'numberReturned': 0}

    gdf = gdf.copy()

    # Filtro BBOX (minx,miny,maxx,maxy[,CRS] — CRS ignorado, se asume 4258)
    if bbox_str:
        try:
            p = bbox_str.split(',')
            from shapely.geometry import box as shp_box
            gdf = gdf[gdf.intersects(shp_box(float(p[0]), float(p[1]), float(p[2]), float(p[3])))].copy()
        except Exception:
            pass

    total = len(gdf)
    if count:
        try:
            gdf = gdf.head(int(count))
        except Exception:
            pass

    if property_names:
        cols = [c.strip() for c in property_names.split(',') if c.strip() in gdf.columns]
        cols.append('geometry')
        gdf = gdf[cols]

    for col in gdf.columns:
        if col != 'geometry':
            try:
                gdf[col] = gdf[col].astype(str)
            except Exception:
                pass

    data = json.loads(gdf.to_json())
    data['totalFeatures']  = total
    data['numberMatched']  = total
    data['numberReturned'] = len(gdf)
    data['timeStamp']      = datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ')
    data['crs'] = {'type': 'name', 'properties': {'name': 'EPSG:4258'}}
    return data


def _wfs_get_feature_gml(typename, bbox_str=None, count=None):
    """Respuesta GML 3.2 mínima (máx. 50 features por rendimiento)."""
    data = _wfs_get_feature_geojson(typename, bbox_str, count)
    tn = typename.split(':')[-1].lower() if typename else 'vias'
    members = ''
    for feat in data.get('features', [])[:50]:
        props = feat.get('properties', {})
        geom  = feat.get('geometry', {})
        prop_xml = ''.join(
            f'<georuta:{k}>{_xml_txt(v)}</georuta:{k}>'
            for k, v in (props or {}).items()
            if v and v != 'None' and _RE_XML_NAME.match(str(k))
        )
        geom_xml = ''
        if geom.get('type') == 'Point':
            c = geom['coordinates']
            geom_xml = f'<gml:Point srsName="EPSG:4258"><gml:pos>{c[1]} {c[0]}</gml:pos></gml:Point>'
        elif geom.get('type') == 'LineString':
            coords = ' '.join(f'{c[1]} {c[0]}' for c in geom['coordinates'])
            geom_xml = f'<gml:LineString srsName="EPSG:4258"><gml:posList>{coords}</gml:posList></gml:LineString>'

        members += f"""
  <wfs:member>
    <georuta:{tn} gml:id="{tn}.{_xml_txt(feat.get('id', '0'))}">
      {geom_xml}
      {prop_xml}
    </georuta:{tn}>
  </wfs:member>"""

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<wfs:FeatureCollection
  xmlns:wfs="http://www.opengis.net/wfs/2.0"
  xmlns:gml="http://www.opengis.net/gml/3.2"
  xmlns:georuta="http://georuta.local"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  numberMatched="{data['numberMatched']}"
  numberReturned="{data['numberReturned']}"
  timeStamp="{data.get('timeStamp','')}">
  {members}
</wfs:FeatureCollection>"""


@ogc_bp.route('/wfs')
def wfs_endpoint():
    """
    Endpoint OGC WFS 2.0.0.
    Parámetros: SERVICE, REQUEST, VERSION, TYPENAME/TYPENAMES,
                BBOX, COUNT/MAXFEATURES, PROPERTYNAME, outputFormat.
    """
    service  = request.args.get('SERVICE', 'WFS').upper()
    req_type = request.args.get('REQUEST', 'GetCapabilities').strip()

    if service != 'WFS':
        return _wfs_error('SERVICE debe ser WFS', 'InvalidParameterValue')

    if req_type == 'GetCapabilities':
        return Response(_wfs_capabilities_xml(), mimetype='text/xml; charset=utf-8')

    if req_type == 'DescribeFeatureType':
        tn = _wfs_typename(request.args.get('TYPENAME', request.args.get('TYPENAMES')))
        if tn is None:
            return _wfs_error('TYPENAME no válido', 'InvalidParameterValue')
        return Response(_wfs_describe_feature_type(tn),
                        mimetype='text/xml; charset=utf-8')

    if req_type == 'GetFeature':
        tn = _wfs_typename(request.args.get('TYPENAME', request.args.get('TYPENAMES')))
        if tn is None:
            return _wfs_error('TYPENAME no válido', 'InvalidParameterValue')

        bbox_str   = request.args.get('BBOX')
        count      = request.args.get('COUNT', request.args.get('MAXFEATURES'))
        prop_names = request.args.get('PROPERTYNAME')
        out_fmt    = request.args.get('outputFormat',
                     request.args.get('OUTPUTFORMAT', 'application/json')).lower()

        try:
            if 'json' in out_fmt:
                data = _wfs_get_feature_geojson(tn, bbox_str, count, prop_names)
                return Response(json.dumps(data, ensure_ascii=False),
                                mimetype='application/json; charset=utf-8')
            gml = _wfs_get_feature_gml(tn, bbox_str, count)
            return Response(gml, mimetype='text/xml; subtype=gml/3.2; charset=utf-8')
        except Exception:
            current_app.logger.exception('WFS GetFeature')
            return _wfs_error('Error al generar la respuesta', status=500)

    return _wfs_error(f'REQUEST no soportado: {req_type}', 'OperationNotSupported')