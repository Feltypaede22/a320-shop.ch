"""Shared Hall-sensor endpoint calibration (no mechanical stop)."""

from __future__ import annotations

from collections import deque

# Typical 10-bit ADC on Pro Micro / MUX
RAW_ADC_MIN = 8
RAW_ADC_MAX = 1022
MIN_RAW_SPAN = 120
HALL_MEDIAN_WINDOW = 9
HALL_MAX_SPIKE = 90


def raw_adc_plausible(value: int | float | None) -> bool:
    if value is None:
        return False
    try:
        v = int(value)
    except (TypeError, ValueError):
        return False
    return RAW_ADC_MIN <= v <= RAW_ADC_MAX


def endpoints_plausible(raw_a: int, raw_b: int, *, min_span: int = MIN_RAW_SPAN) -> bool:
    if not raw_adc_plausible(raw_a) or not raw_adc_plausible(raw_b):
        return False
    return abs(int(raw_b) - int(raw_a)) >= int(min_span)


def median_int(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(int(v) for v in values)
    return int(ordered[len(ordered) // 2])


def filter_hall_raw(
    history: deque[int],
    raw: int,
    *,
    window: int = HALL_MEDIAN_WINDOW,
    max_spike: int = HALL_MAX_SPIKE,
) -> int | None:
    """Drop ADC spikes; return median when enough stable samples exist."""
    sample = int(raw)
    if sample < 0 or sample > 1023:
        return None
    if history:
        med_prev = median_int(list(history))
        if abs(sample - med_prev) > max_spike:
            sample = med_prev
    history.append(sample)
    while len(history) > window:
        history.popleft()
    if len(history) < 3:
        return None
    med = median_int(list(history))
    if sum(1 for v in history if abs(int(v) - med) <= max_spike) < 2:
        return med
    return med


def map_endpoints_to_sim(
    raw: int,
    end_lo: int,
    end_hi: int,
    *,
    sim_lo: float,
    sim_hi: float,
    snap_margin: float = 0.07,
) -> float | None:
    """Linear map end_lo → sim_lo, end_hi → sim_hi (any ADC order)."""
    if not endpoints_plausible(end_lo, end_hi):
        return None
    span = float(end_hi) - float(end_lo)
    t = (float(raw) - float(end_lo)) / span
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    if snap_margin > 0.0:
        if t <= snap_margin:
            return float(sim_lo)
        if t >= 1.0 - snap_margin:
            return float(sim_hi)
    return float(sim_lo) + t * (float(sim_hi) - float(sim_lo))


def quantize_detent(value: float, sim_lo: float, sim_hi: float) -> float:
    """Snap to integer detents (Fenix speed brake / flaps)."""
    lo = int(round(float(sim_lo)))
    hi = int(round(float(sim_hi)))
    if hi <= lo:
        return float(value)
    det = int(round(float(value)))
    if det < lo:
        return float(lo)
    if det > hi:
        return float(hi)
    return float(det)
