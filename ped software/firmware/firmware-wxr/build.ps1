$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

python -m platformio run
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ""
Write-Host "Firmware: .pio\build\promicro16\firmware.hex"
Write-Host "Flashen:  python -m platformio run -t upload"
