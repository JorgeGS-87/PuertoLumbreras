import networkx as nx
from comparar_rutas import cargar_fuente
from routing_core import crear_grafo

for nombre, ruta in [('actual', 'static/data/Vías_PuertoLumbreras.zip'),
                     ('otra',   'DB/originales/vias.geojson')]:
    G = crear_grafo(cargar_fuente(ruta))
    comps = sorted((len(c) for c in nx.connected_components(G.to_undirected())), reverse=True)
    print(f"{nombre:7s} nodos {G.number_of_nodes():6d}  componentes {len(comps):5d}  "
          f"mayor {comps[0]:6d}  pequeñas (<10 nodos) {sum(c < 10 for c in comps):5d}")