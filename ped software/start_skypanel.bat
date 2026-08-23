@echo off
cd /d "%~dp0"
set "PY=C:\Users\skytycoon\Neuer Ordner\venv_fenix\Scripts\python.exe"
if exist "%PY%" ("%PY%" skypanel.py %*) else (python skypanel.py %*)
if errorlevel 1 pause
