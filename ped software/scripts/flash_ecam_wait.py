#!/usr/bin/env python3
"""Wartet auf Pro Micro (MAQ) und flasht PED-ECAM-SW v2.2 automatisch."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _find_maq_port() -> tuple[str, int | None]:
    try:
        from serial.tools import list_ports
    except ImportError:
        return "", None
    for entry in list_ports.comports():
        vid = getattr(entry, "vid", None)
        pid = getattr(entry, "pid", None)
        if vid == 0x1B4F and pid in (0x9205, 0x9206):
            return entry.device or "", pid
        if vid == 0x2341 and pid in (0x0036, 0x0037, 0x8036, 0x8037):
            return entry.device or "", pid
    return "", None


def _app_running() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import subprocess

        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_Process | "
                "Where-Object { $_.CommandLine -match 'main\\.py' }).Count",
            ],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        return result.stdout.strip().isdigit() and int(result.stdout.strip()) > 0
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False


def main() -> int:
    if _app_running():
        print("FEHLER: Fenix Control Panel (main.py) laeuft noch!")
        print("Bitte App schliessen, dann erneut starten.")
        return 1

    print("PED-ECAM-SW Flash — warte auf Pro Micro am USB (max. 90 s)")
    print("Panel per USB-Hub einstecken…")
    deadline = time.monotonic() + 90.0
    port = ""
    while time.monotonic() < deadline:
        port, pid = _find_maq_port()
        if port:
            mode = "Bootloader" if pid == 0x9206 else "Application"
            print(f"Gefunden: {port} (PID={pid or 0:04X}, {mode})")
            break
        time.sleep(0.35)

    if not port:
        print("\nFEHLER: Kein Pro Micro gefunden.")
        print("Pruefen: USB-Hub + Datenkabel, App geschlossen.")
        return 1

    from app.services.pro_micro_flasher import ProMicroFlasher

    flasher = ProMicroFlasher(ROOT)
    fw = flasher.firmware_version_for_profile("ecam")
    print(f"\nFlashe PED-ECAM-SW v{fw} auf {port}…\n")
    ok, message = flasher.flash_profile("ecam", port)
    print(message)
    if ok:
        print("\n=== FERTIG ===")
        print("USB 5 s abziehen & einstecken, dann App starten.")
        return 0
    print("\n=== FEHLGESCHLAGEN ===")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
