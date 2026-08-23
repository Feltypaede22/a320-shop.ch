#!/usr/bin/env python3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import serial
from app.services.serial_devices import _parse_panel_line

ports = sys.argv[1:] or ["COM5", "COM6"]
for port in ports:
    print(f"=== {port} ===")
    try:
        h = serial.Serial(port, 115200, timeout=0.15, dsrdtr=False, rtscts=False)
        h.rts = False
        h.dtr = False
        time.sleep(0.2)
        boot: list[str] = []
        t = time.monotonic() + 1.0
        while time.monotonic() < t:
            raw = h.readline()
            if raw:
                boot.append(raw.decode("utf-8", errors="ignore").strip())
        print("boot:", boot[:10])
        h.write(b"VER;\n")
        h.write(b"REQ;\n")
        h.write(b'{"probe":1}\n')
        h.flush()
        time.sleep(0.4)
        probe: list[str] = []
        t = time.monotonic() + 2.0
        while time.monotonic() < t:
            raw = h.readline()
            if raw:
                probe.append(raw.decode("utf-8", errors="ignore").strip())
        print("probe:", probe[:10])
        for line in probe:
            parsed = _parse_panel_line(line)
            if parsed:
                print("  ->", parsed)
        h.close()
    except Exception as exc:
        print("ERR:", exc)
