@echo off
cd /d "%~dp0"
set "PY=C:\Users\skytycoon\Neuer Ordner\venv_fenix\Scripts\python.exe"
if exist "%PY%" ("%PY%" suite_launcher_main.py %*) else (python suite_launcher_main.py %*)
if errorlevel 1 pause
