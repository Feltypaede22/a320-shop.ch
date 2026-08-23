"""CPT-DOOR Backlight-Hardwaretest — Fenix Connect vorher schliessen!

Captain/FO haben keinen eigenen Treiber — alles vom Shift-Register + 5916 am CPT-DOOR
ueber das Flachband.

Aufruf:
  python scripts/cpt_door_bl_test.py [COM17] [Sekunden]
  python scripts/cpt_door_bl_test.py COM17 --walk   # jedes LED1-Bit einzeln testen
"""
from __future__ import annotations

import sys
import time

import serial

args = [a for a in sys.argv[1:] if a]
PORT = "COM17"
DURATION = 10.0
WALK = False
for a in args:
    if a == "--walk":
        WALK = True
    elif a.replace(".", "", 1).isdigit():
        DURATION = float(a)
    else:
        PORT = a

CMD_OFF = b"LED1:00000000;LED2:00000000;BL:0;\n"


def send(ser: serial.Serial, led1: int, bl: int) -> None:
    bits = "".join(str((led1 >> i) & 1) for i in range(7, -1, -1))
    cmd = f"LED1:{bits};LED2:00000000;BL:{bl};\n".encode()
    ser.write(cmd)
    ser.flush()


print(f"Verbinde {PORT} — Fenix Connect aus!", flush=True)
ser = serial.Serial(PORT, 115200, timeout=0.3)
time.sleep(0.5)
ser.reset_input_buffer()

if WALK:
    print("\n=== Bit-Walk: welches Panel leuchtet bei welchem Bit? ===", flush=True)
    print("LED1-Bit | Pattern | BL=255 je 3s\n", flush=True)
    for bit in range(8):
        val = 1 << bit
        bits = "".join(str((val >> i) & 1) for i in range(7, -1, -1))
        print(f"  Bit {bit}  LED1={bits}  (0x{val:02X})", flush=True)
        send(ser, val, 255)
        time.sleep(3.0)
    send(ser, 0, 0)
    print(
        "\nNotiere: Bit X = CPT-DOOR / Captain / FO?\n"
        "Nur Door-Panel reagiert → SR/PWM-Leitungen fehlen im Flachband zu Captain/FO.",
        flush=True,
    )
else:
    print(f"Backlight AN fuer {DURATION:.0f}s — LED1=0xFF BL=255", flush=True)
    send(ser, 0xFF, 255)
    time.sleep(DURATION)
    ser.write(CMD_OFF)
    ser.flush()
    print(
        "\nAuswertung:\n"
        "  • Nur CPT-DOOR leuchtet → Flachband hat Poti-Leitungen, aber SR/PWM\n"
        "    nicht auf Ribbon-Stecker Door→Captain→FO durch (PCB-Passthrough).\n"
        "  • Alle 3 Panels → Ribbon-Verdrahtung OK.\n"
        "  Bit-Zuordnung: python scripts/cpt_door_bl_test.py COM17 --walk\n"
        "  Details: config/hardware/cpt_door_ribbon_pinout.json",
        flush=True,
    )

ser.close()
