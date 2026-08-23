@echo off
cd /d "%~dp0"
python -m platformio run
if errorlevel 1 exit /b 1
echo.
echo Firmware: .pio\build\promicro16\firmware.hex
echo Flashen:  python -m platformio run -t upload
