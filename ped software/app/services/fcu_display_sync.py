"""Read Fenix FCU / EFIS display + lamp LVars for WinWing hardware."""

from __future__ import annotations

import time
from dataclasses import dataclass

from app.services.backend_lvar_client import BackendLvarClient

BARO_DIRTY_EXPIRE_S = 2.0
BARO_SYNC_INTERVAL_S = 0.25
FCU_FIELD_SYNC_INTERVAL_S = 0.12


@dataclass
class FcuDisplayCache:
    """Shadow-Anzeige: sofortige Hardware-Updates, periodischer Sim-Abgleich."""

    efis_l: str = "----"
    efis_r: str = "----"
    std_l: bool = False
    std_r: bool = False
    baro_l_mb: float | None = None
    baro_r_mb: float | None = None
    baro_l_inhg: float | None = None
    baro_r_inhg: float | None = None
    baro_l_dirty: bool = False
    baro_r_dirty: bool = False
    baro_l_dirty_at: float = 0.0
    baro_r_dirty_at: float = 0.0
    efis_l_hpa: bool = True
    efis_r_hpa: bool = True
    speed: float | None = None
    heading: float | None = None
    altitude: float | None = None
    vertical_speed: float | None = None
    spd_managed: bool = False
    hdg_managed: bool = False
    alt_managed: bool = False
    vs_managed: bool = False
    last_baro_sync_at: float = 0.0
    last_fcu_sync_at: float = 0.0


@dataclass(frozen=True)
class FcuDisplayValues:
    speed: str = "---"
    heading: str = "---"
    altitude: str = "-----"
    vertical_speed: str = "----"
    efis_l: str = "----"
    efis_r: str = "----"


@dataclass(frozen=True)
class FcuLampValues:
    loc: bool = False
    ap1: bool = False
    ap2: bool = False
    athr: bool = False
    exped: bool = False
    appr: bool = False
    efis_l_fd: bool = False
    efis_l_ls: bool = False
    efis_l_cstr: bool = False
    efis_l_wpt: bool = False
    efis_l_vord: bool = False
    efis_l_ndb: bool = False
    efis_l_arpt: bool = False
    efis_r_fd: bool = False
    efis_r_ls: bool = False
    efis_r_cstr: bool = False
    efis_r_wpt: bool = False
    efis_r_vord: bool = False
    efis_r_ndb: bool = False
    efis_r_arpt: bool = False


# Fenix B2 Hardware-Readouts + FenixQuartz FNX2PLD_ (keine E_* Encoder!)
_DISPLAY_CANDIDATES: dict[str, tuple[str, ...]] = {
    "speed": (
        "FNX2PLD_FCU_SPD",
        "FNX2PLD_SPD",
        "H_FCU_SPD",
        "N_FCU_SPD",
    ),
    "heading": (
        "FNX2PLD_FCU_HDG",
        "FNX2PLD_HDG",
        "H_FCU_HDG",
        "N_FCU_HDG",
    ),
    "altitude": (
        "FNX2PLD_FCU_ALT",
        "FNX2PLD_ALT",
        "H_FCU_ALT",
        "N_FCU_ALT",
    ),
    "vertical_speed": (
        "FNX2PLD_FCU_VS",
        "FNX2PLD_VS",
        "H_FCU_VS",
        "N_FCU_VS",
    ),
    "efis_l": (
        "FNX2PLD_EFIS1_BARO",
        "FNX2PLD_BARO_L",
        "H_FCU_EFIS1_BARO",
        "N_FCU_EFIS1_BARO",
        "N_FCU_BARO1",
    ),
    "efis_r": (
        "FNX2PLD_EFIS2_BARO",
        "FNX2PLD_BARO_R",
        "H_FCU_EFIS2_BARO",
        "N_FCU_EFIS2_BARO",
        "N_FCU_BARO2",
    ),
}

_DASH_INDICATORS: dict[str, tuple[str, ...]] = {
    "speed": (
        "I_FCU_SPD_DASHES",
        "FNX2PLD_FCU_SPD_DASH",
        "FNX2PLD_FCU_SPD_DASHES",
    ),
    "heading": (
        "I_FCU_HDG_DASHES",
        "FNX2PLD_FCU_HDG_DASH",
        "FNX2PLD_FCU_HDG_DASHES",
    ),
    "altitude": (
        "I_FCU_ALT_DASHES",
        "FNX2PLD_FCU_ALT_DASH",
        "FNX2PLD_FCU_ALT_DASHES",
    ),
    "vertical_speed": (
        "I_FCU_VS_DASHES",
        "FNX2PLD_FCU_VS_DASH",
        "FNX2PLD_FCU_VS_DASHES",
    ),
}

