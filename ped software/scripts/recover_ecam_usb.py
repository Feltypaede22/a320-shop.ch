#!/usr/bin/env python3
"""ECAM USB-Wiederherstellung: wartet auf Pro Micro und flasht Feltypaede v1.0."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def find_ecam_port() -> tuple[str, str]:
    """Pro Micro im Bootloader (1B4F) oder als Arduino Micro (2341) finden."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return "", "pyserial fehlt"

    preferred_usb = ""
    try:
        import json

        pcbs = json.loads((ROOT / "data" / "pcbs.json").read_text(encoding="utf-8"))
        for board in pcbs.get("boards", []):
            if board.get("module_name") == "PED-ECAM-SW":
                preferred_usb = str(board.get("usb_serial") or "").upper()
                break
    except (OSError, json.JSONDecodeError, ValueError):
        preferred_usb = ""

    candidates: list[tuple[int, str, str]] = []
    for entry in list_ports.comports():
        port = entry.device or ""
        if not port:
            continue
        vid = getattr(entry, "vid", None)
        pid = getattr(entry, "pid", None)
        serial_no = (getattr(entry, "serial_number", None) or "").upper()
        if vid == 0x1B4F and pid in (0x9205, 0x9206):
            mode = "bootloader" if pid == 0x9206 else "application"
            rank = 0 if preferred_usb and serial_no == preferred_usb else 1
            candidates.append((rank, port, mode))
        elif vid == 0x2341 and pid == 0x8037:
            rank = 0 if preferred_usb and serial_no == preferred_usb else 2
            candidates.append((rank, port, "application"))

    if not candidates:
        return "", "missing"
    candidates.sort(key=lambda item: (item[0], item[1]))
    _, port, mode = candidates[0]
    return port, mode


def find_maq_port() -> tuple[str, str]:
    return find_ecam_port()


def probe_ident(port: str) -> str:
    from app.services.serial_devices import probe_panel_name

    panel = probe_panel_name(port, timeout=2.5)
    return panel or ""


def main() -> int:
    print("=== ECAM USB-Wiederherstellung ===", flush=True)
    print("1) main.py / Fenix App SCHLIESSEN", flush=True)
    print("2) USB am ECAM-Panel abziehen, 5 s warten, wieder einstecken", flush=True)
    print("3) Warte auf Pro Micro (max. 90 s)...", flush=True)

    deadline = time.monotonic() + 90.0
    port = ""
    mode = "missing"
    while time.monotonic() < deadline:
        port, mode = find_maq_port()
        if port:
            print(f"Gefunden: {port} ({mode})", flush=True)
            break
        time.sleep(0.4)

    if not port:
        print("FEHLER: Kein Pro Micro sichtbar.", flush=True)
        print("Pruefen: USB-Datenkabel, direkt am PC, anderes USB-Kabel.", flush=True)
        print("Ghost-COMs: cleanup_ghost_com.bat ALS ADMINISTRATOR ausfuehren,", flush=True)
        print("dann Hub 10 s abziehen, ECAM neu einstecken.", flush=True)
        return 1

    if mode == "application":
        panel = probe_ident(port)
        if panel == "PED-ECAM-SW":
            print(f"OK: {port} antwortet als PED-ECAM-SW — kein Flash noetig.", flush=True)
            return 0
        print(f"Hinweis: {port} sichtbar, IDENT={panel or 'keine Antwort'}", flush=True)

    from app.services.pro_micro_flasher import ProMicroFlasher

    flasher = ProMicroFlasher(ROOT)
    flasher._package_profile_hex("ecam", ROOT / "firmware-ecam")
    print(f"Flashe Feltypaede v1.0 auf {port}...", flush=True)
    ok, msg = flasher.flash_profile("ecam", port)
    print(msg.encode("ascii", "replace").decode(), flush=True)
    if not ok:
        return 1

    print("USB 5 s abziehen & einstecken, dann main.py starten.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
