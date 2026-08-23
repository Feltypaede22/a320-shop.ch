"""Probe likely Fenix MCDU output LVars with readable values."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from SimConnect import SimConnect
from app.services.lvar_client import LvarClient

FOCUSED = [
    "A_CDU1_DISP_BRIGHTNESS",
    "A_CDU1_KBD_BRIGHTNESS",
    "A_CDU1_BACKLIGHT",
    "A_CDU1_BRIGHTNESS",
    "A_CDU1_BRT",
    "A_CDU1_DIM",
    "A_CDU1_ANN_FM",
    "A_CDU1_ANN_FM1",
    "A_CDU1_ANN_FM2",
    "A_CDU1_ANN_FAIL",
    "A_CDU1_ANN_MCDU",
    "A_CDU1_ANN_IND",
    "A_CDU1_ANN_RDY",
    "A_CDU1_ANN_MENU",
    "A_CDU1_FAIL",
    "A_CDU1_FM",
    "A_CDU1_FM1",
    "A_CDU1_FM2",
    "A_CDU1_MCDU",
    "A_CDU1_MENU",
    "A_CDU1_RDY",
    "A_CDU1_IND",
    "H_CDU1_FAIL",
    "H_CDU1_FM",
    "H_CDU1_FM1",
    "H_CDU1_FM2",
    "H_CDU1_MCDU",
    "H_CDU1_IND",
    "H_CDU1_RDY",
    "H_CDU1_DISPLAY",
    "H_CDU1_KEYBOARD",
    "S_CDU1_BRIGHTNESS",
    "S_CDU1_LIGHT",
    "S_CDU1_ANNUN",
    "S_CDU1_ANN_IND",
    "S_CDU1_ANN_RDY",
    "S_CDU1_FAIL",
    "S_CDU1_FM2",
    "S_CDU1_BACKLIGHT",
    "S_CDU1_BRT",
]


def main() -> int:
    sm = SimConnect()
    client = LvarClient(sm)
    print("Focused MCDU LVars:")
    for name in FOCUSED:
        value = client.get(name)
        if value is None:
            continue
        print(f"  L:{name} = {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