_MANAGED_INDICATORS: dict[str, tuple[str, ...]] = {
    "speed": ("I_FCU_SPD_MANAGED",),
    "heading": ("I_FCU_HDG_MANAGED",),
    "altitude": ("I_FCU_ALT_MANAGED",),
    "vertical_speed": ("I_FCU_VS_MANAGED",),
}

_PULL_SWITCHES: dict[str, str] = {
    "speed": "S_FCU_SPEED",
    "heading": "S_FCU_HEADING",
    "altitude": "S_FCU_ALTITUDE",
    "vertical_speed": "S_FCU_VERTICAL_SPEED",
}

_SIMVAR_FALLBACK: dict[str, tuple[str, str, int]] = {
    "speed": ("AUTOPILOT AIRSPEED HOLD VAR", "Knots", 0),
    "heading": ("AUTOPILOT HEADING LOCK DIR", "Degrees", 0),
    "altitude": ("AUTOPILOT ALTITUDE LOCK VAR", "Feet", 0),
    "vertical_speed": ("AUTOPILOT VERTICAL HOLD VAR", "Feet per minute", 0),
}

# Fenix ohne WASM: AP-Hold-Vars oft 0 — Indicated/Dial-SimVars als Fallback
_FCU_SIMVAR_CANDIDATES: dict[str, tuple[tuple[str, str, int], ...]] = {
    "speed": (
        ("AUTOPILOT AIRSPEED HOLD VAR", "Knots", 0),
        ("AIRSPEED INDICATED", "Knots", 0),
    ),
    "heading": (
        ("AUTOPILOT HEADING LOCK DIR", "Degrees", 0),
        ("HEADING INDICATOR", "Degrees", 0),
    ),
    "altitude": (
        ("AUTOPILOT ALTITUDE LOCK VAR", "Feet", 0),
        ("INDICATED ALTITUDE", "Feet", 0),
    ),
    "vertical_speed": (
        ("AUTOPILOT VERTICAL HOLD VAR", "Feet per minute", 0),
        ("VERTICAL SPEED", "Feet per second", 0),
    ),
}

_EFIS_STD_VARS: dict[str, tuple[str, ...]] = {
    "1": ("S_FCU_EFIS1_BARO_STD", "I_EFIS1_BARO_STD", "I_FCU_EFIS1_BARO_STD"),
    "2": ("S_FCU_EFIS2_BARO_STD", "I_EFIS2_BARO_STD", "I_FCU_EFIS2_BARO_STD"),
}

_EFIS_MODE_VARS: dict[str, str] = {
    "1": "S_FCU_EFIS1_BARO_MODE",
    "2": "S_FCU_EFIS2_BARO_MODE",
}

# SimConnect/Fenix: Captain=KOHLSMAN idx 0 (MB) / 1 (HG); FO=idx 2 (MB) — idx 1 liefert None!
_EFIS_BARO_SIMVARS: dict[str, tuple[tuple[str, str, int], ...]] = {
    "1": (
        ("KOHLSMAN SETTING MB", "Millibars", 0),
        ("KOHLSMAN SETTING HG", "inHg", 1),
    ),
    "2": (
        ("KOHLSMAN SETTING MB", "Millibars", 2),
        ("KOHLSMAN SETTING HG", "inHg", 2),
    ),
}

_FCU_EXTRA_LVARS: tuple[str, ...] = (
    "S_FCU_ALTITUDE_SCALE",
    "S_FCU_EFIS1_BARO_STD",
    "S_FCU_EFIS2_BARO_STD",
    "E_FCU_EFIS1_BARO",
    "E_FCU_EFIS2_BARO",
)

_MANAGED_DASH: dict[str, str] = {
    "speed": "---",
    "heading": "---",
    "altitude": "-----",
    "vertical_speed": "----",
}

