#!/usr/bin/env python3
"""Wartet auf Pro-Micro-Panels und bindet sie in Fenix Connect."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    from app.services.pcb_manager import PcbManager
    from app.services.serial_devices import diagnose_com_ports, list_serial_ports, probe_panel_name

    manager = PcbManager(ROOT / "data" / "pcbs.json")
    known = [b.usb_serial for b in manager.boards if b.usb_serial]
    extra = [b.last_serial_port for b in manager.boards if b.last_serial_port]

    print("Warte auf USB-Panels (Ctrl+C zum Abbrechen)...", flush=True)
    print("Panels nacheinander direkt am PC einstecken.", flush=True)

    deadline = time.monotonic() + 120.0
    last_count = -1
    while time.monotonic() < deadline:
        manager._ports_cache = None
        ports = list_serial_ports(
            known_usb_serials=known,
            extra_ports=extra,
            wide_fallback=True,
        )
        if len(ports) != last_count:
            last_count = len(ports)
            if ports:
                print(f"\n{len(ports)} Port(s) gefunden:", flush=True)
                for device in ports:
                    panel = probe_panel_name(device.port, timeout=1.5)
                    print(
                        f"  {device.port}  {device.description}  "
                        f"panel={panel or '?'}  usb={device.usb_serial or '-'}",
                        flush=True,
                    )
            else:
                print(".", end="", flush=True)

        if ports:
            manager.reconcile_ports_now()
            connected = manager.connected_boards()
            if connected:
                print("\nOnline in Fenix Connect:", flush=True)
                for board in connected:
                    print(
                        f"  {board.name} -> {board.serial_port} ({board.module_serial})",
                        flush=True,
                    )
                return 0

        time.sleep(1.0)

    print("\nTimeout — kein Panel erkannt.", flush=True)
    _lines, summary = diagnose_com_ports()
    print(summary, flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
