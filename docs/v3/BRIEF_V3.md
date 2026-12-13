# GeoRuta v3 — Encargo de implementación (para Claude Code)

Fuente de diseño: maqueta en `docs/v3/maqueta/*.dc.html` (HTML estático con una clase `Component` al final que
describe estados e interacciones). Úsala como referencia visual y de comportamiento: NO la copies tal cual
(su formato `<x-dc>`, `{{ }}`, `sc-if`, `sc-for` es de la herramienta de diseño). Reimplementa en
Jinja + HTML + CSS + JS (Leaflet) del proyecto.

Logotipos ya procesados para fondo oscuro: `static/img/oficiales/v3/` (upm_oscuro, etsitgc_oscuro,
twiner_oscuro, miciu_ue_aei_oscuro). Originales en `static/img/oficiales/`.

**Lo que la maqueta no define se resuelve como en v1** (misma funcionalidad, nuevo aspecto):
popups de obstáculos al hacer clic, moverlos, cambiar su nivel, borrarlos; popups de POIs y eventos;
edición de eventos; tabla de atributos actual; etc. Ante la duda, mira cómo lo hace v1 y conserva su lógica.

## Reglas generales

- No tocar `/`, `/v2.0`, `/v2.1` ni sus plantillas. v3 vive en plantillas y estáticos propios
  (`templates/v3/`, `static/v3/`). Reutiliza los módulos JS existentes cuando sirvan
  (route-manager, poi-manager, obstáculos, eventos, symbology…) mediante adaptadores; si necesitas cambiar
  un módulo compartido, hazlo con guardas para no romper v1/v2.
- Cambios mínimos y quirúrgicos en backend. Nuevos endpoints solo si hacen falta.
- Control de acceso por rol (invitado / registrado / admin) **en páginas y en API** (decorador en servidor;
  ocultar en cliente no basta).
- Tests: `.venv` + pytest; los 35 actuales deben seguir pasando; añade tests de lo nuevo.
- Un commit por fase, mensaje con prefijo `[V3]`. No commitear `.env`, `logs/`, `DB/`, `comparacion/`,
  `backups/`, `georuta.db`. Sin secretos en logs. El push lo hace Yerma.
- Al acabar cada fase, añade una entrada a `docs/REGISTRO_PROYECTO.txt` (append, UTF-8; en PowerShell
  nunca `echo >>`).
- Escritorio solamente (móvil aparcado).
- Paleta: cabecera `#121417`; acento azul `#2563eb` (normal), naranja `#c2410c` (modo obstáculos /
  capa compartida), verde `#15803d` (modo eventos), rojo `#b91c1c` (emergencia), índigo `#4f46e5`
  (crear cuenta). La banda de 4 px bajo la cabecera y los elementos activos cambian con el modo.

## Fase 0 — Rutas y esqueleto

- `paginas_bp.py`: `/v3` (Escritorio), `/acceso`, `/tabla` (acepta `?capa=…&filtro=…`),
  `/usuarios` (solo admin; si no, 403 o redirección a `/acceso`). `/v3?capa=…&sel=…` abre el mapa con
  esa capa y selección.
- Plantilla base v3 con cabecera común y carga de CSS/JS de `static/v3/`.

## Fase 1 — Escritorio: estructura (Main.dc.html)

- Cabecera: marca, estado En línea / Tiempo real, botón de cuenta.
- Menú de cuenta: sin sesión → Iniciar sesión / Crear cuenta; con sesión → Mi cuenta, Administrar
  usuarios (admin), Cerrar sesión.
- **Acceso desde Escritorio**: recuadro modal sobre el mapa (no cambia de página, la ruta se mantiene).
  Pestañas segmentadas Iniciar sesión (azul) / Crear cuenta (índigo); el botón principal toma el color
  de la pestaña; "Seguir como invitado" como enlace gris subrayado. Usa `/api/auth/entrar`,
  `/api/auth/registrar` (contraseña ≥ 6), `/api/auth/me`, `/api/auth/salir`. Errores del servidor
  mostrados en el propio recuadro. Aviso breve al entrar/salir.
- Barra lateral (rail): ☰ menú, "Preguntar a GeoRuta" (deshabilitado con "Próximamente" hasta decidir
  el modelo con el tutor), Capas, Momento, Historial; abajo Ayuda y "App pronto" (deshabilitado).
  Menú desplegable con "Mostrar barra lateral" y secciones (Datos, Acciones, Administración solo admin,
  Ayuda). Sin Tutorial ni Rol en el desplegable.
- Buscador flotante siempre visible + botón "Cómo llegar" + chips de filtro (Centros de salud, Colegios,
  Farmacias, Obstáculos, Eventos).
- Arriba a la derecha: Home y capa compartida (botón que queda iluminado en naranja). Zoom.
- Abajo a la izquierda: miniatura de mapa base → rejilla de los 8 mapas base actuales.

## Fase 2 — Cómo llegar (estilo Google Maps)

