# Kopiert Bridge-Configs vom Windows-PC in SkyPanel-Raspi\secrets\
$ErrorActionPreference = "Stop"
$src = Join-Path $env:APPDATA "SkyPanelLager"
$dst = Join-Path $PSScriptRoot "..\secrets"
New-Item -ItemType Directory -Force -Path $dst | Out-Null
foreach ($name in @("bambu_bridge.json", "bambu_bridge_p1p.json", "k40_bridge.json")) {
  $f = Join-Path $src $name
  if (Test-Path $f) {
    Copy-Item $f (Join-Path $dst $name) -Force
    Write-Host "OK $name"
  } else {
    Write-Host "fehlt $name"
  }
}
$cfgEx = Join-Path $PSScriptRoot "..\config.example.json"
$cfg = Join-Path $PSScriptRoot "..\config.json"
if (-not (Test-Path $cfg)) {
  Copy-Item $cfgEx $cfg
  Write-Host "config.json angelegt"
}
Write-Host ""
Write-Host "Secrets liegen in: $dst"
Write-Host "Wenn der Raspi online ist: Ordner auf den Pi kopieren und install.sh starten."
