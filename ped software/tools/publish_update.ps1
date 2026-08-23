# SkyPanel Update veroeffentlichen (ZIP + latest.json + GitHub Release)
param(
    [Parameter(Mandatory = $true)]
    [string]$Version,
    [string]$Changelog = "",
    [string]$UpdateRepo = "ibiza1993/SkyPanel-update",
    [switch]$Mandatory
)

$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
$Dist = Join-Path $Root "build\staging\SkyPanel"
$OutDir = Join-Path $Root "dist_update"
$ZipName = "SkyPanel-$Version.zip"
$ZipPath = Join-Path $OutDir $ZipName

if (-not (Test-Path (Join-Path $Dist "SkyPanel.exe"))) {
    Write-Host "FEHLER: Zuerst build_installer.bat ausfuehren (PyInstaller-Build)." -ForegroundColor Red
    exit 1
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }

Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($Dist, $ZipPath)

$hash = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLower()
$size = (Get-Item $ZipPath).Length
$downloadUrl = "https://github.com/$UpdateRepo/releases/download/v$Version/$ZipName"

$manifest = @{
    stable = @{
        version      = $Version
        channel      = "stable"
        mandatory    = [bool]$Mandatory
        changelog    = $Changelog
        download_url = $downloadUrl
        sha256       = $hash
        size         = $size
    }
} | ConvertTo-Json -Depth 5

$manifestPath = Join-Path $OutDir "latest.json"
$manifest | Set-Content -Path $manifestPath -Encoding UTF8

Write-Host "ZIP: $ZipPath ($size bytes)"
Write-Host "SHA256: $hash"
Write-Host "Manifest: $manifestPath"
Write-Host ""
Write-Host "Naechste Schritte:"
Write-Host "  1. GitHub Repo: https://github.com/$UpdateRepo"
Write-Host "  2. Release v$Version erstellen"
Write-Host "  3. Asset hochladen: $ZipName"
Write-Host "  4. updates/latest.json im Repo aktualisieren (oder raw.githubusercontent.com)"
