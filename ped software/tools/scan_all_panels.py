#!/usr/bin/env python3
"""Alle Pro-Micro-COMs: IDENT/Firmware-Probe."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from serial.tools import list_ports

from tools.acp_com_probe import probe_port


def main() -> int:
    print("=== Pro Micro ===")
    ports: list[str] = []
    for p in sorted(list_ports.comports(), key=lambda x: x.device):
        if (p.vid or 0) not in (0x1B4F, 0x2341):
            continue
        ports.append(p.device)
        print(f"{p.device}  SN={p.serial_number}")

    print("\n=== Probe ===")
    for port in ports:
        try:
            from app.services.serial_devices import pro_micro_port_mode

            mode = pro_micro_port_mode(port, fast=True)
        except Exception:
            mode = "?"
        ok, sample = probe_port(port, listen_s=2.0)
        tag = "OK" if ok else "FAIL"
        print(f"\n{port} mode={mode} probe={tag}")
        if sample.strip():
            for line in sample.splitlines()[:4]:
                print(f"  {line[:120]}")
        time.sleep(0.2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