- Modos: Turismo, Camión, A pie. Emergencia es un interruptor combinable con Turismo y Camión (oculto con
  A pie). "Opciones" de emergencia solo visibles con Emergencia activa (velocidad, giros, sentido, como
  hoy). **La petición debe enviar vehículo y emergencia por separado** (hoy se manda
  `vehiculo: 'emergencia'` y se pierde coche/camión): adapta `rutas_bp.py` para aceptar ambos sin romper
  el formato antiguo.
- A pie: sin restricciones de sentido, velocidad peatonal (~5 km/h). Implementar en el grafo de rutas.
- Origen/destino con intercambio; Salir ahora / Salir a las / Llegar a las con hora y fecha.
- Recalcular automáticamente al cambiar cualquier parámetro.
- Hasta 2 alternativas con chips (Más rápida, nº obstáculos, nº eventos).
- Vista Detalles: incidencias (obstáculos, eventos, tramos cortados) con su penalización y total, más
  indicaciones paso a paso. Los datos de incidencias y penalización los devuelve el servidor.
- Compartir: copiar enlace (con parámetros o/d/v/emergencia), QR generado en cliente; "Enviar a un
  dispositivo" vía websockets a otras sesiones del mismo usuario (si es costoso, dejar en fase posterior y
  marcarlo en el registro).

## Fase 3 — Obstáculos y eventos

- Modo Obstáculos (acento naranja, banner, sin marco en el mapa): clic → tarjeta "Nueva barrera" con ID y 3
  niveles (Amarillo/Naranja/Rojo como `NIVELES_OBS`). Panel flotante "Mis obstáculos" o "Capa compartida".
  **Lo privado y la capa compartida no se mezclan.**
- Popups, mover, cambiar nivel y borrar: como en v1.
- Modo Eventos (acento verde): vértices por clic, cierre con clic derecho o "Cerrar zona", formulario Nuevo
  evento (nombre, fecha, hora, duración, nivel), lista. Popups y edición como en v1.

## Fase 4 — Paneles

- Capas (incluye leyenda de vías y categorías con horarios), Momento (con botón "Ahora"), Historial
  (con nombres de calles), Ayuda (Documentación, Contacto, Créditos). En Créditos, la leyenda AEI:
  "Proyecto PID2023-149468NB-I00 financiado por MICIU/AEI/10.13039/501100011033 y por FEDER, UE",
  con los logotipos.

## Fase 5 — /acceso y /usuarios

- `/acceso` (Acceso.dc.html): mitad izquierda oscura con muro inclinado de logotipos (v3/) y capa
  uniforme `rgba(18,20,23,.42)`; derecha, pestañas Iniciar sesión / Crear cuenta y "Entrar como
  invitado". Mismos colores que el modal de Escritorio.
- `/usuarios` (Usuarios.dc.html): estadísticas, búsqueda, filtros rol/estado, tabla con punto de
  conexión, panel lateral de edición/alta. Usa `/api/admin/usuarios*`.

## Fase 6 — /tabla (Tablas.dc.html, un QGIS reducido)

- 6a: barra de menús y herramientas tipo QGIS, panel de capas, mapa enlazado con la tabla (selección en
  amarillo), tabla acoplada, selección por expresión y por localización (un solo flujo de selección, sin
  buscador duplicado), filtro inferior, Llevar al mapa, Compartir (enlaces), Exportar con alcance
  Todo/Filtrado/Selección: GeoPackage con `layer_styles` y metadatos (para abrir en QGIS con estilo),
  GeoJSON, Shapefile zip, KML, CSV. Invitado y registrado: solo lectura.
- 6b (admin): importar GeoPackage / Shapefile zip / GeoJSON / KML-KMZ / CSV XY / QML, reproyectar a
  EPSG:4258; edición; Procesos (Buffer, Recortar, Intersección, Diferencia, Disolver, Combinar capas,
  Nueva capa vacía, Reproyectar) que generan capas nuevas. En servidor con GeoPandas.

## Fase 7 — Tutorial (Tutorial.dc.html)

- Capítulos (Primeros pasos, Cómo llegar, Obstáculos y eventos, Momento, Preguntar a GeoRuta,
  Tablas y administración solo admin), foco con recorte, progreso, Anterior/Siguiente/Salir, "Hazlo tú".
- Pasos apuntan a atributos estables `data-tour="…"`, nunca a clases o posiciones.
- Test automático que recorre todos los pasos y comprueba que cada selector existe y es visible.
- Al salir o terminar, el estado queda exactamente como estaba (sin simulación de Momento activa, sin
  rutas ni búsquedas residuales) y el tutorial se cierra. Errores de v1 a evitar: no se cerraba en el
  último paso y los popovers quedaban tapados por el panel izquierdo.

## Pendiente fuera de este encargo

- Preguntar a GeoRuta (LLM): a decidir con el tutor (modelo local u API).
- 50 componentes desconectados en vías; `window._modoEvento` nunca asignado; CRS de WMS; límite de
  intentos de login; cuenta UPM y quitar admin/admin1234.
