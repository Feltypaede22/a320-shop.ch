@echo off
cd /d "%~dp0"
pythonw "%~dp0lager_scanner.py" --versand
if errorlevel 1 python "%~dp0lager_scanner.py" --versand
pause
