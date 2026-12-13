================================================
  VISUALIZADOR GIS - PUERTO LUMBRERAS
================================================

REQUISITOS
----------
- Python 3.10 o superior
- Windows 10/11
- MongoDB Community 6.0 o superior (instalado y en ejecucion)


INSTALACIÓN (solo la primera vez)
----------------------------------
1. Copia la carpeta completa del proyecto:

   PuertoLumbreras_Server/
   ├── app.py
   ├── requirements.txt
   ├── setup.bat
   ├── start_server.bat
   ├── stop_server.bat
   ├── README.txt
   ├── .env                    <- se crea automáticamente en el primer setup.bat
   ├── templates/
   │   └── index.html
   └── static/
       ├── css/
       │   └── leaflet.css     <- descargado por setup.bat
       ├── js/
       │   └── vendor/         <- descargado por setup.bat
       └── data/               <- se crea automáticamente

2. Asegúrate de que MongoDB está en ejecución ANTES de ejecutar setup.bat
   Puedes iniciarlo con:  net start MongoDB
   O desde el Administrador de servicios de Windows.

3. Ejecuta setup.bat

   El instalador ahora comprueba automáticamente tu versión de Python:

   - Si tienes Python 3.10 o 3.11 instalado, los usa directamente.
   - Si NO tienes Python instalado, o solo tienes una versión
     incompatible (por ejemplo 3.9, 3.12 o 3.13), te avisará y te
     preguntará si quieres que instale automáticamente Python 3.11.9
     (instalación solo para tu usuario, sin necesidad de permisos de
     administrador). Si aceptas, lo descarga e instala sin más pasos
     manuales.
   - Si prefieres instalarlo tú mismo, descárgalo de
     https://www.python.org/downloads/ (versión 3.10 o 3.11) marcando
     la casilla "Add python.exe to PATH" durante la instalación, y
     vuelve a ejecutar setup.bat.

   ¿Por qué solo 3.10/3.11? Las versiones de numpy, shapely y
   geopandas que usa este proyecto no publican paquetes precompilados
   para Windows fuera de ese rango. Con otra versión de Python, pip
   intenta compilarlos desde el código fuente y falla si no tienes un
   compilador C instalado (error típico: "Failed to build numpy" o
   "Cannot import 'setuptools.build_meta'").

   Una vez la versión de Python es correcta, setup.bat:
   - Crea el entorno virtual Python (venv)
   - Instala todas las dependencias de requirements.txt
   - Genera el archivo .env con una clave de sesión segura (si no existe)
   - Descarga las librerías JS a static/js/vendor/
   - Verifica que MongoDB responde en localhost:27017


ARCHIVO .env
-------------
setup.bat genera automáticamente un archivo .env en la raíz del
proyecto con esta estructura:

   FLASK_SECRET_KEY=<clave aleatoria generada automáticamente>
   FLASK_DEBUG=false
   FLASK_HOST=127.0.0.1
   FLASK_PORT=5000

Este archivo NO debe subirse a ningún repositorio compartido — contiene
la clave que protege las sesiones de los usuarios. Si necesitas exponer
el servidor en la red local (por ejemplo, para que otros dispositivos
del edificio accedan), cambia FLASK_HOST a 0.0.0.0 en este archivo.

Si alguna vez pierdes o regeneras FLASK_SECRET_KEY, todos los usuarios
con sesión activa en ese momento se desconectarán una vez — es un
efecto secundario esperado, no un error.


MONGODB — BASE DE DATOS DE USUARIOS
-------------------------------------
La aplicacion usa MongoDB para gestionar los usuarios del sistema.
La base de datos se llama "georuta" y la coleccion "usuarios".

Al arrancar el servidor con la coleccion de usuarios vacia se crea una
cuenta administradora. Define en el .env:
   ADMIN_INITIAL_USERNAME   (por defecto: admin)
   ADMIN_INITIAL_EMAIL      (por defecto: admin@georuta.local)
   ADMIN_INITIAL_PASSWORD   (minimo 8 caracteres)