_LAMP_VARS: dict[str, str] = {
    "loc": "I_FCU_LOC",
    "ap1": "I_FCU_AP1",
    "ap2": "I_FCU_AP2",
    "athr": "I_FCU_ATHR",
    "exped": "I_FCU_EXPED",
    "appr": "I_FCU_APPR",
    "efis_l_fd": "I_FCU_EFIS1_FD",
    "efis_l_ls": "I_FCU_EFIS1_LS",
    "efis_l_cstr": "I_FCU_EFIS1_CSTR",
    "efis_l_wpt": "I_FCU_EFIS1_WPT",
    "efis_l_vord": "I_FCU_EFIS1_VORD",
    "efis_l_ndb": "I_FCU_EFIS1_NDB",
    "efis_l_arpt": "I_FCU_EFIS1_ARPT",
    "efis_r_fd": "I_FCU_EFIS2_FD",
    "efis_r_ls": "I_FCU_EFIS2_LS",
    "efis_r_cstr": "I_FCU_EFIS2_CSTR",
    "efis_r_wpt": "I_FCU_EFIS2_WPT",
    "efis_r_vord": "I_FCU_EFIS2_VORD",
    "efis_r_ndb": "I_FCU_EFIS2_NDB",
    "efis_r_arpt": "I_FCU_EFIS2_ARPT",
}


def fcu_wasm_lvar_names() -> list[str]:
    """Alle FCU/EFIS-LVars für MobiFlight-WASM Live-Push."""
    names: set[str] = set(_FCU_EXTRA_LVARS)
    for candidates in _DISPLAY_CANDIDATES.values():
        names.update(candidates)
    for dash_vars in _DASH_INDICATORS.values():
        names.update(dash_vars)
    for managed_vars in _MANAGED_INDICATORS.values():
        names.update(managed_vars)
    names.update(_PULL_SWITCHES.values())
    names.update(_LAMP_VARS.values())
    for side_vars in _EFIS_STD_VARS.values():
        names.update(side_vars)
    names.update(_EFIS_MODE_VARS.values())
    return sorted(names)


def fcu_wasm_live_lvar_names() -> set[str]:
    """Häufig aktualisierte FCU-LVars (Display, LEDs, Baro-Modus)."""
    live: set[str] = set()
    for candidates in _DISPLAY_CANDIDATES.values():
        live.update(candidates)
    live.update(_LAMP_VARS.values())
    live.update(_EFIS_MODE_VARS.values())
    for side_vars in _EFIS_STD_VARS.values():
        live.update(side_vars)
    return live


def _read_first_positive(
    lvars: BackendLvarClient,
    names: tuple[str, ...],
    *,
    max_age: float,
) -> float | None:
    for name in names:
        value = lvars.get_fast(name, max_age=max_age)
        if value is not None and value > 0:
            return value
    return None


def _format_speed(value: float | None) -> str:
    if value is None or value <= 0:
        return "---"
    return f"{int(round(value)):03d}"


def _format_heading(value: float | None) -> str:
    if value is None or value <= 0:
        return "---"
    heading = int(round(value)) % 360
    if heading == 0:
        return "---"
    return f"{heading:03d}"


def _format_altitude(value: float | None) -> str:
    if value is None or value <= 0:
        return "-----"
    return f"{int(round(value)):05d}"[-5:]


def _format_vs(value: float | None) -> str:
    if value is None or value == 0:
        return "----"
    vs = int(abs(round(value)))
    return f"{vs:04d}"[-4:]


def _format_baro(value: float | None, *, hpa_mode: bool = True) -> str:
    if value is None or value <= 0:
        return "----"
    if hpa_mode or value >= 100:
        return f"{int(round(value)):04d}"[-4:]
    return f"{int(round(value * 100)):04d}"[-4:]


