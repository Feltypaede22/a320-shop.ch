@echo off
REM Sichtbarer Debug-Start (mit Konsolenfenster)
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
echo MSFS Telemetrie (Debug). Fuer Autostart: install_autostart.bat / start_hidden.vbs
python pc_msfs_telemetry.py
pause
