python -m platformio run -d "$PSScriptRoot"
if ($LASTEXITCODE -eq 0) {
    Write-Host "HEX: $PSScriptRoot\.pio\build\promicro16\firmware.hex"
}
