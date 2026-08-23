#!/usr/bin/env python3
"""Alle Pro-Micro-COMs nach ACP IDENT scannen."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from serial.tools import list_ports

from tools.acp_com_probe import probe_port

KNOWN = {
    "7&19554147&0&3": "TCAS",
    "7&19554147&0&4": "ACP-FO?",
    "7&19554147&0&1": "CPT-DOOR",
    "7&2C0EF1EC&0&3": "RMP-CPT",
    "7&2C0EF1EC&0&4": "RMP-FO",
}


def main() -> int:
    print("=== Pro Micro Scan ===")
    ports = []
    for p in list_ports.comports():
        if (p.vid or 0) not in (0x1B4F, 0x2341):
            continue
        sn = (p.serial_number or "").strip()
        hint = KNOWN.get(sn, "?")
        ports.append(p.device)
        print(f"{p.device}  SN={sn}  ({hint})")

    print("\n=== ACP IDENT Probe ===")
    for port in sorted(ports):
        try:
            ok, sample = probe_port(port, listen_s=1.5)
            tag = "ACP?" if ok and "ACP" in sample.upper() else ("OK" if ok else "FAIL")
            print(f"{port}: {tag}")
            if sample.strip():
                for line in sample.splitlines()[:2]:
                    print(f"  {line[:100]}")
        except Exception as exc:
            print(f"{port}: ERROR {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
