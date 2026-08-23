#!/usr/bin/env python3
"""USB/COM-Diagnose für Pro-Micro-Panels (Hub oder direkt am PC)."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _ps_json(script: str) -> object:
    r = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    if r.returncode != 0 and not r.stdout.strip():
        return None
    out = r.stdout.strip()
    if not out:
        return None
    import json

    return json.loads(out)


def main() -> int:
    from serial.tools import list_ports

    from app.services.serial_devices import (
        _discover_openable_ports,
        diagnose_com_ports,
        probe_panel_name,
    )

    print("=== Fenix USB-Diagnose ===\n")

    print("1) pyserial COM-Ports:")
    entries = list(list_ports.comports())
    if not entries:
        print("   (keine)")
    for e in entries:
        vid = f"{e.vid:04X}" if e.vid else "----"
        pid = f"{e.pid:04X}" if e.pid else "----"
        print(f"   {e.device}  {e.description}  VID={vid} PID={pid}")

    print("\n2) Offene COM-Ports (COM30–COM45):")
    candidates = [f"COM{n}" for n in range(30, 46)]
    openable = _discover_openable_ports(candidates)
    if openable:
        for port in openable:
            panel = probe_panel_name(port, timeout=1.5)
            print(f"   {port} OFFEN  panel={panel or '?'}")
    else:
        print("   keiner erreichbar")

    print("\n3) Windows PnP (Pro Micro VID 1B4F / Arduino 2341):")
    payload = _ps_json(
        r"Get-PnpDevice -ErrorAction SilentlyContinue | "
        r"Where-Object { $_.InstanceId -match 'VID_1B4F|VID_2341' } | "
        r"Select-Object FriendlyName, Status, Class, InstanceId | "
        r"ConvertTo-Json -Compress"
    )
    if not payload:
        print("   kein Gerät mit VID 1B4F/2341 gefunden")
    elif isinstance(payload, dict):
        payload = [payload]
    if isinstance(payload, list):
        for row in payload:
            print(
                f"   [{row.get('Status','?')}] {row.get('FriendlyName','?')} "
                f"({row.get('Class','?')})"
            )

    print("\n4) COM-Ports laut Windows (Win32_SerialPort):")
    serial_ports = _ps_json(
        r"Get-CimInstance Win32_SerialPort -ErrorAction SilentlyContinue | "
        r"Select-Object DeviceID, Name | ConvertTo-Json -Compress"
    )
    if not serial_ports:
        print("   (keine außer evtl. COM1 in Registry)")
    elif isinstance(serial_ports, dict):
        serial_ports = [serial_ports]
    if isinstance(serial_ports, list):
        for row in serial_ports:
            print(f"   {row.get('DeviceID','?')}  {row.get('Name','?')}")

    print("\n5) Kurz-Fazit:")
    _, summary = diagnose_com_ports(quick=False)
    print(f"   {summary}")

    pro_micro_present = isinstance(payload, list) and len(payload) > 0
    usb_com = [e for e in entries if (e.vid, e.pid) not in ((None, None), (0, 0)) and e.device != "COM1"]

    if not pro_micro_present and not openable and not usb_com:
        print(
            "\n>>> Windows sieht KEIN Pro-Micro-Panel.\n"
            "    Das ist VOR Fenix Connect — Hardware/USB.\n"
            "\nNächste Schritte:\n"
            "  A) Hub am PC ab, 10 s warten, Hub wieder an\n"
            "  B) NUR ein Panel am Hub einstecken, 5 s warten, Skript erneut starten\n"
            "  C) Anderen Hub-Port testen\n"
            "  D) Panel-Kabel tauschen (Daten-Kabel!)\n"
            "  E) Geräte-Manager: Ansicht → Ausgeblendete Geräte → graue\n"
            "     „Serielles USB-Gerät“ deinstallieren\n"
            "  F) Bootloader-Test: RST-Lötpad am Pro Micro 1 s auf GND,\n"
            "     dann sofort: python scripts\\flash_wxr.py --yes\n"
            "     bzw. python scripts\\flash_ecam.py --yes\n"
        )
        return 1

    print("\n>>> Gerät sichtbar — Fenix Connect → PCBs → Aktualisieren")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
