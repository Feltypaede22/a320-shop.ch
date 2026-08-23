"""Fenix MCDU brightness — INT LT PED nur Tastatur-Backlight; Display über BRT/DIM (CDU-LVar)."""

from __future__ import annotations

from app.services.lvar_client import LvarClient

PEDESTAL_INT_LT_PED_LVAR = "L:A_PED_LIGHTING_PEDESTAL"
PED_BACKLIGHT_OFF_MAX_PCT = 0.5
MCDU_DISPLAY_BL_STEP = 13


def display_brightness_lvar(cdu_index: int) -> str:
    return f"N_CDU{cdu_index}_BRIGHTNESS"


def keyboard_brightness_lvar(cdu_index: int) -> str:
    return f"H_CDU{cdu_index}_KEYBOARD"


def annunciator_brightness_lvar() -> str:
    return "N_BRIGHTNESS_ANNUNCIATORS"


def _read_lvar_float(lvars: LvarClient, name: str, *, max_age: float) -> float | None:
    from app.services.sim_backend.wasm_push import lvar_cache_get

    raw = lvars.get_fast(name, max_age=max_age)
    if raw is None:
        raw = lvar_cache_get(name, max_age=max_age)
    if raw is None:
        return None
    return float(raw)


def read_pedestal_keyboard_pwm(
    lvars: LvarClient,
    *,
    max_age: float = 1.0,
) -> int | None:
    """INT LT PED → nur Tastatur-Backlight (Pedestal-Beleuchtung)."""
    raw = _read_lvar_float(lvars, PEDESTAL_INT_LT_PED_LVAR, max_age=max_age)
    if raw is None:
        return None

    pct = _to_percent(raw, default=0.0)
    if pct <= PED_BACKLIGHT_OFF_MAX_PCT:
        return 0
    return max(1, min(255, int(round(pct * 255.0 / 100.0))))


def nudge_cdu_display_pwm(current: int, *, brighter: bool) -> int:
    delta = MCDU_DISPLAY_BL_STEP if brighter else -MCDU_DISPLAY_BL_STEP
    return max(0, min(255, int(current) + delta))


def read_cdu_display_pwm(
    lvars: LvarClient,
    *,
    cdu_index: int = 1,
    max_age: float = 1.0,
    default: int = 255,
) -> int:
    """Display-Helligkeit aus Fenix (BRT/DIM am MCDU) — nicht vom Pedestal-Poti."""
    raw = _read_lvar_float(lvars, display_brightness_lvar(cdu_index), max_age=max_age)
    if raw is None:
        return default
    pct = _to_percent(raw, default=100.0)
    if pct <= PED_BACKLIGHT_OFF_MAX_PCT:
        return 0
    return max(1, min(255, int(round(pct * 255.0 / 100.0))))


def read_annunciator_pwm(
    lvars: LvarClient,
    *,
    max_age: float = 1.0,
    default: int = 255,
) -> int:
    raw = _read_lvar_float(lvars, annunciator_brightness_lvar(), max_age=max_age)
    if raw is None:
        return default
    pct = _to_percent(raw, default=100.0)
    if pct <= PED_BACKLIGHT_OFF_MAX_PCT:
        return 0
    return max(1, min(255, int(round(pct * 255.0 / 100.0))))


def compose_mcdu_backlight_targets(
    lvars: LvarClient,
    *,
    cdu_index: int = 1,
    max_age: float = 0.25,
) -> tuple[int, int, int]:
    """(display, keyboard, leds) — Display von CDU-LVar, Tastatur von INT LT PED."""
    keyboard = read_pedestal_keyboard_pwm(lvars, max_age=max_age)
    if keyboard is None:
        keyboard = 255
    display = read_cdu_display_pwm(lvars, cdu_index=cdu_index, max_age=max_age)
    annun = read_annunciator_pwm(lvars, max_age=max_age)
    return display, keyboard, annun


def read_brightness_state(
    lvars: LvarClient,
    *,
    cdu_index: int = 1,
    max_age: float = 1.0,
) -> tuple[float, float, float] | None:
    targets = compose_mcdu_backlight_targets(
        lvars, cdu_index=cdu_index, max_age=max_age
    )
    return tuple(v * 100.0 / 255.0 for v in targets)


def _to_percent(value: float | None, *, default: float) -> float:
    if value is None:
        return default
    if 0.0 <= value <= 1.0:
        return value * 100.0
    return max(0.0, min(100.0, float(value)))