Si no defines la contrasena, se genera una aleatoria que se muestra UNA
sola vez en la consola del servidor (no se guarda en los logs).
En instalaciones antiguas la cuenta admin puede conservar la contrasena
anterior: el servidor lo avisa en cada arranque con un mensaje CRITICAL.

Las contraseñas se almacenan siempre hasheadas con bcrypt.
Nadie, ni el administrador, puede ver las contraseñas en texto plano.

Si MongoDB no esta en ejecucion el servidor arrancara con un aviso
pero el sistema de usuarios no funcionara.


MODO OFFLINE
-------------
La aplicacion detecta automaticamente si hay conexion a internet:
- CON red:    carga el mapa de fondo OSM/PNOA normalmente
- SIN red:    activa fondo gris neutro; las capas vectoriales (vias,
              puntos, rutas, obstaculos) se ven con total normalidad

Las librerias JS (Leaflet, proj4, Chart.js, jsPDF) siempre se cargan
desde local, por lo que la logica de la aplicacion nunca necesita red.


INICIAR EL SERVIDOR
--------------------
1. Asegurate de que MongoDB esta en ejecucion (net start MongoDB)
2. Ejecuta start_server.bat
3. Abre el navegador en: http://localhost:5000


DETENER EL SERVIDOR
--------------------
Ejecuta stop_server.bat
  — o —
Pulsa Ctrl+C en la ventana del servidor


USO DE LA APLICACIÓN
---------------------
1. CARGAR CAPAS
   - Panel izquierdo -> pestana "Capas"
   - Boton "Cargar Vias" -> selecciona un archivo .geojson o .zip (shapefile)
   - Boton "Cargar Puntos" -> igual para puntos de interes

2. TABLA DE ATRIBUTOS
   - Pulsa el boton junto a cada capa para abrir la tabla
   - Consultas SQL: WHERE highway = 'residential' | WHERE lanes > 2 | LIMIT 50
   - Boton Editar: anadir columnas, eliminar columnas, editar valores

3. CALCULAR RUTAS
   - Pulsa el boton en el mapa para activar el modo rutas
   - Se abrira el panel de configuracion de atributos:
       · Velocidad maxima  -> columna numerica (km/h)
       · N de carriles     -> columna numerica
       · Tipo de via       -> columna de texto (opcional)
   - Haz clic en el mapa para marcar ORIGEN y DESTINO
   - La ruta optima se dibujara en azul

4. OBSTACULOS
   - Con el modo rutas activo, activa "Crear Obstaculo"
   - Haz clic en el mapa para bloquear zonas
   - La ruta los evitara automaticamente

5. GESTION DE USUARIOS (solo admin)
   - Accede desde el icono de usuario -> "Administrar usuarios"
   - Desde ahi puedes ver, crear, editar permisos y eliminar usuarios
   - Las contrasenas nunca se muestran en texto plano


NOTAS
------
- Los archivos GeoJSON cargados se guardan temporalmente en static/data/
- Si cambias la capa de vias, vuelve a configurar los atributos de ruta
- La base de datos MongoDB se llama "georuta" (coleccion: "usuarios")
- Para hacer copia de seguridad de usuarios: mongodump --db georuta

FUENTES DE DATOS Y ATRIBUCIONES
-------------------------------
- Vias y centros sanitarios de OpenStreetMap:
  (c) OpenStreetMap contributors, licencia ODbL (https://www.openstreetmap.org/copyright)
- Posicion de los consultorios de Almendricos y La Campana (catalogo de centros
  sanitarios): CartoCiudad (c) Instituto Geografico Nacional (IGN), CC BY 4.0
- Ortofoto PNOA: (c) Instituto Geografico Nacional (IGN), CC BY 4.0
- Scripts que generan o corrigen datos de POI: scripts/anadir_centros_salud.py y
  scripts/arreglar_codificacion.py
