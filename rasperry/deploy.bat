@echo off
REM =============================================================================
REM  Home Cockpit → Raspberry Pi Deploy (Windows)
REM  1) Unten PI_HOST / PI_USER / PI_DIR anpassen
REM  2) OpenSSH Client muss installiert sein (scp/ssh)
REM  3) Doppelklick oder: deploy.bat
REM =============================================================================

set PI_USER=feltypaede
set PI_HOST=192.168.1.118
set PI_DIR=~/Desktop/home-cockpit

echo.
echo [Deploy] Ziel: %PI_USER%@%PI_HOST%:%PI_DIR%
echo.

ssh %PI_USER%@%PI_HOST% "mkdir -p %PI_DIR%"
if errorlevel 1 (
  echo [Fehler] SSH-Verbindung fehlgeschlagen. IP/User/SSH-Key pruefen.
  pause
  exit /b 1
)

REM Projektdateien (kein .venv)
scp -r main.py config.py requirements.txt start_cockpit.sh gui modules firmware %PI_USER%@%PI_HOST%:%PI_DIR%/

if errorlevel 1 (
  echo [Fehler] scp fehlgeschlagen.
  pause
  exit /b 1
)

echo.
echo [OK] Upload fertig.
echo Als Naechstes auf dem Pi:
echo   cd %PI_DIR%
echo   python3 -m venv .venv
echo   source .venv/bin/activate
echo   pip install -r requirements.txt
echo   ./start_cockpit.sh
echo.
pause
