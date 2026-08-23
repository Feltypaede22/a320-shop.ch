@echo off
REM MSFS Overhead-Bridge → Pi Tür-Display (PACKS / AIR COND / DOME / COM1)
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat

REM Pi-IP + lokale GUI
set DOOR_DISPLAY_HOSTS=192.168.1.118,127.0.0.1
set DOOR_DISPLAY_PORT=5005
set BRIDGE_CMD_BIND=0.0.0.0
set BRIDGE_CMD_PORT=5006
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1

echo.
echo [Bridge] Ziele UDP :%DOOR_DISPLAY_PORT% -^> %DOOR_DISPLAY_HOSTS%
echo [Bridge] CMD lauscht :%BRIDGE_CMD_PORT%
echo MSFS + Fenix + MobiFlight WASM muessen laufen.
echo.
python -u simconnect_lvar_bridge.py
pause
