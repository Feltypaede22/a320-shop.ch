@echo off
REM =============================================================================
REM MSFS-Telemetrie in den Windows-Autostart eintragen (shell:startup)
REM Einmalig als normaler Benutzer ausfuehren (kein Admin noetig).
REM =============================================================================
setlocal
cd /d "%~dp0"

set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "LINK=%STARTUP%\HomeCockpit-MSFS-Telemetry.lnk"
set "VBS=%~dp0start_hidden.vbs"

echo.
echo [Autostart] Zielordner:
echo   %STARTUP%
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; " ^
  "$sc = $ws.CreateShortcut('%LINK%'); " ^
  "$sc.TargetPath = 'wscript.exe'; " ^
  "$sc.Arguments = '\"%VBS%\"'; " ^
  "$sc.WorkingDirectory = '%~dp0'; " ^
  "$sc.WindowStyle = 7; " ^
  "$sc.Description = 'Home Cockpit MSFS Telemetry (hidden)'; " ^
  "$sc.Save(); " ^
  "Write-Host '[OK] Shortcut erstellt:' '%LINK%'"

if errorlevel 1 (
  echo [Fehler] Shortcut konnte nicht erstellt werden.
  echo Manuell: Win+R → shell:startup → start_hidden.vbs hierher kopieren.
  pause
  exit /b 1
)

echo.
echo Fertig. Beim naechsten Windows-Login startet die Bridge lautlos.
echo Log-Datei: %~dp0logs\msfs_telemetry.log
echo.
echo Zum Testen jetzt starten:
echo   wscript.exe "%VBS%"
echo.
pause
