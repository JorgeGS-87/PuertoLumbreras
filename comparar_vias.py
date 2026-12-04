import json, collections, geopandas as gpd
from utils_geo import EPSG4258

nuevo = json.load(open('DB/originales/vias.geojson', encoding='utf-8'))['features']
actual = EPSG4258('static/data/Vías_PuertoLumbreras.zip')

def resumen(nombre, props_list, n):
    c = collections.Counter
    print(f"\n== {nombre} ({n} elementos) ==")
    for campo in ('highway', 'maxspeed', 'lanes', 'oneway'):
        vals = [p.get(campo) for p in props_list]
        con = sum(v not in (None, '', 'nan') for v in vals)
        print(f"  {campo:10s} con valor: {con:5d} ({con/n*100:5.1f}%)  top: {c(vals).most_common(4)}")

resumen('OSM (DB/originales)', [f['properties'] for f in nuevo], len(nuevo))
resumen('Capa actual', actual.drop(columns='geometry').to_dict('records'), len(actual))

tam = lambda g: sum(g.geom_type == 'LineString' and 1 or 0 for g in [g])
print("\nLongitud total (km), aprox:")
print("  OSM   :", round(sum(
    sum(((a[0]-b[0])**2 + (a[1]-b[1])**2)**0.5 for a, b in zip(f['geometry']['coordinates'], f['geometry']['coordinates'][1:]))
    for f in nuevo) * 111, 1))
print("  actual:", round(actual.to_crs('EPSG:25830').length.sum()/1000, 1))