# PED-ECAM-SW flashen — App muss geschlossen sein!
# Hinweis: Falls PowerShell Skripte blockiert, nutze stattdessen:
#   scripts\flash_ecam.bat COM11
#   oder: python scripts\flash_ecam.py COM11
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\firmware-ecam")

$port = $args[0]
if (-not $port) {
    Write-Host "Suche Pro Micro..."
    python -c @"
from serial.tools import list_ports
for e in list_ports.comports():
    if getattr(e,'vid',None)==0x1B4F and getattr(e,'pid',None) in (0x9205,0x9206):
        print(e.device)
"@
    $port = Read-Host "COM-Port eingeben (z.B. COM11)"
}

Write-Host "Flashe PED-ECAM-SW v1.8 auf $port ..."
Write-Host "Falls Fehler: erneut Flashen (App wechselt automatisch in Bootloader)"
Read-Host "Enter zum Start (App muss zu sein!)"

python -m platformio run -t upload --upload-port $port
if ($LASTEXITCODE -ne 0) {
    Write-Host "PlatformIO fehlgeschlagen — avrdude Fallback..."
    python -c @"
import sys
from pathlib import Path
sys.path.insert(0, str(Path(r'$PSScriptRoot\..').resolve()))
from app.services.pro_micro_flasher import ProMicroFlasher
f = ProMicroFlasher(Path(r'$PSScriptRoot\..').resolve())
ok, msg = f.flash_hex(Path('PED-ECAM-SW.hex'), '$port')
print(msg)
sys.exit(0 if ok else 1)
"@
}
