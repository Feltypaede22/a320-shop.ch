# -*- coding: utf-8 -*-
"""
Automatisches Firmware-Flashen: RMP (v1.7 auf v1.8), ECAM und WXR.
Laeuft unabhaengig vom Bridge-Prozess. ACP wird NICHT angetastet.
"""
from __future__ import annotations

import io
import sys
import time
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from app.services.pro_micro_flasher import ProMicroFlasher, FIRMWARE_PROFILES


def sep(msg: str) -> None:
    print(f"\n{'='*60}")
    print(f"  {msg}")
    print(f"{'='*60}")


def flash(flasher: ProMicroFlasher, profile_key: str, port: str) -> bool:
    profile = FIRMWARE_PROFILES.get(profile_key)
    label = profile.label if profile else profile_key
    hex_path = flasher.resolve_firmware_path(profile_key)
    if hex_path:
        print(f"  HEX:  {hex_path}")
    else:
        print(f"  WARN: Kein HEX für {label} gefunden — überspringe.")
        return False

    print(f"  Flashe {label} auf {port} …")
    ok, msg = flasher.flash_profile(profile_key, port)
    status = "OK" if ok else "FEHLER"
    print(f"  [{status}] {label}:")
    for line in msg.strip().splitlines():
        print(f"    {line}")
    return ok


def main() -> int:
    flasher = ProMicroFlasher(project_root=ROOT)

    # ─────────────────────────────────────────────────────────
    # 1) RMP auf COM32 (v1.7 → v1.8)
    # ─────────────────────────────────────────────────────────
    sep("RMP -- COM32 (v1.7 auf v1.8)")
    rmp_ok = flash(flasher, "rmp", "COM32")
    if rmp_ok:
        print("  RMP COM32: Erfolgreich auf v1.8 geflasht.")
    else:
        print("  RMP COM32: Flash fehlgeschlagen — Board prüfen.")

    time.sleep(2)

    # ─────────────────────────────────────────────────────────
    # 2) ECAM — Port automatisch erkennen
    # ─────────────────────────────────────────────────────────
    sep("ECAM — Bootloader-Port suchen")
    ecam_port, ecam_mode = flasher.find_port_for_profile("ecam")
    print(f"  Erkannter Port: {ecam_port!r}  Modus: {ecam_mode}")
    if not ecam_port:
        # Fallback: alle Bootloader-Ports anzeigen
        devices = flasher.detect_devices()
        bl_ports = [d.serial_port for d in devices if d.pid in (0x0037, 0x8037)]
        print(f"  Alle Bootloader-Ports: {bl_ports}")
        if bl_ports:
            ecam_port = bl_ports[0]
            print(f"  Verwende ersten Bootloader-Port: {ecam_port}")
    if ecam_port:
        ecam_ok = flash(flasher, "ecam", ecam_port)
        if ecam_ok:
            print("  ECAM: Erfolgreich geflasht.")
        else:
            print("  ECAM: Flash fehlgeschlagen.")
    else:
        print("  ECAM: Kein Port gefunden — USB-Kabel prüfen.")

    time.sleep(2)

    # ─────────────────────────────────────────────────────────
    # 3) WXR — Port automatisch erkennen
    # ─────────────────────────────────────────────────────────
    sep("WXR — Bootloader-Port suchen")
    wxr_port, wxr_mode = flasher.find_port_for_profile("wxr")
    print(f"  Erkannter Port: {wxr_port!r}  Modus: {wxr_mode}")
    if not wxr_port:
        devices = flasher.detect_devices()
        bl_ports = [
            d.serial_port for d in devices
            if d.pid in (0x0037, 0x8037)
            and d.serial_port != (ecam_port or "")
        ]
        print(f"  Restliche Bootloader-Ports: {bl_ports}")
        if bl_ports:
            wxr_port = bl_ports[0]
            print(f"  Verwende: {wxr_port}")
    if wxr_port:
        wxr_ok = flash(flasher, "wxr", wxr_port)
        if wxr_ok:
            print("  WXR: Erfolgreich geflasht.")
        else:
            print("  WXR: Flash fehlgeschlagen.")
    else:
        print("  WXR: Kein Port gefunden — USB-Kabel prüfen.")

    sep("Fertig")
    print("  Fenix Connect neu starten damit alle Panels erkannt werden.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
