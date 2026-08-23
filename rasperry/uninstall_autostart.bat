@echo off
set "LINK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\HomeCockpit-MSFS-Telemetry.lnk"
if exist "%LINK%" (
  del "%LINK%"
  echo [OK] Autostart entfernt: %LINK%
) else (
  echo Kein Autostart-Eintrag gefunden.
)
pause
