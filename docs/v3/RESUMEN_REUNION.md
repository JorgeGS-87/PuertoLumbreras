# GeoRuta v3: resumen para la reunión (14/12/2026)

## Qué es la v3

Es una versión nueva de la interfaz de GeoRuta (el calculador de rutas de Puerto Lumbreras). Se abre en **/v3** y convive con la v1 (**/**) y la v2 (**/v2.0**, **/v2.1**), que no se han tocado. Usa el mismo servidor y el mismo cálculo de rutas. Añade un diseño nuevo, cuentas con roles (invitado, registrado y administrador) y una página de datos que funciona como un QGIS reducido.

## Qué se ha hecho, fase a fase

| Fase | Commit | En una línea |
|---|---|---|
| 0-1 | `a23cfb5` | Páginas /v3, /acceso, /tabla y /usuarios con permisos por rol; escritorio y menú de cuenta. |
| Datos | `ccb2ed7` | Centros de salud oficiales añadidos y textos de los puntos de interés con la codificación arreglada. |
| 2 | `d368f13` | «Cómo llegar»: coche, camión y a pie, emergencia, rutas alternativas y detalle del tiempo. |
| 3 | `f5218b8` | Obstáculos (propios y compartidos en tiempo real) y eventos con horario. |
| 4 | `6686470` | Capas del mapa, «Momento» (horas punta con calendario), historial y ayuda. |
| 5 | `283db97` | Acceso (entrar, crear cuenta, invitado) y gestión de usuarios para el administrador. |
| 6a | `683aaae` | Tabla de datos: consultar, seleccionar, filtrar y exportar (también como proyecto de QGIS). |
| 6b | `c0d00b3` | Tabla: editar vías y puntos (con copias y deshacer), importar capas y geoprocesos. |

## En números

- **Tests automáticos:** de 35 a **376**, todos en verde. Además, cada fase se ha probado en un navegador automatizado (Playwright), con 0 errores.
- **Páginas nuevas:** 4 (/v3, /acceso, /tabla, /usuarios).
- **Fallos de la v1 encontrados y corregidos en la v3** (la v1 se deja como estaba, como referencia):
  - Un evento activo en cualquier calle alargaba el tiempo de **todas** las rutas. Ahora solo cuentan los tramos que pasan por el evento.
  - El historial guardaba las coordenadas como si fueran nombres de lugar.
  - Con emergencia, el historial perdía si el vehículo era coche o camión.
  - «Momento» no tenía en cuenta el calendario (por ejemplo, colegios con clase en festivos).
  - Permisos de administrador saltables: escribiendo el mismo identificador en mayúsculas, un admin podía borrarse o quitarse el rol a sí mismo.
  - Al borrar una cuenta, una cuenta nueva con el mismo nombre heredaba su historial.
  - El mapa base CARTO sale con la marca de agua «API KEY REQUIRED». En /v3 se ha cambiado por el mapa base del IGN; en la v1 sigue igual.

## Qué queda

- **Fase 7: Tutorial** propio de la v3 (ahora abre el de la v1).
- **«Preguntar a GeoRuta»:** un asistente que responde en lenguaje natural (necesita la decisión a).
- **Móvil:** adaptar la v3 a pantallas pequeñas.
- **Pendientes del registro:** acelerar el cálculo de rutas (cada ruta copia el grafo, unos 0,3 s), precargar el tráfico real al arrancar, «Enviar a un dispositivo», imprimir o exportar a PDF.

## Decisiones para el tutor

a) **«Preguntar a GeoRuta»:** ¿un modelo local (Ollama, en la tarjeta gráfica del PC: gratis y sin enviar datos fuera, pero más lento y limitado) o una API externa (mejor calidad, pero con coste y los datos salen del equipo)?

b) **Camión:** hoy la penalización por anchura de calle suma más de 20 minutos en un trayecto de 8 km (unos 17 km/h de media). ¿Es razonable o hay que suavizarla?

c) **Página principal:** ¿la dirección **/** debe pasar a ser la v3, dejando la v1 en otra dirección?

d) **Centros de salud:** el Consultorio de El Esparragal (C/ Río Duero s/n) está sin ubicar, y la lista de centros hay que contrastarla a mano con MurciaSalud. ¿Quién lo revisa y con qué fuente?

## Cómo enseñarlo en 5 minutos

1. **/v3 (2 min):**
   - Entrar como invitado y abrir «Cómo llegar».
   - Pinchar el origen y el destino en el mapa: salen la ruta y sus alternativas.
   - Activar **emergencia**: cambia el tiempo y se ve en Detalles.
   - Poner un **obstáculo** en la calle de la ruta: la ruta se desvía al momento.
   - Abrir **Momento** y elegir una hora punta (entrada a los colegios): el tiempo de la ruta se recalcula para esa hora.
2. **/tabla (2 min):**
   - Con la capa Vías, seleccionar con una expresión (`"highway" = 'primary'`): se marcan a la vez en el mapa y en la tabla.
   - Exportar → Proyecto para QGIS, con un nombre propio, y abrir el archivo en QGIS: salen las capas con sus estilos.
   - Si da tiempo: entrar como administrador, editar el nombre de una calle y deshacerlo.
3. **/usuarios (1 min):**
   - Como administrador: estadísticas, quién está en línea, cambiar el rol de una cuenta.
   - Enseñar que no deja quitarse el rol a uno mismo.
