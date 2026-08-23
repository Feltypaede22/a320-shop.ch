@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" "%~dp0pc_sync.py"
) else (
  python "%~dp0pc_sync.py"
)

exit /b %ERRORLEVEL%
