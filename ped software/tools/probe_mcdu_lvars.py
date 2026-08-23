"""Probe Fenix MCDU LVars for LEDs and brightness."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from SimConnect import SimConnect
from SimConnect.RequestList import Request


def exists(sm: SimConnect, name: str) -> bool:
    req = Request((name.encode(), b"number"), sm, _settable=False, _time=0, _attemps=1)
    return req._deff_test()


def read(sm: SimConnect, name: str) -> float | None:
    req = Request((name.encode(), b"number"), sm, _settable=False, _time=0, _attemps=1)
    if not req._deff_test():
        return None
    return req.value


def main() -> int:
    sm = SimConnect()
    hits: list[tuple[str, float | None]] = []

    suffixes = [
        "FAIL",
        "FM",
        "FM1",
        "FM2",
        "MCDU",
        "IND",
        "RDY",
        "MENU",
        "BRT",
        "DIM",
        "BACKLIGHT",
        "BRIGHTNESS",
        "ANNUN",
        "LIGHT",
        "KEYBOARD",
        "DISPLAY",
        "ANN_FAIL",
        "ANN_FM",
        "ANN_MCDU",
        "ANN_IND",
        "ANN_RDY",
        "ANN_FM1",
        "ANN_FM2",
        "ANN_MENU",
        "KBD_BRIGHTNESS",
        "DISP_BRIGHTNESS",
    ]

    for cdu_index in (1, 2):
        for suffix in suffixes:
            for prefix in (
                f"L:S_CDU{cdu_index}_{suffix}",
                f"L:A_CDU{cdu_index}_{suffix}",
                f"L:H_CDU{cdu_index}_{suffix}",
            ):
                if exists(sm, prefix):
                    hits.append((prefix, read(sm, prefix)))

    print(f"FOUND {len(hits)}")
    for name, value in sorted(hits, key=lambda item: item[0]):
        print(f"{name} = {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
