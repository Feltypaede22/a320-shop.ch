@echo off
cd /d "%~dp0"
set "PY=C:\Users\skytycoon\Neuer Ordner\venv_fenix\Scripts\python.exe"
if exist "%PY%" ("%PY%" panel_hub_main.py %*) else (python panel_hub_main.py %*)
if errorlevel 1 pause
