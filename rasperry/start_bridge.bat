@echo off
REM Overhead-Bridge auf dem Haupt-PC starten
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat (
  call .venv\Scripts\activate.bat
)
echo Starte PC Overhead Bridge...
python pc_overhead_bridge.py
pause
