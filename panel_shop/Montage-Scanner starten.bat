@echo off
cd /d "%~dp0"
pythonw "%~dp0lager_scanner.py"
if errorlevel 1 python "%~dp0lager_scanner.py"
pause
