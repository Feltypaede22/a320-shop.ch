@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" "%~dp0sync_addons_from_pi.py"
) else (
  python "%~dp0sync_addons_from_pi.py"
)

exit /b %ERRORLEVEL%
