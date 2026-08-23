"""Scannt COM-Ports nach ECAM/Pro-Micro-Firmware (Registry, WMI, breiter Scan)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.serial_devices import diagnose_com_ports, list_serial_ports, probe_panel_name


def main() -> int:
    devices = list_serial_ports(wide_fallback=True)
    print(f"Erkannte COM-Ports: {len(devices)}")
    bootloader_ports: list[str] = []
    for device in devices:
        vid = f"{device.vid:04X}" if device.vid else "----"
        pid = f"{device.pid:04X}" if device.pid else "----"
        print(
            f"  {device.port}  {device.description}  "
            f"VID={vid} PID={pid}  [{device.controller}]"
        )
        if device.vid == 0x1B4F and device.pid == 0x9206:
            bootloader_ports.append(device.port)
        if device.vid == 0x2341 and device.pid in (0x0036, 0x0037, 0x8036, 0x8037):
            bootloader_ports.append(device.port)

    if bootloader_ports:
        print(
            "\nBootloader erkannt auf "
            + ", ".join(bootloader_ports)
            + " — VORSICHT: COM-Port != Panel! Fenix Connect / pcbs.json prüfen, "
            "dann im Tab „Pro Micro Flash“ das richtige Panel wählen."
        )

    print("\nScanne offene Ports auf Firmware-Antwort...")
    hits: list[tuple[str, str]] = []
    for device in devices:
        panel = probe_panel_name(device.port, timeout=1.5)
        if panel:
            hits.append((device.port, panel))

    if hits:
        print("\nTREFFER:")
        for port, line in hits:
            print(f"  {port}: {line}")
        return 0

    print("\nKEIN Panel gefunden.")
    _lines, summary = diagnose_com_ports()
    print(summary)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
