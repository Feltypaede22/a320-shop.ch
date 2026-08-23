@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PY=C:\Users\skytycoon\AppData\Local\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"

set "STAGING=build\staging"
set "DESKTOP=C:\Users\skytycoon\Desktop"
set "VERSION=1.0.4"
set "ISCC="

if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" (
  set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
) else if exist "C:\Program Files\Inno Setup 6\ISCC.exe" (
  set "ISCC=C:\Program Files\Inno Setup 6\ISCC.exe"
) else if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" (
  set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
)

echo === SkyPanel Firmware Updater Installer Build ===
echo.

echo [1/5] PyInstaller ...
"%PY%" -m pip install -q pyinstaller
if errorlevel 1 exit /b 1

echo [2/5] SkyPanelUpdater.exe (In-App-Update) ...
if not exist "build\updater-dist\SkyPanelUpdater.exe" (
  "%PY%" -m PyInstaller build\skypanel_updater.spec --noconfirm --distpath "build\updater-dist" --workpath build\pyi-fw-upd-work --clean
)

echo [3/5] SkyPanelFirmwareUpdater.exe ...
if exist "%STAGING%\SkyPanelFirmwareUpdater" rmdir /s /q "%STAGING%\SkyPanelFirmwareUpdater"
mkdir "%STAGING%" 2>nul

"%PY%" -m PyInstaller build\firmware_updater.spec --noconfirm --distpath "%STAGING%\dist" --workpath build\pyi-fw-work --clean
if errorlevel 1 (
  echo FEHLER: PyInstaller Firmware Updater fehlgeschlagen.
  exit /b 1
)

if exist "%STAGING%\dist\SkyPanelFirmwareUpdater" (
  move /Y "%STAGING%\dist\SkyPanelFirmwareUpdater" "%STAGING%\SkyPanelFirmwareUpdater" >nul
  rmdir /s /q "%STAGING%\dist" 2>nul
)

if exist "build\updater-dist\SkyPanelUpdater.exe" (
  copy /Y "build\updater-dist\SkyPanelUpdater.exe" "%STAGING%\SkyPanelFirmwareUpdater\SkyPanelUpdater.exe" >nul
)
if exist "installer\assets\logo.ico" (
  copy /Y "installer\assets\logo.ico" "%STAGING%\SkyPanelFirmwareUpdater\SkyPanelFirmwareUpdater.ico" >nul
)

echo [4/5] Update-ZIP + Manifest ...
set "ZIP=%STAGING%\SkyPanelFirmwareUpdater_%VERSION%.zip"
powershell -NoProfile -Command "Compress-Archive -Path '%STAGING%\SkyPanelFirmwareUpdater\*' -DestinationPath '%ZIP%' -Force"
"%PY%" tools\write_firmware_updater_manifest.py "%ZIP%" "%VERSION%"

echo [5/5] Inno Setup ...
if "%ISCC%"=="" (
  winget install JRSoftware.InnoSetup --accept-package-agreements --accept-source-agreements --silent 2>nul
  if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
)
if "%ISCC%"=="" (
  echo FEHLER: Inno Setup 6 nicht gefunden.
  exit /b 1
)

"%ISCC%" "installer\firmware_updater.iss"
if errorlevel 1 exit /b 1

echo.
echo Fertig!
echo Setup:  %DESKTOP%\SkyPanel_FirmwareUpdater_Setup_%VERSION%.exe
echo ZIP:    %ZIP%
echo.
exit /b 0
