"""Flaps Hall (ACP) — Kalibrierung raw → Fenix L:S_FC_FLAPS (0 … 4)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.services.hall_cal import (
    MIN_RAW_SPAN,
    endpoints_plausible,
    map_endpoints_to_sim as _map_endpoints,
    quantize_detent,
    raw_adc_plausible,
)

_log = logging.getLogger(__name__)

DEFAULT_CAL_PATH = Path("config/hardware/flaps_cal.json")

# HubHop / Fenix: flaps detent switch 0=UP … 4=FULL
FENIX_LVAR = "L:S_FC_FLAPS"
SIM_MIN = 0.0
SIM_MAX = 4.0


def cal_path(base_dir: str | Path | None = None) -> Path:
    root = Path(base_dir or Path.cwd())
    return root / DEFAULT_CAL_PATH


def default_cal() -> dict[str, Any]:
    return {
        "module_name": "ACP",
        "device": "ACP1-MUX2",
        "mapping": "PED-ACP1-SW-FLAPS",
        "fenix_lvar": FENIX_LVAR,
        "fenix_hevents": [
            "H:PED_FLAPS_UP",
            "H:PED_FLAPS_1",
            "H:PED_FLAPS_2",
            "H:PED_FLAPS_3",
            "H:PED_FLAPS_FULL",
        ],
        "raw_up": None,
        "raw_full": None,
        "sim_up": SIM_MIN,
        "sim_full": SIM_MAX,
        "invert": False,
        "quantize_detents": True,
        "note": (
            "Hall ohne Anschlag (ACP Flaps): UP und FULL manuell speichern. "
            f"Fenix {FENIX_LVAR} = 0 … 4 (UP, 1, 2, 3, FULL)"
        ),
    }


def load_cal(base_dir: str | Path | None = None) -> dict[str, Any]:
    path = cal_path(base_dir)
    if not path.is_file():
        return default_cal()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return default_cal()
        out = default_cal()
        out.update(data)
        if not cal_is_valid(out):
            out["raw_up"] = None
            out["raw_full"] = None
        return out
    except Exception as exc:
        _log.warning("flaps_cal load failed: %s", exc)
        return default_cal()


def save_cal(data: dict[str, Any], base_dir: str | Path | None = None) -> Path:
    path = cal_path(base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    merged = default_cal()
    merged.update(data)
    if not cal_is_valid(merged):
        raise ValueError(
            "Flaps-Kalibrierung ungültig — UP/FULL raw plausibel und "
            f"min. {MIN_RAW_SPAN} ADC Abstand nötig."
        )
    path.write_text(
        json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return path


def cal_is_valid(cal: dict[str, Any] | None) -> bool:
    if not cal:
        return False
    r0 = cal.get("raw_up")
    r1 = cal.get("raw_full")
    if r0 is None or r1 is None:
        return False
    try:
        return endpoints_plausible(int(r0), int(r1))
    except (TypeError, ValueError):
        return False


def map_raw_to_sim(raw: int, cal: dict[str, Any] | None) -> float | None:
    if not cal_is_valid(cal):
        return None
    assert cal is not None
    raw_up = int(cal["raw_up"])
    raw_full = int(cal["raw_full"])
    invert = bool(cal.get("invert"))
    sim_lo = float(cal.get("sim_up", SIM_MIN))
    sim_hi = float(cal.get("sim_full", SIM_MAX))

    if invert:
        val = _map_endpoints(
            raw, raw_full, raw_up, sim_lo=sim_lo, sim_hi=sim_hi, snap_margin=0.06
        )
    else:
        val = _map_endpoints(
            raw, raw_up, raw_full, sim_lo=sim_lo, sim_hi=sim_hi, snap_margin=0.06
        )
    if val is None:
        return None
    if cal.get("quantize_detents", True):
        return quantize_detent(val, sim_lo, sim_hi)
    return val


def cal_summary(cal: dict[str, Any] | None) -> str:
    if not cal:
        return "Keine Kalibrierung"
    lvar = cal.get("fenix_lvar", FENIX_LVAR)
    if not cal_is_valid(cal):
        return f"Unvollständig — UP={cal.get('raw_up')} FULL={cal.get('raw_full')}"
    return (
        f"{lvar}: UP raw={cal.get('raw_up')} → {cal.get('sim_up', 0)}  |  "
        f"FULL raw={cal.get('raw_full')} → {cal.get('sim_full', 4)}"
    )


def flaps_position_label(sim: float) -> str:
    det = int(round(sim))
    labels = ("UP", "1", "2", "3", "FULL")
    if 0 <= det < len(labels):
        return labels[det]
    return f"{sim:.1f}"
