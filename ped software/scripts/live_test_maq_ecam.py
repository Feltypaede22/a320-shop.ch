"""Live-Test Feltypaede ECAM — IDENT, Status, Tasten-Edges."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.feltypaede_ecam_protocol import (  # noqa: E402
    is_feltypaede_ident_line,
    is_feltypaede_status_line,
    parse_feltypaede_firmware_label,
    parse_ident_panel,
    parse_input_mask,
    parse_pot_values,
)

try:
    import serial
except ImportError:
    print("pyserial fehlt")
    raise SystemExit(1)

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM31"
SECONDS = int(sys.argv[2]) if len(sys.argv) > 2 else 12


def main() -> int:
    try:
        ser = serial.Serial(PORT, 115200, timeout=0.2, dsrdtr=False, rtscts=False)
    except Exception as exc:
        print(f"FEHLER: {PORT} nicht oeffenbar: {exc}")
        print("Fenix-App schliessen und erneut starten.")
        return 1

    ser.dtr = False
    time.sleep(0.2)
    ser.reset_input_buffer()
    print(f"=== Live-Test {PORT} — ECAM-Tasten/Potis bewegen ({SECONDS}s) ===")

    deadline = time.time() + SECONDS
    last_req = 0.0
    last_mask: int | None = None
    line_count = 0

    while time.time() < deadline:
        now = time.time()
        if now - last_req >= 1.0:
            ser.write(b"REQ;\n")
            ser.flush()
            last_req = now

        raw = ser.readline()
        if not raw:
            continue
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        line_count += 1
        stamp = time.strftime("%H:%M:%S")

        if is_feltypaede_ident_line(line):
            panel = parse_ident_panel(line)
            fw = parse_feltypaede_firmware_label(line)
            print(f"[{stamp}] IDENT panel={panel} fw=Feltypaede {fw}")
            continue

        if is_feltypaede_status_line(line):
            mask = parse_input_mask(line) or 0
            pots = parse_pot_values(line)
            active = [bit for bit in range(32) if (mask >> bit) & 1]
            print(f"[{stamp}] STATUS mask=0x{mask:08X} active={active} pots={pots}")
            if last_mask is not None:
                changed = last_mask ^ mask
                for bit in range(32):
                    if (changed >> bit) & 1:
                        state = "PRESS" if (mask >> bit) & 1 else "RELEASE"
                        print(f"         EDGE InputShifter:{bit} {state}")
            last_mask = mask
            continue

        print(f"[{stamp}] RAW {line[:120]}")

    ser.close()
    print(f"=== Ende: {line_count} Zeilen ===")
    if last_mask is None:
        print("Kein IN1-Status — keine Eingabe erkannt (Taste/Poti bewegen?).")
        return 2
    active_idle = bin(last_mask).count("1")
    if active_idle == 0:
        print("OK: Letzter Stand Leerlauf (mask=0).")
    else:
        print(f"Hinweis: {active_idle} Bit(s) im letzten Stand noch aktiv.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
