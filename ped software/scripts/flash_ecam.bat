@echo off

chcp 65001 >nul

title PED-ECAM-SW Firmware Flash v2.2

cd /d "%~dp0.."



echo.

echo ============================================

echo   PED-ECAM-SW v2.2 flashen

echo ============================================

echo.

echo WICHTIG:

echo   - Fenix Control Panel App SCHLIESSEN

echo   - USB-Hub + Datenkabel am ECAM-Panel

echo   - Wartet automatisch bis 90 s auf Geraet

echo.

pause



python "%~dp0flash_ecam_wait.py"

echo.

if errorlevel 1 (

    echo ============================================

    echo   FLASH FEHLGESCHLAGEN

    echo ============================================

    echo USB 10 s abziehen, einstecken, Batch erneut starten.

) else (

    echo ============================================

    echo   FLASH ERFOLGREICH

    echo ============================================

    echo USB 5 s abziehen und wieder einstecken.

    echo Dann: python scripts\scan_com_ports.py

)

echo.

pause

