"""Pedestal AC-Bus / EXT PWR — unabhängig von fenix_bridge (MCDU, RMP, TCAS)."""

from __future__ import annotations

from app.services.lvar_client import LvarClient

PEDESTAL_AC_BUS_LVARS: tuple[str, ...] = (
    "L:A32NX_ELEC_AC_1_BUS_IS_POWERED",
    "L:A32NX_ELEC_AC_ESS_BUS_IS_POWERED",
    "L:A32NX_ELEC_AC_2_BUS_IS_POWERED",
    "L:B_ELEC_BUS_POWER_AC_1",
    "L:B_ELEC_BUS_POWER_AC_2",
    "L:B_ELEC_BUS_POWER_AC_ESS",
)

_EXTERNAL_POWER_SIM_KEYS: tuple[str, ...] = (
    "(A:EXTERNAL POWER ON:1, Bool)",
    "(A:EXTERNAL POWER ON:1, Number)",
    "A:EXTERNAL POWER ON:1",
)


def pedestal_ac_bus_powered(lvars: LvarClient, max_age: float = 0.5) -> bool:
    from app.services.sim_backend.wasm_push import lvar_cache_get

    saw_reading = False
    for name in PEDESTAL_AC_BUS_LVARS:
        raw = lvar_cache_get(name, max_age=30.0)
        if raw is None:
            raw = lvars.get_fast(name, max_age=30.0)
        if raw is None:
            continue
        saw_reading = True
        if float(raw) > 0.01:
            return True
    if saw_reading:
        return False
    for sim_key in _EXTERNAL_POWER_SIM_KEYS[:2]:
        raw = lvar_cache_get(sim_key, max_age=30.0)
        if raw is not None and float(raw) > 0.01:
            return True
    return True


def pedestal_ac_bus_confirmed_off(lvars: LvarClient, max_age: float = 0.5) -> bool:
    from app.services.sim_backend.wasm_push import lvar_cache_get

    saw_reading = False
    for max_probe_age in (max_age, 2.0, 999.0):
        for name in PEDESTAL_AC_BUS_LVARS:
            raw = lvars.get_fast(name, max_age=max_probe_age)
            if raw is None:
                raw = lvar_cache_get(name, max_age=max_probe_age)
            if raw is None:
                continue
            saw_reading = True
            if float(raw) > 0.01:
                return False
        if saw_reading:
            return True
        for sim_key in _EXTERNAL_POWER_SIM_KEYS:
            raw = lvar_cache_get(sim_key, max_age=max_probe_age)
            if raw is None:
                continue
            saw_reading = True
            if float(raw) > 0.01:
                return False
        if saw_reading:
            return True
    return False
