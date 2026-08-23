@echo off
setlocal
cd /d "%~dp0"

echo === ATC-TCAS Firmware 2.7 - Build and Flash ===
echo Bitte Fenix Control Panel schliessen (COM17 freigeben)!
echo.

python -m platformio run
if errorlevel 1 exit /b 1

set "PORT=%~1"
if "%PORT%"=="" set "PORT=COM17"

echo.
echo Flashe auf %PORT% ...
python -m platformio run -t upload --upload-port %PORT%
if errorlevel 1 (
    echo Upload fehlgeschlagen.
    python -m platformio device list
    exit /b 1
)

echo.
echo OK - Firmware geflasht auf %PORT%
endlocal
