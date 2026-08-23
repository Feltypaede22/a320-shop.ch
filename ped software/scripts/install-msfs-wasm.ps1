param(
    [string]$MsfsSdk = "C:\MSFS 2024 SDK",
    [string]$CommunityFolder = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent

Write-Host "==> WASM + Bridge Host bauen"
& (Join-Path $PSScriptRoot "build-msfs-wasm.ps1") -MsfsSdk $MsfsSdk

if (-not $CommunityFolder) {
    # MSFS 2024 Store (Limitless): Add-ons liegen in Community — nicht Community2024.
    $candidates = @(
        "$env:LOCALAPPDATA\Packages\Microsoft.Limitless_8wekyb3d8bbwe\LocalCache\Packages\Community",
        "$env:LOCALAPPDATA\Packages\Microsoft.FlightSimulator_8wekyb3d8bbwe\LocalCache\Packages\Community",
        "$env:LOCALAPPDATA\Packages\Microsoft.Limitless_8wekyb3d8bbwe\LocalCache\Packages\Community2024",
        "$env:LOCALAPPDATA\Packages\Microsoft.FlightSimulator_8wekyb3d8bbwe\LocalCache\Packages\Community2024"
    )
    $CommunityFolder = @($candidates | Where-Object { Test-Path $_ })[0]
}

if (-not $CommunityFolder) {
    Write-Host "Community-Ordner nicht automatisch gefunden."
    Write-Host "Kopiere manuell: msfs-wasm-bridge\package -> <MSFS Community>\fenix-panel-bridge"
    exit 0
}

$packageSrc = Join-Path $root "msfs-wasm-bridge\package"
$wasmSrc = Join-Path $packageSrc "modules\FenixPanelBridge.wasm"
if (Test-Path $wasmSrc) {
    $fi = Get-Item $wasmSrc
    $layout = @{
        content = @(
            @{
                path = "modules/FenixPanelBridge.wasm"
                size = [int64]$fi.Length
                date = $fi.LastWriteTimeUtc.ToFileTimeUtc()
            }
        )
    } | ConvertTo-Json -Depth 4 -Compress:$false
    $layoutPath = Join-Path $packageSrc "layout.json"
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($layoutPath, $layout + "`n", $utf8NoBom)
}

$target = Join-Path $CommunityFolder "fenix-panel-bridge"
Write-Host "==> Deploy nach $target"
if (Test-Path $target) {
    Remove-Item $target -Recurse -Force
}
Copy-Item $packageSrc $target -Recurse

# Alte Kopie in Community2024 entfernen (MSFS Limitless liest dort nicht).
$stale2024 = @(
    "$env:LOCALAPPDATA\Packages\Microsoft.Limitless_8wekyb3d8bbwe\LocalCache\Packages\Community2024\fenix-panel-bridge",
    "$env:LOCALAPPDATA\Packages\Microsoft.FlightSimulator_8wekyb3d8bbwe\LocalCache\Packages\Community2024\fenix-panel-bridge"
)
foreach ($stale in $stale2024) {
    if (Test-Path $stale) {
        Write-Host "==> Entferne veraltete Kopie $stale"
        Remove-Item $stale -Recurse -Force
    }
}
Write-Host "WASM-Modul installiert."
Write-Host "Starte MSFS neu oder lade das Package im Dev Mode."
Write-Host "Bridge Host: msfs-bridge-host\build\Release\fcp-bridge-host.exe"
