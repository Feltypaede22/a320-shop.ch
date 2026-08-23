"""Kompletter ECAM-Diagnoselauf auf einem COM-Port.

Fuehrt nacheinander alle relevanten Firmware-Scans aus:
- VER/REQ (Ident + Status)
- DIAG
- HWSCAN
- BLTEST
- PWMTEST
- BLSCAN
- PINSCAN
"""
from __future__ import annotations

import sys
import time

import serial

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM28"


def _drain_lines(ser: serial.Serial, seconds: float) -> list[str]:
    end = time.monotonic() + seconds
    lines: list[str] = []
    while time.monotonic() < end:
        raw = ser.readline().decode("utf-8", errors="replace").strip()
        if raw:
            stamp = time.strftime("%H:%M:%S")
            line = f"[{stamp}] {raw}"
            print(line)
            lines.append(line)
    return lines


def main() -> int:
    try:
        ser = serial.Serial(PORT, 115200, timeout=0.35, dsrdtr=False, rtscts=False)
    except Exception as exc:
        print(f"FEHLER: {PORT} konnte nicht geoeffnet werden: {exc}")
        return 1

    ser.dtr = False
    time.sleep(0.4)
    ser.reset_input_buffer()

    print(f"=== ECAM FULL SCAN START ({PORT}) ===")
    steps: list[tuple[str, float, str]] = [
        ("VER;\nREQ;\n", 2.0, "IDENT + Baseline Status"),
        ("DIAG;\n", 8.0, "Allgemeiner LED/Input-Test"),
        ("HWSCAN;\n", 26.0, "Shift-Register Kette U2/U3/U4/U7"),
        ("BLTEST;\n", 46.0, "Backlight-Logikvarianten"),
        ("PWMTEST;\n", 24.0, "Pin5/Pin6 PWM/OE"),
        ("BLSCAN;\n", 45.0, "Backlight Main/Switching Scan"),
        ("PINSCAN;\n", 34.0, "OE-Pin-Finder"),
    ]

    all_lines: list[str] = []
    for payload, wait_s, label in steps:
        print(f"\n--- STEP: {label} ---")
        ser.write(payload.encode("utf-8"))
        ser.flush()
        all_lines.extend(_drain_lines(ser, wait_s))

    ser.write(b"BL:0;AN:0;LED1:00000000;LED2:00000000;LED3:00000000;LED4:00000000;\n")
    ser.flush()
    time.sleep(0.2)
    ser.close()

    print("\n=== ECAM FULL SCAN DONE ===")
    print(f"Zeilen gesamt: {len(all_lines)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

