$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

python -m platformio run
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Copy-Item ".pio\build\promicro16\firmware.hex" "PED-ECAM-SW.hex" -Force

Write-Host ""
Write-Host "Firmware: PED-ECAM-SW.hex"
Write-Host "Referenz: v1.0.hex (MAQ Desktop)"
Write-Host "Flashen:  python -m platformio run -t upload"
