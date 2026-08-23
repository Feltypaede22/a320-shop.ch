@echo off
cd /d "%~dp0"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
copy /Y "%~dp0scanner_autostart.vbs" "%STARTUP%\SkyPanel-Scanner.vbs" >nul
echo Autostart eingerichtet:
echo   %STARTUP%\SkyPanel-Scanner.vbs
echo Der Scanner startet beim naechsten Windows-Login minimiert.
pause
