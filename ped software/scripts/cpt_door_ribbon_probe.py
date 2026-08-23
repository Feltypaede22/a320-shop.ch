"""CPT-DOOR Flachband/Poti-Test — liest MAQ A0/A1/A2 von COM17.

Aufruf:  python scripts/cpt_door_ribbon_probe.py [COM17] [Sekunden]

Jeden Poti einmal ganz links (0) und ganz rechts (1023) drehen.
"""
from __future__ import annotations

import re
import sys
import time

import serial

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM17"
DURATION = float(sys.argv[2]) if len(sys.argv) > 2 else 12.0
LINE_RE = re.compile(r"A0:(\d+);A1:(\d+);A2:(\d+)", re.I)

NAMES = ("A0 Capt-Flood", "A1 INTEG", "A2 FO-Flood")
stats = [(1023, 0), (1023, 0), (1023, 0)]

print(f"Verbinde {PORT} — {DURATION:.0f}s: jedes Poti min/max drehen!", flush=True)
ser = serial.Serial(PORT, 115200, timeout=0.3)
time.sleep(0.5)
ser.reset_input_buffer()
ser.write(b"REQ;\n")
ser.flush()
end = time.time() + DURATION
while time.time() < end:
    ser.write(b"REQ;\n")
    line = ser.readline().decode(errors="replace")
    m = LINE_RE.search(line)
    if not m:
        continue
    vals = [int(m.group(i)) for i in range(1, 4)]
    for i, v in enumerate(vals):
        lo, hi = stats[i]
        stats[i] = (min(lo, v), max(hi, v))
    print(f"  A0={vals[0]:4d}  A1={vals[1]:4d}  A2={vals[2]:4d}", flush=True)
ser.close()

print("\n=== Spannweite (Ziel: min~0 max~1023 pro Poti) ===", flush=True)
for name, (lo, hi) in zip(NAMES, stats):
    span = hi - lo
    ok = "OK" if span > 600 else "SCHWACH/RAUSCHEN"
    print(f"  {name:16s}  min={lo:4d}  max={hi:4d}  span={span:4d}  {ok}", flush=True)

print(
    "\nPinbelegung Pro Micro (CPT-DOOR): "
    "A0=D18 Capt-Flood | A1=D19 INTEG | A2=D20 FO-Flood | "
    "BL=D9 | SR Latch/Clock/Data = D14/D15/D16",
    flush=True,
)
print("Details: config/hardware/cpt_door_ribbon_pinout.json", flush=True)
