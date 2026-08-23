"""ECAM Ausgangs-Hardwaretest ohne Fenix-App."""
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
HOLD_SEC = 8


def _read_lines(ser: serial.Serial, seconds: float) -> str:
    buf = b""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        chunk = ser.read(512)
        if chunk:
            buf += chunk
    return buf.decode("utf-8", "replace")


def _send(ser: serial.Serial, cmd: str, label: str) -> None:
    print(f"\n-> {label}")
    print(f"   {cmd.strip()}")
    ser.write((cmd + "\n").encode("utf-8"))
    ser.flush()


def main() -> int:
    try:
        ser = serial.Serial(PORT, 115200, timeout=0.3, dsrdtr=False, rtscts=False)
    except Exception as exc:
        print(f"FEHLER: {PORT} nicht oeffenbar: {exc}")
        print("Fenix-App schliessen und erneut versuchen.")
        return 1

    ser.dtr = False
    time.sleep(0.5)
    ser.reset_input_buffer()

    print(f"=== ECAM PWM/LED Diagnose auf {PORT} ===")
    print("App geschlossen? Panel direkt beobachten!\n")

    _send(ser, "VER;", "Firmware")
    ident = _read_lines(ser, 1.0).strip()
    print(f"   Antwort: {ident or '(keine)'}")

    print(
        "\n[1] PWMTEST (Firmware) — Pin 5/6 einzeln HIGH/LOW, ~20 s.\n"
        "    Notiere bei welcher Meldung etwas leuchtet.\n"
    )
    ser.reset_input_buffer()
    _send(ser, "PWMTEST;", "PWMTEST starten")
    pwmtest = _read_lines(ser, 22.0)
    for line in pwmtest.splitlines():
        line = line.strip()
        if line:
            print(f"   {line}")

    tests = [
        ("PWM AN:5 BL:6", "BL:255;AN:255;"),
        ("Main-Backlight LED3 (bits 16-23)", mask_to_led_command(0x00FF0000, bl=255, an=255)),
        ("Switching LED4 (bits 24-27)", mask_to_led_command(0x0F000000, bl=255, an=255)),
        ("Korry 0-13 + alle Backlights", mask_to_led_command(0x0FFF3FFF, bl=255, an=255)),
        ("Aus", "BL:0;AN:0;LED1:00000000;LED2:00000000;LED3:00000000;LED4:00000000;"),
    ]

    for idx, (label, cmd) in enumerate(tests, start=2):
        print(f"\n[{idx}] {label} ({HOLD_SEC} s)")
        _send(ser, cmd, label)
        time.sleep(HOLD_SEC)

    ser.close()

    print("\n=== Auswertung ===")
    print("- Leuchtet bei PWMTEST 'beide LOW' aber nicht bei 'beide HIGH'?")
    print("  -> aktiv-low Treiber: PWM_ACTIVE_LOW auf 1 setzen und neu flashen.")
    print("- Leuchtet nur 'AN:5 HIGH' oder nur 'BL:6 HIGH'?")
    print("  -> ein Kanal ok, anderer defekt oder vertauscht.")
    print("- Gar nichts bei PWMTEST, aber Tasten ok?")
    print("  -> Pin 5/6 nicht bis LED-Treiber durchgeschaltet (Loetstelle/Platine).")
    print("- Multimeter Pin 5/6 vs GND waehrend HIGH-Phase: ~5V erwartet.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
