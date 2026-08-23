"""Full MCDU hardware test: cduhub init + text + LEDs + brightness."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import hid

from app.models.mcdu import COLOR_GREEN, COLOR_WHITE, MCDUFrame
from app.models.mcdu_lamps import McduLampState
from app.services.winwing_mcdu import WinwingMcduController
from app.services.winwing_mcdu_protocol import DISPLAY_INIT_F0_PACKETS


def main() -> int:
    path = None
    for entry in hid.enumerate(0x4098, 0):
        if entry.get("product_id") == 0xBB36:
            path = entry["path"]
            break

    if not path:
        print("Kein Winwing MCDU CAPTAIN gefunden.")
        return 1

    device = hid.device()
    device.open_path(path)
    print("Verbunden (hidapi):", path.decode(errors="replace"))

    def write_report(packet: bytes) -> None:
        written = device.write(packet)
        if written < 0:
            raise OSError(f"write failed ({written})")

    controller = WinwingMcduController(write_report=write_report)

    print("1/4 Helligkeit max…")
    controller.apply_backlight_state(keyboard=255, display=255, leds=255, force=True)

    print("2/4 F0-Init (17 Pakete, cduhub)…")
    for packet in DISPLAY_INIT_F0_PACKETS:
        write_report(packet)
    time.sleep(0.15)

    print("3/4 Vollbild-Text…")
    frame = MCDUFrame.blank()
    for row in range(14):
        text = f"ZEILE {row + 1:02d} FENIX MCDU TEST"
        for col, char in enumerate(text[:24]):
            frame.set_char(row, col, char, color=COLOR_GREEN if row == 0 else COLOR_WHITE)
    reports = controller.update_screen(frame, force=True)
    print(f"   {reports} F2-Pakete gesendet")

    print("4/4 LEDs (FAIL + FM1 an)…")
    controller.apply_lamps(
        McduLampState(fail=True, fm1=True),
        force=True,
    )

    print()
    print("=== PRÜFE JETZT AM MCDU ===")
    print("- Zeile 1 grün: 'ZEILE 01 FENIX MCDU TEST'")
    print("- Weitere Zeilen weiß")
    print("- FAIL + FM1 LEDs leuchten")
    print("- Helligkeit maximal")
    print()
    print("Wenn nur 'Winwing' sichtbar ist:")
    print("  -> POWER-ONLY USB-C Port zusätzlich anschließen")
    print("  -> App schließen, USB kurz trennen, Test erneut")
    print()
    print("Warte 15 Sekunden…")
    time.sleep(15)

    controller.power_off()
    device.close()
    print("Fertig.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
