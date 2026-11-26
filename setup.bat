@echo off
setlocal enabledelayedexpansion
echo ================================================
echo   INSTALACION - SERVIDOR GIS PUERTO LUMBRERAS
echo ================================================
echo.

REM ── [1/7] Python: version compatible (3.10 u 3.11) ─────────────────────────
REM numpy, shapely y geopandas fijados en requirements.txt solo publican
REM wheels precompilados de Windows para Python 3.10 y 3.11. Con otra
REM version, pip intenta compilar desde el codigo fuente y falla si no
REM hay un compilador C configurado (error tipico: "Failed to build numpy").
set "PY_INSTALL_VERSION=3.11.9"
set "PY_INSTALLER_URL=https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe"
set "PYCMD="

echo [1/7] Verificando version de Python...
where py >nul 2>nul
if errorlevel 1 goto :sin_python_compatible

py -3.11 -c "exit(0)" >nul 2>nul
if not errorlevel 1 (
    set "PYCMD=py -3.11"
    echo        Python 3.11 detectado — OK
    goto :python_ok
)
py -3.10 -c "exit(0)" >nul 2>nul
if not errorlevel 1 (
    set "PYCMD=py -3.10"
    echo        Python 3.10 detectado — OK
    goto :python_ok
)

:sin_python_compatible
echo.
echo   AVISO: no se ha encontrado una version de Python compatible.
echo   GeoRuta necesita Python 3.10 u 3.11 (numpy/shapely/geopandas no
echo   ofrecen instalacion precompilada en Windows fuera de ese rango).
echo.
echo   Version(es) detectada(s) en este equipo:
py --list 2>nul
if errorlevel 1 echo   (no se ha detectado ningun Python instalado)
echo.
set /p RESP="¿Quieres que este instalador descargue e instale Python %PY_INSTALL_VERSION% ahora? (S/N): "
if /i "%RESP%"=="S"  goto :instalar_python
if /i "%RESP%"=="SI" goto :instalar_python

echo.
echo Instalacion cancelada. Descarga Python 3.10 u 3.11 manualmente desde:
echo   https://www.python.org/downloads/
echo marcando la casilla "Add python.exe to PATH", y vuelve a ejecutar setup.bat
pause
exit /b 1

:instalar_python
echo.
echo Descargando el instalador de Python %PY_INSTALL_VERSION%...
set "PY_INSTALLER=%TEMP%\python-%PY_INSTALL_VERSION%-installer.exe"
powershell -Command "try { Invoke-WebRequest -Uri '%PY_INSTALLER_URL%' -OutFile '%PY_INSTALLER%' -UseBasicParsing } catch { exit 1 }"
if errorlevel 1 (
    echo   ERROR: no se pudo descargar el instalador de Python.
    echo   Comprueba tu conexion a Internet o instalalo manualmente desde python.org
    pause
    exit /b 1
)

echo Instalando Python %PY_INSTALL_VERSION% (solo para tu usuario, sin admin)...
"%PY_INSTALLER%" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0
if errorlevel 1 (
    echo   ERROR: la instalacion de Python fallo.
    pause
    exit /b 1
)
del "%PY_INSTALLER%" >nul 2>nul

echo.
echo Python %PY_INSTALL_VERSION% instalado. Comprobando de nuevo...
py -3.11 -c "exit(0)" >nul 2>nul
if errorlevel 1 (
    echo.
    echo   Python se instalo pero esta ventana no lo detecta todavia.
    echo   Cierra esta ventana, abre otra y vuelve a ejecutar setup.bat
    pause
    exit /b 0
)
set "PYCMD=py -3.11"

:python_ok
echo.

REM Verificar si MongoDB esta corriendo
echo [2/7] Verificando MongoDB...
powershell -Command "try { $c = New-Object System.Net.Sockets.TcpClient('localhost', 27017); $c.Close(); Write-Host '       MongoDB detectado en localhost:27017 — OK' } catch { Write-Host ''; Write-Host '  AVISO: MongoDB no responde en localhost:27017'; Write-Host ''; Write-Host '  MongoDB es necesario para que la aplicacion funcione.'; Write-Host '  Si no lo tienes instalado:'; Write-Host '    1. Descargalo desde: https://www.mongodb.com/try/download/community'; Write-Host '    2. Instalalo con la opcion Install MongoD as a Service'; Write-Host '    3. Vuelve a ejecutar este setup.bat'; Write-Host ''; Write-Host '  Si ya esta instalado pero no arranca, ejecuta en cmd como admin:'; Write-Host '    net start MongoDB'; Write-Host '' }"
echo.

