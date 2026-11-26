@echo off
rem Construye ClienteModbus.exe (ventana + modo linea de ordenes) con PyInstaller.
rem Doble clic en este fichero. Usa el entorno conda "ur3e" de Miniforge (el mismo del visualizador UR3e);
rem si no lo encuentra, usa el Python instalado en Windows.
rem Resultado: carpeta dist\ClienteModbus y el zip dist\ClienteModbus.zip para llevar en un USB.
rem La entrega de la practica NO cambia: sigue siendo la carpeta practica1 con los dos .py.
cd /d "%~dp0"

set "PY="
if exist "%USERPROFILE%\miniforge3\Scripts\activate.bat" (
    call "%USERPROFILE%\miniforge3\Scripts\activate.bat" ur3e
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    where py >nul 2>&1
    if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
    where python >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo No se encuentra Python: ni el entorno ur3e de Miniforge ni Python de Windows.
    pause
    exit /b 1
)

echo.
echo Python usado:
%PY% --version
%PY% -c "import tkinter" 2>nul
if errorlevel 1 (
    echo Este Python no tiene tkinter, que hace falta para la ventana.
    goto error
)

echo.
echo [1/4] Comprobando la biblioteca con las pruebas...
%PY% -m unittest discover -s pruebas
if errorlevel 1 goto error

echo [2/4] Instalando PyInstaller...
%PY% -m pip install --quiet pyinstaller
if errorlevel 1 goto error

echo [3/4] Empaquetando (tarda un minuto)...
rem Si hay un ClienteModbus.exe abierto, Windows no deja borrar dist\ClienteModbus: se cierra antes.
taskkill /f /im ClienteModbus.exe >nul 2>&1
timeout /t 1 /nobreak >nul
%PY% -m PyInstaller --noconfirm --clean --console --name ClienteModbus ^
    --paths practica1 --paths app ^
    --hidden-import modbus_tcp --hidden-import modbus_cli --hidden-import comun ^
    --hidden-import menu_consola --hidden-import cliente_modbus_gui ^
    app\lanzador.py
if errorlevel 1 goto error
copy /y app\LEEME.txt dist\ClienteModbus\ >nul

echo [4/4] Comprimiendo en dist\ClienteModbus.zip...
powershell -NoProfile -Command "Compress-Archive -Force -Path dist\ClienteModbus -DestinationPath dist\ClienteModbus.zip"
if errorlevel 1 goto error

echo.
echo LISTO.
echo   Probar ahora:   dist\ClienteModbus\ClienteModbus.exe  (doble clic)
echo   Para el USB:    dist\ClienteModbus.zip
pause
exit /b 0

:error
echo.
echo ERROR: algo ha fallado. Copia el texto de esta ventana y pegalo en el chat.
pause
exit /b 1
