@echo off
REM Umgeht PowerShell ExecutionPolicy — WASM-Build erfordert Visual Studio 2022
powershell -ExecutionPolicy Bypass -File "%~dp0install-msfs-wasm.ps1" %*
