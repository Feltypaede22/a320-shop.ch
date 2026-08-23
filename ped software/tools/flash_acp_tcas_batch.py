#!/usr/bin/env python3
"""ACP (CPT+FO) + TCAS nacheinander flashen — mehrere Bootloader-Versuche."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.pro_micro_flasher import ProMicroFlasher

TARGETS = (
    ("COM43", "acp", ROOT / "firmware-acp" / ".pio" / "build" / "promicro16" / "firmware.hex"),
    ("COM44", "acp_fo", ROOT / "firmware-acp" / ".pio" / "build" / "promicro16_fo" / "firmware.hex"),
    ("COM49", "tcas", ROOT / "firmware-tcas" / ".pio" / "build" / "promicro16" / "firmware.hex"),
)


def flash_one(flasher: ProMicroFlasher, port: str, profile: str, hex_path: Path) -> bool:
    label = f"{profile}@{port}"
    if not hex_path.is_file():
        print(f"[SKIP] {label}: HEX fehlt — zuerst pio run", flush=True)
        return False

    for attempt in range(1, 4):
        print(f"\n=== {label} Versuch {attempt}/3 ===", flush=True)
        flasher._release_serial_port(port)
        time.sleep(0.4)
        ok_bl, bl_msg = flasher.double_reset_to_bootloader(port)
        print(f"Bootloader: {bl_msg}", flush=True)
        time.sleep(0.5 if ok_bl else 1.0)

        ok, msg = flasher.flash_hex(
            hex_path,
            port,
            live_output=True,
            quick_recovery=True,
            fast_bootloader=True,
        )
        print(msg, flush=True)
        if ok:
            print(f"[OK] {label} geflasht.", flush=True)
            time.sleep(2.0)
            return True
        time.sleep(1.5)

    print(f"[FAIL] {label} nach 3 Versuchen.", flush=True)
    return False


def main() -> int:
    flasher = ProMicroFlasher(ROOT)
    ok_all = True
    for port, profile, hex_path in TARGETS:
        if not flash_one(flasher, port, profile, hex_path):
            ok_all = False
    if ok_all:
        print("\nFERTIG — alle Panels geflasht. USB 5 s abziehen, Panel Hub starten.", flush=True)
        return 0
    print("\nTEILWEISE/FEHLGESCHLAGEN — betroffene USB-Kabel kurz ziehen und Skript erneut.", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
