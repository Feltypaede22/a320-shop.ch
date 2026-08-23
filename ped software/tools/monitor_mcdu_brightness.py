"""Monitor Fenix MCDU brightness LVars — press BRT/DIM while this runs."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from SimConnect import SimConnect
from SimConnect.RequestList import Request

CANDIDATES = [
    "L:H_CDU1_DISPLAY",
    "L:H_CDU1_KEYBOARD",
    "L:A_CDU1_KBD_BRIGHTNESS",
    "L:A_CDU1_BACKLIGHT",
    "L:A_CDU1_DISP_BRIGHTNESS",
    "L:N_CDU1_BRIGHT",
    "L:N_CDU1_BRIGHTNESS",
    "L:N_BRIGHTNESS_ANNUNCIATORS",
    "L:S_CDU1_LIGHT",
]


def main() -> int:
    sm = SimConnect()
    handles: dict[str, Request] = {}
    for name in CANDIDATES:
        req = Request((name.encode(), b"number"), sm, _settable=False, _time=0, _attemps=1)
        if req._deff_test():
            handles[name] = req

    print("Monitoring brightness LVars for 15s — press BRT/DIM in Fenix now.")
    last: dict[str, float] = {}
    for _ in range(30):
        for name, req in handles.items():
            value = req.value
            if value is None:
                continue
            if last.get(name) != value:
                print(f"{name} = {value}")
                last[name] = float(value)
        time.sleep(0.5)
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
