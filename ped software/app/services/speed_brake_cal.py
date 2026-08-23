"""Speed Brake Hall — Kalibrierung raw → Fenix L:A_FC_SPEEDBRAKE (0 … 3)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.services.hall_cal import (
    MIN_RAW_SPAN,
    RAW_ADC_MAX,
    RAW_ADC_MIN,
    endpoints_plausible,
    map_endpoints_to_sim as _map_endpoints,
    quantize_detent,
    raw_adc_plausible,
)

_log = logging.getLogger(__name__)

DEFAULT_CAL_PATH = Path("config/hardware/speed_brake_cal.json")

# HubHop / Fenix (fnx320): analog speed brake handle 0=retracted … 3=full
FENIX_LVAR = "L:A_FC_SPEEDBRAKE"
SIM_MIN = 0.0
SIM_MAX = 3.0


def cal_path(base_dir: str | Path | None = None) -> Path:
    root = Path(base_dir or Path.cwd())
    return root / DEFAULT_CAL_PATH


def default_cal() -> dict[str, Any]:
    return {
        "module_name": "SPEED-BRAKE",
        "device": "Analog Input",
        "mapping": "SPD-BRK-ROT",
        "fenix_lvar": FENIX_LVAR,
        "fenix_hevents": [
            "H:PED_SPEEDBRAKE_RETRACT",
            "H:PED_SPEEDBRAKE_ARM",
            "H:PED_SPEEDBRAKE_DETENT",
        ],
        "raw_retract": None,
        "raw_full": None,
        "sim_retract": SIM_MIN,
        "sim_full": SIM_MAX,
        "invert": False,
        "quantize_detents": True,
        "note": (
            "Hall ohne Anschlag: RETRACT und FULL manuell speichern (Tab Speed Brake Kal.). "
            f"Fenix {FENIX_LVAR} = 0 … 3"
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
            out["raw_retract"] = None
            out["raw_full"] = None
            if not cal_is_valid(data):
                try:
                    path.write_text(
                        json.dumps(out, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )
                except OSError:
                    pass
        return out
    except Exception as exc:
        _log.warning("speed_brake_cal load failed: %s", exc)
        return default_cal()


def save_cal(data: dict[str, Any], base_dir: str | Path | None = None) -> Path:
    path = cal_path(base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    merged = default_cal()
    merged.update(data)
    if not cal_is_valid(merged):
        raise ValueError(
            "Kalibrierung ungültig — RETRACT/FULL raw müssen plausibel sein "
            f"({MIN_RAW_SPAN}+ ADC Abstand, Bereich {RAW_ADC_MIN}…{RAW_ADC_MAX})."
        )
    path.write_text(
        json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return path


def cal_is_valid(cal: dict[str, Any] | None) -> bool:
    if not cal:
        return False
    r0 = cal.get("raw_retract")
    r1 = cal.get("raw_full")
    if r0 is None or r1 is None:
        return False
    try:
        return endpoints_plausible(int(r0), int(r1))
    except (TypeError, ValueError):
        return False


def map_endpoints_to_sim(
    raw: int,
    end_retract: int,
    end_full: int,
    *,
    sim_retract: float = SIM_MIN,
    sim_full: float = SIM_MAX,
    snap_margin: float = 0.07,
) -> float | None:
    return _map_endpoints(
        raw,
        end_retract,
        end_full,
        sim_lo=sim_retract,
        sim_hi=sim_full,
        snap_margin=snap_margin,
    )


def map_raw_to_sim(raw: int, cal: dict[str, Any] | None) -> float | None:
    if not cal_is_valid(cal):
        return None
    assert cal is not None
    raw_retract = int(cal["raw_retract"])
    raw_full = int(cal["raw_full"])
    invert = bool(cal.get("invert"))
    sim_lo = float(cal.get("sim_retract", SIM_MIN))
    sim_hi = float(cal.get("sim_full", SIM_MAX))

    if invert:
        val = map_endpoints_to_sim(
            raw, raw_full, raw_retract, sim_retract=sim_lo, sim_full=sim_hi
        )
    else:
        val = map_endpoints_to_sim(
            raw, raw_retract, raw_full, sim_retract=sim_lo, sim_full=sim_hi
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
        r0, r1 = cal.get("raw_retract"), cal.get("raw_full")
        bad = ""
        if r0 is not None and not raw_adc_plausible(r0):
            bad = " (RETRACT raw unplausibel)"
        elif r1 is not None and not raw_adc_plausible(r1):
            bad = " (FULL raw unplausibel)"
        return f"Unvollständig/ungültig — RETRACT={r0} FULL={r1}{bad}"
    return (
        f"{lvar}: RETRACT raw={cal.get('raw_retract')} → {cal.get('sim_retract', 0)}  |  "
        f"FULL raw={cal.get('raw_full')} → {cal.get('sim_full', 3)}"
    )
