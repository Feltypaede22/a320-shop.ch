$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "=== ATC-TCAS Firmware 2.9 - Build and Flash ===" -ForegroundColor Cyan
Write-Host "Bitte Fenix Control Panel schliessen (COM17 freigeben)!" -ForegroundColor Yellow
Write-Host ""

python -m platformio run
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$port = $args[0]
if (-not $port) {
    $port = "COM17"
}

Write-Host ""
Write-Host "Flashe auf $port ..." -ForegroundColor Cyan
Write-Host "Falls Fehler: Pro Micro 2x RESET (Bootloader), dann erneut." -ForegroundColor Yellow
Write-Host ""

python -m platformio run -t upload --upload-port $port
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "Upload fehlgeschlagen. Verfuegbare Ports:" -ForegroundColor Red
    python -m platformio device list
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "OK - Firmware 2.9 geflasht auf $port" -ForegroundColor Green
Write-Host "Panel startet neu - im Log sollte stehen: fw 2.9" -ForegroundColor Green