def _is_display_placeholder(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    if t.upper().startswith("STD"):
        return False
    return all(ch in "- " for ch in t)


def merge_display_values(
    lvar: FcuDisplayValues,
    gql: FcuDisplayValues | None = None,
) -> FcuDisplayValues:
    """LVar/SimVar primär; GraphQL füllt Lücken — EFIS L/R je Seite, nie gekoppelt."""
    if gql is None:
        return lvar
    merged = dict(vars(lvar))
    for field_name in ("speed", "heading", "altitude", "vertical_speed", "efis_l", "efis_r"):
        lvar_val = getattr(lvar, field_name)
        gql_val = getattr(gql, field_name)
        if _is_display_placeholder(lvar_val) and not _is_display_placeholder(gql_val):
            merged[field_name] = gql_val
    return FcuDisplayValues(**merged)


def efis_lcd_flags(cache: FcuDisplayCache, side: str) -> tuple[bool, bool]:
    """(std_active, hpa_mode) pro EFIS-Seite — L und R getrennt."""
    std_key = "std_l" if side == "1" else "std_r"
    hpa_key = "efis_l_hpa" if side == "1" else "efis_r_hpa"
    return bool(getattr(cache, std_key)), bool(getattr(cache, hpa_key))


def _is_on(value: float | None) -> bool:
    if value is None:
        return False
    return int(round(value)) == 1


def parse_indicator_value(value: str | None) -> bool:
    if value is None:
        return False
    return str(value).strip() not in {"", "0", "0.0", "false", "False"}


def _fcu_show_dashes(
    lvars: BackendLvarClient,
    field: str,
    *,
    max_age: float,
) -> bool:
    """Striche nur wenn Fenix Dash-Indikator explizit aktiv ist."""
    for dash_var in _DASH_INDICATORS.get(field, ()):
        val = lvars.get_fast(dash_var, max_age=max_age)
        if val is not None:
            return _is_on(val)
    return False


def _is_managed(
    lvars: BackendLvarClient,
    field: str,
    *,
    max_age: float,
) -> bool:
    """Managed = Striche auf FCU. E_FCU_* niemals als Anzeige verwenden."""
    for dash_var in _DASH_INDICATORS.get(field, ()):
        val = lvars.get_fast(dash_var, max_age=max_age)
        if val is not None:
            return _is_on(val)

    for managed_var in _MANAGED_INDICATORS.get(field, ()):
        val = lvars.get_fast(managed_var, max_age=max_age)
        if val is not None:
            return _is_on(val)

    pull_var = _PULL_SWITCHES.get(field)
    if pull_var:
        pulled = lvars.get_fast(pull_var, max_age=max_age)
        if pulled is not None:
            return not _is_on(pulled)

    # Unbekannt: nicht als managed annehmen — SimVar/LVar-Werte anzeigen
    return False


def _simvar_value_usable(field: str, raw: float, unit: str) -> bool:
    if field == "altitude":
        return raw > 50
    if field == "heading":
        return raw > 0
    if field == "speed":
        return raw > 0
    if field == "vertical_speed":
        if unit == "Feet per second":
            return abs(raw) * 60.0 > 10
        return abs(raw) > 10
    return raw > 0


def _read_fcu_numeric(
    lvars: BackendLvarClient,
    field: str,
    *,
    sim_backend=None,
    max_age: float,
) -> float | None:
    """FCU-Zahlen: LVar → mehrere SimVars (INDICATED ALTITUDE etc.)."""
    value = _read_first_positive(lvars, _DISPLAY_CANDIDATES[field], max_age=max_age)
    if value is not None:
        return value
    if sim_backend is None:
        return None
    for sim_name, unit, idx in _FCU_SIMVAR_CANDIDATES[field]:
        try:
            raw = sim_backend.get_simvar(sim_name, unit, idx)
        except Exception:
            continue
        if raw is None:
            continue
        value = float(raw)
        if field == "vertical_speed" and unit == "Feet per second":
            value = abs(value) * 60.0
        if _simvar_value_usable(field, value, unit):
            return value
    return None


def _read_selected_value(
    lvars: BackendLvarClient,
    field: str,
    *,
    sim_backend=None,
    max_age: float,
) -> float | None:
    if field in _FCU_SIMVAR_CANDIDATES:
        return _read_fcu_numeric(
            lvars, field, sim_backend=sim_backend, max_age=max_age
        )

    value = _read_first_positive(lvars, _DISPLAY_CANDIDATES[field], max_age=max_age)
    if value is not None:
        return value

    if sim_backend is None:
        return None

    sim_name, unit, index = _SIMVAR_FALLBACK[field]
    try:
        sim_value = sim_backend.get_simvar(sim_name, unit, index)
    except Exception:
        return None
    if sim_value is None or sim_value <= 0:
        return None
    return float(sim_value)


def _efis_hpa_mode(
    lvars: BackendLvarClient | None,
    side: str,
    cache: FcuDisplayCache | None = None,
) -> bool:
    if lvars is not None:
        mode_raw = lvars.get_fast(_EFIS_MODE_VARS[side], max_age=0.1)
        if mode_raw is not None:
            hpa = int(round(mode_raw)) == 1
            if cache is not None:
                set_efis_baro_mode(cache, side, hpa=hpa)
            return hpa
    if cache is not None:
        return getattr(cache, "efis_l_hpa" if side == "1" else "efis_r_hpa")
    return True


def set_efis_baro_mode(cache: FcuDisplayCache, side: str, *, hpa: bool) -> None:
    setattr(cache, "efis_l_hpa" if side == "1" else "efis_r_hpa", hpa)


def expire_baro_dirty(cache: FcuDisplayCache, now: float | None = None) -> None:
    ts = now if now is not None else time.monotonic()
    if cache.baro_l_dirty and ts - cache.baro_l_dirty_at >= BARO_DIRTY_EXPIRE_S:
        cache.baro_l_dirty = False
    if cache.baro_r_dirty and ts - cache.baro_r_dirty_at >= BARO_DIRTY_EXPIRE_S:
        cache.baro_r_dirty = False


def sync_baro_from_sim(
    cache: FcuDisplayCache,
    sim_backend,
    lvars: BackendLvarClient | None = None,
    *,
    max_age: float = 0.1,
    side: str | None = None,
) -> None:
    """Baro pro Seite (L≠R). Encoder-Shadow (dirty) wird nicht überschrieben."""
    if sim_backend is None and lvars is None:
        return
    sides = (side,) if side else ("1", "2")
    for s in sides:
        dirty_key = "baro_l_dirty" if s == "1" else "baro_r_dirty"
        if getattr(cache, dirty_key):
            continue
        std_key = "std_l" if s == "1" else "std_r"
        if getattr(cache, std_key):
            continue
        cache_key = "efis_l" if s == "1" else "efis_r"
        hpa_mode = _efis_hpa_mode(lvars, s, cache)
        mb_key = "baro_l_mb" if s == "1" else "baro_r_mb"
        inhg_key = "baro_l_inhg" if s == "1" else "baro_r_inhg"
        value = _read_baro_for_side(
            s,
            sim_backend=sim_backend,
            lvars=lvars,
            hpa_mode=hpa_mode,
            max_age=max_age,
        )
        if value is None:
            for std_var in _EFIS_STD_VARS[s]:
                if _is_on(lvars.get_fast(std_var, max_age=max_age) if lvars else None):
                    setattr(cache, std_key, True)
                    setattr(cache, cache_key, "STD ")
                    break
            continue
        if hpa_mode:
            setattr(cache, mb_key, float(value))
        else:
            setattr(cache, inhg_key, float(value))
        setattr(cache, cache_key, _format_baro(value, hpa_mode=hpa_mode))


def refresh_efis_baro_side(
    cache: FcuDisplayCache,
    side: str,
    sim_backend,
    lvars: BackendLvarClient | None = None,
    *,
    fallback_delta: int = 0,
) -> str:
    """Encoder: sofort ±1 Schritt; Poll gleicht danach mit Sim ab."""
    cache_key = "efis_l" if side == "1" else "efis_r"
    std_key = "std_l" if side == "1" else "std_r"
    if getattr(cache, std_key):
        return "STD "

    if fallback_delta:
        return step_efis_baro(cache, side, fallback_delta, lvars)

    sync_baro_from_sim(cache, sim_backend, lvars, side=side)
    cache.last_baro_sync_at = time.monotonic()
    return getattr(cache, cache_key, "----")


def seed_baro_shadow(
    cache: FcuDisplayCache,
    side: str,
    *,
    sim_backend=None,
    lvars: BackendLvarClient | None = None,
) -> None:
    hpa_mode = _efis_hpa_mode(lvars, side, cache)
    mb_key = "baro_l_mb" if side == "1" else "baro_r_mb"
    inhg_key = "baro_l_inhg" if side == "1" else "baro_r_inhg"
    if getattr(cache, mb_key if hpa_mode else inhg_key) is not None:
        return
    value = _read_baro_for_side(
        side,
        sim_backend=sim_backend,
        lvars=lvars,
        hpa_mode=hpa_mode,
        max_age=0.0,
    ) if sim_backend or lvars else None
    if value is None and lvars is not None:
        field = "efis_l" if side == "1" else "efis_r"
        value = _read_first_positive(lvars, _DISPLAY_CANDIDATES[field], max_age=0.0)
    if value is None:
        value = 1013.0 if hpa_mode else 29.92
    if hpa_mode:
        setattr(cache, mb_key, float(value))
    else:
        setattr(cache, inhg_key, float(value))
    cache_key = "efis_l" if side == "1" else "efis_r"
    setattr(cache, cache_key, _format_baro(value, hpa_mode=hpa_mode))


def step_efis_baro(
    cache: FcuDisplayCache,
    side: str,
    delta: int,
    lvars: BackendLvarClient | None = None,
) -> str:
    """Sofortiges Baro-Shadow (±1 hPa / ±0.01 inHg pro Klick)."""
    cache_key = "efis_l" if side == "1" else "efis_r"
    std_key = "std_l" if side == "1" else "std_r"
    if getattr(cache, std_key):
        return "STD "

    hpa_mode = _efis_hpa_mode(lvars, side, cache)
    mb_key = "baro_l_mb" if side == "1" else "baro_r_mb"
    inhg_key = "baro_l_inhg" if side == "1" else "baro_r_inhg"

    if hpa_mode:
        current = getattr(cache, mb_key)
        if current is None:
            seeded = _read_baro_for_side(
                side,
                sim_backend=None,
                lvars=lvars,
                hpa_mode=True,
                max_age=0.0,
            )
            current = float(seeded) if seeded is not None else 1013.0
        current = max(900.0, min(1100.0, current + float(delta)))
        setattr(cache, mb_key, current)
        formatted = _format_baro(current, hpa_mode=True)
    else:
        current = getattr(cache, inhg_key)
        if current is None:
            seeded = _read_baro_for_side(
                side,
                sim_backend=None,
                lvars=lvars,
                hpa_mode=False,
                max_age=0.0,
            )
            current = float(seeded) if seeded is not None else 29.92
        current = max(28.0, min(31.0, current + delta * 0.01))
        setattr(cache, inhg_key, current)
        formatted = _format_baro(current, hpa_mode=False)

    setattr(cache, cache_key, formatted)
    dirty_key = "baro_l_dirty" if side == "1" else "baro_r_dirty"
    dirty_at_key = "baro_l_dirty_at" if side == "1" else "baro_r_dirty_at"
    setattr(cache, dirty_key, True)
    setattr(cache, dirty_at_key, time.monotonic())
    return formatted


def set_efis_std(cache: FcuDisplayCache, side: str, active: bool) -> str:
    cache_key = "efis_l" if side == "1" else "efis_r"
    std_key = "std_l" if side == "1" else "std_r"
    setattr(cache, std_key, active)
    if active:
        setattr(cache, cache_key, "STD ")
        setattr(cache, "baro_l_dirty" if side == "1" else "baro_r_dirty", False)
        return "STD "
    return getattr(cache, cache_key, "----")


def sync_std_from_sim(
    cache: FcuDisplayCache,
    *,
    lvars: BackendLvarClient | None = None,
) -> None:
    """Nur STD-Status vom Sim — Baro-Werte nie überschreiben (Shadow bleibt)."""
    if lvars is None:
        return
    for side in ("1", "2"):
        std_key = "std_l" if side == "1" else "std_r"
        cache_key = "efis_l" if side == "1" else "efis_r"
        dirty_key = "baro_l_dirty" if side == "1" else "baro_r_dirty"
        if getattr(cache, dirty_key):
            continue
        is_std = any(
            _is_on(lvars.get_fast(std_var, max_age=0.1))
            for std_var in _EFIS_STD_VARS[side]
        )
        setattr(cache, std_key, is_std)
        if is_std:
            setattr(cache, cache_key, "STD ")


def _altitude_step(lvars: BackendLvarClient | None) -> int:
    if lvars is not None and _is_on(lvars.get_fast("S_FCU_ALTITUDE_SCALE", max_age=0.0)):
        return 1000
    return 100


_FCU_MANAGED_ATTR: dict[str, str] = {
    "speed": "spd_managed",
    "heading": "hdg_managed",
    "altitude": "alt_managed",
    "vertical_speed": "vs_managed",
}


def set_fcu_managed(
    cache: FcuDisplayCache,
    field: str,
    managed: bool,
    *,
    sim_backend=None,
    lvars: BackendLvarClient | None = None,
) -> str:
    setattr(cache, _FCU_MANAGED_ATTR[field], managed)
    if managed:
        setattr(cache, field, None)
    elif sim_backend is not None and lvars is not None:
        value = _read_selected_value(
            lvars, field, sim_backend=sim_backend, max_age=0.0
        )
        if value is not None:
            setattr(cache, field, value)
    defaults = {"speed": 250.0, "heading": 180.0, "altitude": 10000.0, "vertical_speed": 1000.0}
    if not managed and getattr(cache, field) is None:
        setattr(cache, field, defaults[field])
    formatters = {
        "speed": _format_speed,
        "heading": _format_heading,
        "altitude": _format_altitude,
        "vertical_speed": _format_vs,
    }
    if managed:
        value = None
    else:
        value = getattr(cache, field)
    return formatters[field](value)


def refresh_fcu_field_from_sim(
    cache: FcuDisplayCache,
    field: str,
    lvars: BackendLvarClient,
    *,
    sim_backend=None,
) -> str:
    """FCU-Feld nach Encoder/Pull — ein Sim-Read, kein Retry/Sleep."""
    formatter = {
        "speed": _format_speed,
        "heading": _format_heading,
        "altitude": _format_altitude,
        "vertical_speed": _format_vs,
    }[field]
    managed = _fcu_show_dashes(lvars, field, max_age=0.0)
    setattr(cache, _FCU_MANAGED_ATTR[field], managed)
    value = _read_fcu_numeric(
        lvars, field, sim_backend=sim_backend, max_age=0.0
    )
    if value is not None:
        setattr(cache, field, value)
    cache.last_fcu_sync_at = time.monotonic()
    return formatter(value if value is not None else getattr(cache, field))


def _fcu_field_text(
    field: str,
    value: float | None,
    *,
    managed: bool,
) -> str:
    if managed:
        return _MANAGED_DASH[field]
    formatters = {
        "speed": _format_speed,
        "heading": _format_heading,
        "altitude": _format_altitude,
        "vertical_speed": _format_vs,
    }
    return formatters[field](value)


def display_values_from_cache(cache: FcuDisplayCache) -> FcuDisplayValues:
    return FcuDisplayValues(
        speed=_fcu_field_text("speed", cache.speed, managed=cache.spd_managed),
        heading=_fcu_field_text("heading", cache.heading, managed=cache.hdg_managed),
        altitude=_fcu_field_text("altitude", cache.altitude, managed=cache.alt_managed),
        vertical_speed=_fcu_field_text(
            "vertical_speed",
            cache.vertical_speed,
            managed=cache.vs_managed,
        ),
        efis_l=cache.efis_l,
        efis_r=cache.efis_r,
    )


def _read_baro_for_side(
    side: str,
    *,
    sim_backend=None,
    lvars: BackendLvarClient | None = None,
    hpa_mode: bool,
    max_age: float = 0.1,
) -> float | None:
    """Seitengetrenntes Baro (Captain≠FO). Kein Fallback L→R."""
    field = "efis_l" if side == "1" else "efis_r"
    if lvars is not None:
        lvar_val = _read_first_positive(lvars, _DISPLAY_CANDIDATES[field], max_age=max_age)
        if lvar_val is not None:
            return float(lvar_val)

    if sim_backend is None:
        return None

    for sim_name, unit, idx in _EFIS_BARO_SIMVARS[side]:
        if hpa_mode and unit != "Millibars":
            continue
        if not hpa_mode and unit != "inHg":
            continue
        try:
            raw = sim_backend.get_simvar(sim_name, unit, idx)
        except Exception:
            continue
        if raw is None or raw <= 0:
            continue
        if unit == "Millibars":
            return float(raw) if hpa_mode else _mb_to_inhg(float(raw))
        return _inhg_to_mb(float(raw)) if hpa_mode else float(raw)
    return None


def _read_kohlsman(
    sim_backend,
    index: int,
    *,
    hpa_mode: bool,
) -> float | None:
    try:
        if hpa_mode:
            value = sim_backend.get_simvar("KOHLSMAN SETTING MB", "Millibars", index)
        else:
            value = sim_backend.get_simvar("KOHLSMAN SETTING HG", "inHg", index)
    except Exception:
        return None
    if value is None or value <= 0:
        return None
    return float(value)


def _mb_to_inhg(mb: float) -> float:
    return round(mb * 29.92 / 1013.0, 2)


def _inhg_to_mb(inhg: float) -> float:
    return round(inhg * 1013.0 / 29.92)


def refmt_efis_baro(
    cache: FcuDisplayCache,
    side: str,
    lvars: BackendLvarClient | None = None,
) -> str:
    """Nach hPa/inHg-Umschaltung Anzeige neu formatieren."""
    cache_key = "efis_l" if side == "1" else "efis_r"
    if getattr(cache, "std_l" if side == "1" else "std_r"):
        return "STD "
    hpa_mode = _efis_hpa_mode(lvars, side, cache)
    mb_key = "baro_l_mb" if side == "1" else "baro_r_mb"
    inhg_key = "baro_l_inhg" if side == "1" else "baro_r_inhg"
    if hpa_mode:
        mb_val = getattr(cache, mb_key)
        inhg_val = getattr(cache, inhg_key)
        if mb_val is None and inhg_val is not None:
            mb_val = float(_inhg_to_mb(inhg_val))
            setattr(cache, mb_key, mb_val)
        value = mb_val or 1013.0
    else:
        inhg_val = getattr(cache, inhg_key)
        mb_val = getattr(cache, mb_key)
        if inhg_val is None and mb_val is not None:
            inhg_val = _mb_to_inhg(mb_val)
            setattr(cache, inhg_key, inhg_val)
        value = inhg_val or 29.92
    text = _format_baro(value, hpa_mode=hpa_mode)
    setattr(cache, cache_key, text)
    return text


def _read_efis_baro(
    lvars: BackendLvarClient,
    side: str,
    *,
    sim_backend=None,
    max_age: float = 0.1,
    cache: FcuDisplayCache | None = None,
) -> str:
    cache_key = "efis_l" if side == "1" else "efis_r"
    std_key = "std_l" if side == "1" else "std_r"

    is_std = False
    for std_var in _EFIS_STD_VARS[side]:
        if _is_on(lvars.get_fast(std_var, max_age=max_age)):
            is_std = True
            break

    if cache is not None:
        setattr(cache, std_key, is_std)

    if is_std:
        if cache is not None:
            setattr(cache, cache_key, "STD ")
        return "STD "

    if cache is not None:
        cached = getattr(cache, cache_key)
        if cached not in ("----", ""):
            return cached

    mode_raw = lvars.get_fast(_EFIS_MODE_VARS[side], max_age=max_age)
    hpa_mode = mode_raw is None or int(round(mode_raw)) == 1

    value = _read_baro_for_side(
        side,
        sim_backend=sim_backend,
        lvars=lvars,
        hpa_mode=hpa_mode,
        max_age=max_age,
    )

    if value is None:
        field = cache_key
        value = _read_first_positive(lvars, _DISPLAY_CANDIDATES[field], max_age=max_age)

    formatted = _format_baro(value, hpa_mode=hpa_mode)
    if formatted != "----" and cache is not None:
        setattr(cache, cache_key, formatted)
    return formatted


def read_display_values(
    lvars: BackendLvarClient,
    *,
    max_age: float = 0.15,
    sim_backend=None,
    cache: FcuDisplayCache | None = None,
    force_fcu: bool = False,
) -> FcuDisplayValues:
    now = time.monotonic()
    if cache is not None:
        expire_baro_dirty(cache, now)
        sync_std_from_sim(cache, lvars=lvars)
        if force_fcu or now - cache.last_baro_sync_at >= BARO_SYNC_INTERVAL_S:
            sync_baro_from_sim(cache, sim_backend, lvars, max_age=max_age)
            cache.last_baro_sync_at = now

    def _fcu_value(field: str, managed_attr: str) -> float | None:
        poll_age = 0.0 if force_fcu else (0.15 if cache is not None else max_age)
        managed = _is_managed(lvars, field, max_age=poll_age)
        if cache is not None:
            setattr(cache, managed_attr, managed)
        if (
            not force_fcu
            and cache is not None
            and now - cache.last_fcu_sync_at < FCU_FIELD_SYNC_INTERVAL_S
            and getattr(cache, field) is not None
        ):
            return getattr(cache, field)
        value = _read_fcu_numeric(
            lvars, field, sim_backend=sim_backend, max_age=poll_age
        )
        if cache is not None and value is not None:
            setattr(cache, field, value)
            cache.last_fcu_sync_at = now
        return value

    speed = _fcu_value("speed", "spd_managed")
    heading = _fcu_value("heading", "hdg_managed")
    altitude = _fcu_value("altitude", "alt_managed")
    vertical_speed = _fcu_value("vertical_speed", "vs_managed")

    if cache is not None:
        efis_l = cache.efis_l
        efis_r = cache.efis_r
    else:
        efis_l = _read_efis_baro(
            lvars, "1", sim_backend=sim_backend, max_age=max_age, cache=cache
        )
        efis_r = _read_efis_baro(
            lvars, "2", sim_backend=sim_backend, max_age=max_age, cache=cache
        )

    return FcuDisplayValues(
        speed=_fcu_field_text(
            "speed",
            speed,
            managed=bool(cache and cache.spd_managed),
        ),
        heading=_fcu_field_text(
            "heading",
            heading,
            managed=bool(cache and cache.hdg_managed),
        ),
        altitude=_fcu_field_text(
            "altitude",
            altitude,
            managed=bool(cache and cache.alt_managed),
        ),
        vertical_speed=_fcu_field_text(
            "vertical_speed",
            vertical_speed,
            managed=bool(cache and cache.vs_managed),
        ),
        efis_l=efis_l,
        efis_r=efis_r,
    )


def read_lamp_values(lvars: BackendLvarClient, *, max_age: float = 0.2) -> FcuLampValues:
    values: dict[str, bool] = {}
    for key, lvar in _LAMP_VARS.items():
        values[key] = _is_on(lvars.get_fast(lvar, max_age=max_age))
    return FcuLampValues(**values)
