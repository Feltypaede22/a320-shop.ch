"""Backlight-Hardwarediagnose PED-ECAM-SW (App geschlossen)."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.feltypaede_ecam_protocol import mask_to_led_command  # noqa: E402

try:
    import serial
except ImportError:
    print("pyserial fehlt")
    raise SystemExit(1)

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM15"


def _read_lines(ser: serial.Serial, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        chunk = ser.read(512)
        if chunk:
            for line in chunk.decode("utf-8", "replace").splitlines():
                line = line.strip()
                if line:
                    print(f"   {line}")


def main() -> int:
    try:
        ser = serial.Serial(PORT, 115200, timeout=0.3, dsrdtr=False, rtscts=False)
    except Exception as exc:
        print(f"FEHLER: {PORT}: {exc}")
        return 1

    ser.dtr = False
    time.sleep(0.5)
    ser.reset_input_buffer()

    print(f"=== Backlight-Diagnose {PORT} ===")
    print("WICHTIG: Backlight-LEDs brauchen +12V Versorgung auf der Platine!")
    print("Beobachte Panel-Beleuchtung (nicht Korry-LEDs oben).\n")

    print("[BLSCAN] Firmware testet Pin5/Pin6, LED3/LED4, einzelne Bits (~40s)")
    ser.write(b"BLSCAN;\n")
    ser.flush()
    _read_lines(ser, 42.0)

    extra = [
        ("Pin6 BL + nur Main-BL", mask_to_led_command(0x00FF0000, bl=255, an=0)),
        ("Pin5 AN + nur Main-BL", mask_to_led_command(0x00FF0000, bl=0, an=255)),
    ]
    for label, cmd in extra:
        print(f"\n[{label}] 6s — {cmd.strip()}")
        ser.write((cmd + "\n").encode("utf-8"))
        ser.flush()
        time.sleep(6)

    ser.write(b"BL:0;AN:0;LED1:00000000;LED2:00000000;LED3:00000000;LED4:00000000;\n")
    ser.flush()
    ser.close()

    print("\n=== Bitte notieren ===")
    print("1. Leuchtete bei T1/T2/T4 etwas? (Panel-Backlight unten)")
    print("2. Leuchtete bei T3 einzelne Bits? (welches?)")
    print("3. Leuchtete bei T5 (LED2=FF)? -> nur 2 Shifter verkabelt")
    print("4. Leuchtete nur mit AN:255 aber nicht BL:255? -> Pin6 defekt, OE auf Pin5")
    print("5. Gar nie Backlight: +12V pruefen, U4 SDO->SDI Kette, Pin6 bis BACKLIGHT_BRT")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
