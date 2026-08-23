"""Überwacht USB — meldet sofort wenn Pro Micro (VID 1B4F) oder neuer COM-Port erscheint."""
from __future__ import annotations

import json
import subprocess
import sys
import time

POLL_SECONDS = 1.0


def _powershell_json(script: str) -> object | None:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=flags,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        return json.loads(proc.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, ValueError):
        return None


def _snapshot() -> tuple[frozenset[str], frozenset[str]]:
    com_payload = _powershell_json(
        r"$p = Get-ItemProperty 'HKLM:\HARDWARE\DEVICEMAP\SERIALCOMM' -EA SilentlyContinue; "
        r"if (-not $p) { '[]' } else { "
        r"$p.PSObject.Properties | ? { $_.Name -notmatch '^PS' } | % { $_.Value } | ConvertTo-Json -Compress }"
    )
    if isinstance(com_payload, str):
        com_ports = {com_payload.strip().upper()} if com_payload.strip() else set()
    elif isinstance(com_payload, list):
        com_ports = {str(x).strip().upper() for x in com_payload if str(x).strip()}
    else:
        com_ports = set()

    usb_payload = _powershell_json(
        r"Get-PnpDevice -PresentOnly -EA SilentlyContinue | "
        r"? { $_.InstanceId -match 'VID_1B4F|VID_2341' } | "
        r"% { $_.FriendlyName + ' | ' + $_.InstanceId } | ConvertTo-Json -Compress"
    )
    if isinstance(usb_payload, str):
        usb_devices = {usb_payload.strip()} if usb_payload.strip() else set()
    elif isinstance(usb_payload, list):
        usb_devices = {str(x).strip() for x in usb_payload if str(x).strip()}
    else:
        usb_devices = set()

    return frozenset(com_ports), frozenset(usb_devices)


def main() -> int:
    print("USB-Wächter — Panel am Hub ein-/ausstecken (Strg+C beenden)")
    print("Erwartung bei funktionierendem USB-Datenkabel:")
    print("  → USB-Gerät VID_1B4F erscheint")
    print("  → neuer COM-Port (z.B. COM26)")
    print()

    last_com, last_usb = _snapshot()
    print(f"Start: COM={sorted(last_com) or ['—']}, USB-Arduino={len(last_usb)}")

    while True:
        time.sleep(POLL_SECONDS)
        com_ports, usb_devices = _snapshot()
        new_com = com_ports - last_com
        gone_com = last_com - com_ports
        new_usb = usb_devices - last_usb
        gone_usb = last_usb - usb_devices

        if new_usb:
            print(f"\n>>> USB ERKANNT: {new_usb}")
        if gone_usb:
            print(f"\n<<< USB WEG: {gone_usb}")
        if new_com:
            print(f"\n>>> NEUER COM-PORT: {sorted(new_com)}")
        if gone_com:
            print(f"\n<<< COM-PORT WEG: {sorted(gone_com)}")

        if new_usb or new_com:
            print("    → jetzt: python scripts/scan_com_ports.py")

        last_com, last_usb = com_ports, usb_devices


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nBeendet.")
        raise SystemExit(0)
