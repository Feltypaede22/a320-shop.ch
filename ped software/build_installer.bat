@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PY=C:\Users\skytycoon\AppData\Local\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"

set "STAGING=build\staging"
set "DESKTOP=C:\Users\skytycoon\Desktop"
set "ISCC="

if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" (
  set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
) else if exist "C:\Program Files\Inno Setup 6\ISCC.exe" (
  set "ISCC=C:\Program Files\Inno Setup 6\ISCC.exe"
) else if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" (
  set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
)

echo === SkyPanel Installer Build ===
echo.

echo [1/4] PyInstaller installieren / aktualisieren ...
"%PY%" -m pip install -q pyinstaller
if errorlevel 1 (
  echo FEHLER: pip install pyinstaller
  exit /b 1
)

echo [2/5] SkyPanelUpdater.exe bauen ...
"%PY%" -m PyInstaller build\skypanel_updater.spec --noconfirm --distpath "build\updater-dist" --workpath build\pyi-upd-work --clean
if errorlevel 1 (
  echo WARN: SkyPanelUpdater Build fehlgeschlagen — In-App-Update kann nicht installieren.
)

echo [3/5] SkyPanel.exe bauen ...
if exist "%STAGING%" rmdir /s /q "%STAGING%"
mkdir "%STAGING%" 2>nul

"%PY%" -m PyInstaller build\skypanel.spec --noconfirm --distpath "%STAGING%\dist" --workpath build\pyi-work --clean
if errorlevel 1 (
  echo WARN: PyInstaller fehlgeschlagen — Fallback-Staging wird erstellt ...
  mkdir "%STAGING%\SkyPanel" 2>nul
  xcopy /E /I /Y /Q app "%STAGING%\SkyPanel\app" >nul
  xcopy /E /I /Y /Q config "%STAGING%\SkyPanel\config" >nul
  xcopy /E /I /Y /Q data "%STAGING%\SkyPanel\data" >nul
  xcopy /E /I /Y /Q domain "%STAGING%\SkyPanel\domain" 2>nul
  copy /Y skypanel.py "%STAGING%\SkyPanel\" >nul
  copy /Y requirements.txt "%STAGING%\SkyPanel\" >nul
  copy /Y start_skypanel.bat "%STAGING%\SkyPanel\SkyPanel.bat" >nul
) else (
  if exist "%STAGING%\dist\SkyPanel" (
    move /Y "%STAGING%\dist\SkyPanel" "%STAGING%\SkyPanel" >nul
    rmdir /s /q "%STAGING%\dist" 2>nul
  )
  if exist "build\updater-dist\SkyPanelUpdater.exe" (
    copy /Y "build\updater-dist\SkyPanelUpdater.exe" "%STAGING%\SkyPanel\SkyPanelUpdater.exe" >nul
    if not exist "%STAGING%\SkyPanel\tools" mkdir "%STAGING%\SkyPanel\tools"
    copy /Y "build\updater-dist\SkyPanelUpdater.exe" "%STAGING%\SkyPanel\tools\SkyPanelUpdater.exe" >nul
  )
  if exist "installer\assets\logo.ico" (
    copy /Y "installer\assets\logo.ico" "%STAGING%\SkyPanel\SkyPanel.ico" >nul
  )
)

echo [3b/5] Kunden-Daten bereinigen (COM/EEPROM-SN entfernen) ...
"%PY%" tools\sanitize_for_release.py "%STAGING%\SkyPanel"
if errorlevel 1 (
  echo FEHLER: Sanitize fehlgeschlagen — Installer wird NICHT gebaut.
  exit /b 1
)

if not exist "%STAGING%\SkyPanel\SkyPanel.exe" (
  if exist "%STAGING%\SkyPanel\SkyPanel.bat" (
    echo Fallback: SkyPanel.bat wird als Startdatei verwendet.
    copy /Y "%STAGING%\SkyPanel\SkyPanel.bat" "%STAGING%\SkyPanel\SkyPanel.exe" >nul 2>&1
  )
)

if not exist "%STAGING%\SkyPanel" (
  echo FEHLER: Staging-Ordner fehlt.
  exit /b 1
)

echo [4/5] Inno Setup pruefen ...
if "%ISCC%"=="" (
  echo Inno Setup nicht gefunden — installiere via winget ...
  winget install JRSoftware.InnoSetup --accept-package-agreements --accept-source-agreements --silent
  if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" (
    set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
  )
)

if "%ISCC%"=="" (
  echo FEHLER: Inno Setup 6 nicht installiert.
  echo Bitte manuell installieren: https://jrsoftware.org/isdl.php
  exit /b 1
)

echo [5/5] Installer kompilieren ...
"%ISCC%" "installer\skypanel.iss"
if errorlevel 1 (
  echo FEHLER: ISCC fehlgeschlagen.
  exit /b 1
)

echo.
echo Fertig! Installer auf Desktop:
dir /b "%DESKTOP%\SkyPanel_Setup_*.exe"
echo.
pause
