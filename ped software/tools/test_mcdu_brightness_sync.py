"""Test MCDU brightness packets + live Fenix LVar sync."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import hid
from SimConnect import SimConnect

from app.services.lvar_client import LvarClient
from app.services.mcdu_brightness import read_brightness_state
from app.services.winwing_mcdu import WinwingMcduController


def main() -> int:
    path = None
    for entry in hid.enumerate(0x4098, 0):
        if entry.get("product_id") == 0xBB36:
            path = entry["path"]
            break
    if not path:
        print("Kein MCDU gefunden")
        return 1

    device = hid.device()
    device.open_path(path)
    controller = WinwingMcduController(write_report=device.write)

    sm = SimConnect()
    lvars = LvarClient(sm)

    print("1) Hardware-Test: dim -> hell -> dim")
    for label, percent in (("dim", 15), ("hell", 100), ("dim", 15)):
        state = (percent, percent, 100.0)
        display, keyboard, leds = controller.brightness_from_percent(state[0], state[2])
        controller.apply_backlight_state(
            keyboard=keyboard,
            display=display,
            leds=leds,
            force=True,
        )
        print(f"  {label}: {percent}%")
        time.sleep(2)

    print("2) Fenix-Sync 10s — BRT/DIM im Simulator drücken")
    for _ in range(20):
        state = read_brightness_state(lvars, cdu_index=1)
        if state:
            display, keyboard, annun = state
            d, k, l = controller.brightness_from_percent(display, annun)
            controller.apply_backlight_state(keyboard=k, display=d, leds=l)
            print(f"  Fenix: display={display:.1f}% keyboard={keyboard:.1f}%")
        time.sleep(0.5)

    device.close()
    print("Fertig")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
