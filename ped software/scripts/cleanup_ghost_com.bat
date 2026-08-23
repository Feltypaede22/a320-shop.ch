@echo off
echo Ghost-COM-Ports bereinigen (Admin noetig)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0cleanup_ghost_com.ps1"
pause
