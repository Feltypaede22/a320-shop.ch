"""Kurztest: ECAM Serial COM24 — Probe + 5s auf Tasten warten."""
from __future__ import annotations

import sys
import time

import serial

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM24"


def main() -> int:
    try:
        ser = serial.Serial(PORT, 115200, timeout=0.3)
    except Exception as exc:
        print(f"COM offen? App schliessen. Fehler: {exc}")
        return 1

    time.sleep(0.2)
    ser.reset_input_buffer()
    ser.write(b'{"probe":1}\n')
    time.sleep(0.4)
    print(f"=== {PORT} — druecke jetzt ECAM-Tasten (5s) ===")
    deadline = time.time() + 5.0
    count = 0
    isr_value = None
    while time.time() < deadline:
        line = ser.readline().decode("utf-8", errors="replace").strip()
        if line:
            count += 1
            print(line)
            if '"isr"' in line:
                try:
                    import json
                    isr_value = json.loads(line).get("isr")
                except Exception:
                    pass
    ser.close()
    if isr_value is not None:
        print(f"=== ISR-Rohwert: {isr_value} (0x{isr_value:08X}) ===")
        active = bin(isr_value & 0xFFFFFFFF).count("1")
        if active > 4:
            print(f"WARNUNG: {active} Bits aktiv im Leerlauf — Shift-Register prüfen")
        elif active == 0:
            print("OK: Keine Taste gedrueckt (idle)")
    print(f"=== {count} Zeilen empfangen ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
