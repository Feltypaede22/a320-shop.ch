"""Liest den Discovery-Stream und meldet pro Pin die Spannweite (min->max).
Der Pin mit der groessten Spannweite (~voll 0..1023) ist der gedrehte Poti.

Aufruf:  python discover_pins.py [COM17] [sekunden]
"""
import re
import sys
import time

import serial

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM17"
DURATION = float(sys.argv[2]) if len(sys.argv) > 2 else 8.0
LINE_RE = re.compile(r"PIN (A\d+) \(D(\d+)\) = (\d+)")

stats: dict[str, dict] = {}
s = serial.Serial(PORT, 115200, timeout=0.3)
time.sleep(1.0)
s.reset_input_buffer()
print(f"--- Messung laeuft {DURATION:.0f}s auf {PORT}: JETZT den Regler voll hin und her drehen! ---", flush=True)
end = time.time() + DURATION
while time.time() < end:
    raw = s.readline().decode(errors="replace").strip()
    m = LINE_RE.search(raw)
    if not m:
        continue
    name = f"{m.group(1)} (D{m.group(2)})"
    val = int(m.group(3))
    st = stats.setdefault(name, {"min": val, "max": val})
    st["min"] = min(st["min"], val)
    st["max"] = max(st["max"], val)
s.close()

rows = []
for name, st in stats.items():
    rng = st["max"] - st["min"]
    rows.append((rng, name, st["min"], st["max"]))
rows.sort(reverse=True)
print("\n=== Ergebnis (groesste Spannweite zuerst) ===", flush=True)
for rng, name, lo, hi in rows:
    flag = "  <== POTI?" if rng > 600 else ""
    print(f"{name:12s}  Spannweite={rng:4d}  (min={lo:4d} max={hi:4d}){flag}", flush=True)
if rows and rows[0][0] > 600:
    print(f"\n>>> Wahrscheinlicher Poti-Pin: {rows[0][1]}", flush=True)
else:
    print("\n>>> Kein klarer Poti erkannt (alles Rauschen) — Verkabelung/VCC/GND pruefen.", flush=True)
