"""Live-Rohwert-Monitor fuer FLOOD-LT-Potis (COM17).
App MUSS geschlossen sein (sonst ist der Port belegt).

Aufruf:  python floodlt_monitor.py
Beenden: Strg+C

So testest du die Verdrahtung:
  - Poti langsam GANZ nach rechts drehen -> Wert muss ruhig auf ~1023 steigen und HALTEN.
  - Poti GANZ nach links -> ruhig auf ~0 und HALTEN.
  - Wenn der Wert ohne Drehen zufaellig springt ODER nie 0/1023 erreicht:
    -> Aussenpins haengen NICHT korrekt an +5V und GND.
"""
import json
import sys
import time

try:
    import serial  # pyserial
except ImportError:
    print("pyserial fehlt. Installiere mit:  pip install pyserial")
    sys.exit(1)

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM17"
BAUD = 115200

latest: dict[str, int] = {}

try:
    ser = serial.Serial(PORT, BAUD, timeout=0.2)
except Exception as exc:
    print(f"Kann {PORT} nicht oeffnen: {exc}")
    print("-> Ist die Fenix-Connect-App noch offen? Bitte schliessen.")
    sys.exit(1)

print(f"Lese {PORT} @ {BAUD}. Strg+C zum Beenden.\n")
ser.write(b'{"probe":1}\n')

last_print = 0.0
try:
    while True:
        line = ser.readline().decode("utf-8", errors="ignore").strip()
        if line:
            try:
                obj = json.loads(line)
                dev = obj.get("device")
                val = obj.get("value")
                if dev is not None and val is not None:
                    latest[dev] = int(val)
            except (json.JSONDecodeError, ValueError, TypeError):
                pass
        now = time.time()
        if now - last_print >= 0.15 and latest:
            parts = []
            for dev in sorted(latest):
                raw = latest[dev]
                bar = "#" * int(raw / 1023 * 30)
                parts.append(f"{dev:10s} {raw:4d} |{bar:<30}|")
            sys.stdout.write("\r" + "   ".join(parts) + "   ")
            sys.stdout.flush()
            last_print = now
except KeyboardInterrupt:
    print("\nBeendet.")
finally:
    ser.close()