REM Eliminar venv antiguo si existe
if exist venv (
    echo [3/7] Eliminando entorno virtual antiguo...
    rmdir /s /q venv
) else (
    echo [3/7] Sin entorno virtual previo, continuando...
)
echo.

REM Crear nuevo entorno virtual con la version de Python detectada/instalada
echo [4/7] Creando entorno virtual Python...
%PYCMD% -m venv venv
if errorlevel 1 (
    echo ERROR: No se pudo crear el entorno virtual
    pause
    exit /b 1
)
echo.

REM Activar entorno virtual e instalar dependencias
echo [5/7] Instalando dependencias Python...
call venv\Scripts\activate.bat
pip install --upgrade pip setuptools wheel --quiet
pip install -r requirements.txt
if errorlevel 1 (
    echo ERROR: No se pudieron instalar las dependencias
    echo Comprueba tu conexion a internet e intentalo de nuevo
    pause
    exit /b 1
)
echo.

REM Generar .env con clave de sesion segura si no existe
echo [6/7] Comprobando archivo .env...
if not exist .env (
    for /f "delims=" %%K in ('python -c "import secrets; print(secrets.token_hex(32))"') do set "SECKEY=%%K"
    (
        echo FLASK_SECRET_KEY=!SECKEY!
        echo FLASK_DEBUG=false
        echo FLASK_HOST=127.0.0.1
        echo FLASK_PORT=5000
    ) > .env
    echo        .env creado con clave de sesion generada automaticamente.
) else (
    echo        .env ya existe — no se modifica.
)
echo.

REM Descargar librerias JS para modo offline
echo [7/7] Descargando librerias JavaScript...
if not exist static\css mkdir static\css
if not exist static\js\vendor\images mkdir static\js\vendor\images

powershell -Command "Invoke-WebRequest 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.js' -OutFile 'static\js\vendor\leaflet.js' -ErrorAction SilentlyContinue"
powershell -Command "Invoke-WebRequest 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.css' -OutFile 'static\css\leaflet.css' -ErrorAction SilentlyContinue"
powershell -Command "Invoke-WebRequest 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon.png' -OutFile 'static\js\vendor\images\marker-icon.png' -ErrorAction SilentlyContinue"
powershell -Command "Invoke-WebRequest 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon-2x.png' -OutFile 'static\js\vendor\images\marker-icon-2x.png' -ErrorAction SilentlyContinue"
powershell -Command "Invoke-WebRequest 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-shadow.png' -OutFile 'static\js\vendor\images\marker-shadow.png' -ErrorAction SilentlyContinue"
powershell -Command "Invoke-WebRequest 'https://cdnjs.cloudflare.com/ajax/libs/proj4js/2.8.0/proj4.js' -OutFile 'static\js\vendor\proj4.js' -ErrorAction SilentlyContinue"
powershell -Command "Invoke-WebRequest 'https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js' -OutFile 'static\js\vendor\chart.umd.min.js' -ErrorAction SilentlyContinue"
powershell -Command "Invoke-WebRequest 'https://cdn.socket.io/4.7.5/socket.io.min.js' -OutFile 'static\js\vendor\socket.io.min.js' -ErrorAction SilentlyContinue"
powershell -Command "Invoke-WebRequest 'https://cdnjs.cloudflare.com/ajax/libs/jspdf/2.5.1/jspdf.umd.min.js' -OutFile 'static\js\vendor\jspdf.umd.min.js' -ErrorAction SilentlyContinue"

echo Librerias JS descargadas.
echo.
if not exist cloudflared.exe (
    echo AVISO: no se ha encontrado 'cloudflared.exe' en la carpeta del proyecto.
    echo Si quieres exponer el servidor para pruebas en movil, descarga:
    echo   https://github.com/cloudflare/cloudflared/releases/latest
    echo y coloca el ejecutable renombrado a cloudflared.exe en la carpeta del proyecto.
    echo.
)

echo ================================================
echo   INSTALACION COMPLETADA
echo ================================================
echo.
echo Para iniciar el servidor ejecuta: start_server.bat
echo.
echo IMPORTANTE: Asegurate de que MongoDB esta corriendo
echo antes de arrancar el servidor.
echo Si no arranca automaticamente, ejecuta en cmd como admin:
echo   net start MongoDB
echo.
pause