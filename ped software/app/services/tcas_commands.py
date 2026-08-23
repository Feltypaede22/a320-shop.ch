"""ATC-TCAS Tasten — Fenix H-Events + S_-LVars (wasm_interface / tcas_mf_writer)."""
from __future__ import annotations

import time

from app.services.tcas_lvar_client import TcasLvarClient
from app.services.tcas_mf_writer import (
    TCAS_DIGIT_SETTLE_S,
    execute_calc,
    fenix_transponder_key,
    pump_fenix_settle,
    set_lvar as mf_set_lvar,
    send_hevent,
)

TCAS_HARDWARE_KEYS: dict[str, str] = {
    "MS_STBY": "STBY",
    "MS_AUTO": "AUTO",
    "CLR": "CLR",
    "IDENT": "IDENT",
    "XPDR_1": "XPDR1",
    "ALT_RPTG_OFF": "ALT_OFF",
    "ALT_RPTG_ON": "ALT_ON",
}

TCAS_SHIFTER_KEYS: dict[int, str] = {
    0: "TRAFFIC_ALL",
    1: "TRAFFIC_ABV",
    2: "TRAFFIC_BLW",
    3: "ON",
    4: "TCAS_TARA",
    5: "TCAS_TA",
    6: "TCAS_STBY",
    7: "TRAFFIC_THRT",
    8: "DIGIT_0",
    9: "DIGIT_1",
    10: "DIGIT_2",
    11: "DIGIT_3",
    12: "DIGIT_4",
    13: "DIGIT_5",
    14: "DIGIT_6",
    15: "DIGIT_7",
}

FENIX_XPDR_CHAR_LVAR = "L:N_PED_XPDR_CHAR_DISPLAYED"
FENIX_XPDR_STBY_LVAR = "L:N_FREQ_STANDBY_XPDR_SELECTED"
FENIX_XPDR_ACTIVE_LVAR = "L:N_FREQ_XPDR_SELECTED"

TCAS_CLR_LONG_PRESS_SEC = 0.8
TCAS_CLR_LONG_MAX_HELD_SEC = 1.05
FENIX_CLR_PULSE_COUNT = 3
FENIX_HEVENT_VERIFY_SEC = 0.55

FENIX_DIGIT_LVARS: dict[int, str] = {
    0: "L:S_PED_ATC_0",
    1: "L:S_PED_ATC_1",
    2: "L:S_PED_ATC_2",
    3: "L:S_PED_ATC_3",
    4: "L:S_PED_ATC_4",
    5: "L:S_PED_ATC_5",
    6: "L:S_PED_ATC_6",
    7: "L:S_PED_ATC_7",
}

FENIX_DIGIT_HEVENTS: dict[int, str] = {
    digit: f"A320_Neo_ATC_BTN_{digit}" for digit in range(8)
}

_xpndr_edit_temp: int = 0
_xpndr_edit_pos: int = 0


def reset_xpndr_edit_state() -> None:
    global _xpndr_edit_temp, _xpndr_edit_pos
    _xpndr_edit_temp = 0
    _xpndr_edit_pos = 0


def tcas_key_for_hardware(device_name: str) -> str | None:
    if device_name in TCAS_HARDWARE_KEYS:
        return TCAS_HARDWARE_KEYS[device_name]
    prefix = "InputShifter:"
    if device_name.startswith(prefix):
        try:
            bit = int(device_name[len(prefix) :])
        except ValueError:
            return None
        return TCAS_SHIFTER_KEYS.get(bit)
    return None


def tcas_is_rotary_hardware(device_name: str) -> bool:
    if device_name in ("MS_STBY", "MS_AUTO", "ALT_RPTG_OFF", "ALT_RPTG_ON"):
        return True
    prefix = "InputShifter:"
    if device_name.startswith(prefix):
        try:
            return int(device_name[len(prefix) :]) <= 7
        except ValueError:
            return False
    return False


def tcas_needs_release(device_name: str) -> bool:
    return device_name == "XPDR_1"


def tcas_is_digit_hardware(device_name: str) -> bool:
    key = tcas_key_for_hardware(device_name)
    return key is not None and key.startswith("DIGIT_")


def tcas_is_edit_active(lvar: TcasLvarClient | None) -> bool:
    if lvar is None:
        return False
    raw = lvar.get_fast(FENIX_XPDR_CHAR_LVAR, max_age=999.0)
    if raw is None:
        return False
    count = int(raw)
    return 1 <= count <= 3


def execute_tcas_hardware(
    resolved_name: str, pressed: bool, lvar: TcasLvarClient, backend
) -> bool:
    if resolved_name == "XPDR_1":
        value = 0.0 if pressed else 1.0
        return _set_fenix_value(lvar, "L:S_XPDR_ATC", value)
    if not pressed:
        return False
    key = tcas_key_for_hardware(resolved_name)
    if not key:
        return False
    return execute_tcas_button(key, lvar, backend)


def execute_tcas_button(key: str, lvar: TcasLvarClient, backend) -> bool:
    if key.startswith("DIGIT_"):
        try:
            digit = int(key.split("_", 1)[1])
        except ValueError:
            return False
        sim_time = None
        if backend is not None and hasattr(backend, "get_simvar"):
            for units in ("seconds", "Seconds"):
                raw = backend.get_simvar("SIMULATION TIME", units)
                if raw is not None:
                    sim_time = float(raw)
                    break
        return _press_digit(digit, lvar, sim_time=sim_time)

    handlers = {
        "STBY": lambda: _set_fenix_value(lvar, "L:S_XPDR_OPERATION", 0.0),
        "AUTO": lambda: _set_fenix_value(lvar, "L:S_XPDR_OPERATION", 1.0),
        "ON": lambda: _set_fenix_value(lvar, "L:S_XPDR_OPERATION", 2.0),
        "XPDR1": lambda: _set_fenix_value(lvar, "L:S_XPDR_ATC", 0.0),
        "ALT_OFF": lambda: _set_fenix_value(lvar, "L:S_XPDR_ALTREPORTING", 1.0),
        "ALT_ON": lambda: _set_fenix_value(lvar, "L:S_XPDR_ALTREPORTING", 0.0),
        "IDENT": lambda: _pulse_ident(lvar),
        "TCAS_STBY": lambda: _set_fenix_value(lvar, "L:S_XPDR_MODE", 0.0),
        "TCAS_TA": lambda: _set_fenix_value(lvar, "L:S_XPDR_MODE", 1.0),
        "TCAS_TARA": lambda: _set_fenix_value(lvar, "L:S_XPDR_MODE", 2.0),
        "TRAFFIC_THRT": lambda: _set_fenix_value(lvar, "L:S_XPDR_TCAS_MODE", 0.0),
        "TRAFFIC_ALL": lambda: _set_fenix_value(lvar, "L:S_XPDR_TCAS_MODE", 1.0),
        "TRAFFIC_ABV": lambda: _set_fenix_value(lvar, "L:S_XPDR_TCAS_MODE", 2.0),
        "TRAFFIC_BLW": lambda: _set_fenix_value(lvar, "L:S_XPDR_TCAS_MODE", 3.0),
    }
    handler = handlers.get(key)
    if handler is None:
        return False
    return bool(handler())


def fenix_xpdr_is_blank(lvar: TcasLvarClient | None) -> bool:
    if lvar is None:
        return False
    from app.services.tcas_lvars import is_valid_xpdr_code

    char = lvar.get_fast(FENIX_XPDR_CHAR_LVAR, max_age=0.0)
    if char is not None and int(char) > 0:
        return False
    active = lvar.get_fast(FENIX_XPDR_ACTIVE_LVAR, max_age=0.0)
    stby = lvar.get_fast(FENIX_XPDR_STBY_LVAR, max_age=0.0)
    if is_valid_xpdr_code(active):
        return False
    if is_valid_xpdr_code(stby):
        return False
    return True


def execute_tcas_clr_catchup(
    lvar: TcasLvarClient,
    backend,
    *,
    max_pulses: int = 1,
) -> bool:
    del backend
    if fenix_xpdr_is_blank(lvar):
        return True
    for _ in range(max(1, max_pulses)):
        if fenix_xpdr_is_blank(lvar):
            return True
        if not _pulse_fenix_key("L:S_PED_ATC_CLR", lvar):
            return False
    return fenix_xpdr_is_blank(lvar)


def execute_tcas_clr_press(
    lvar: TcasLvarClient,
    backend,
) -> bool:
    """Kurz-CLR — Fenix S_PED_ATC_CLR (Press/Release, kein N_FREQ-Direktwrite)."""
    del backend
    _ensure_xpdr_on(lvar)
    reset_xpndr_edit_state()
    return _pulse_fenix_key("L:S_PED_ATC_CLR", lvar)


def commit_fenix_squawk(lvar: TcasLvarClient, code: int) -> bool:
    """4. Ziffer übernehmen.

    Die native S_PED_ATC_*-Eingabe setzt den Standby-Squawk in Fenix bereits
    korrekt. Wir spiegeln ihn nur in den aktiven Code. KEIN K:XPNDR_SET mehr —
    die bco16-Wandlung verfälschte den Code (z. B. 3521 → 0541).
    """
    from app.services.tcas_lvars import is_valid_xpdr_code

    if not is_valid_xpdr_code(code):
        return False
    squawk = int(code)
    # Atomar & deterministisch: den kompletten 4-stelligen Code über den
    # BCO16-Trick an K:XPNDR_SET geben (dokumentierte MobiFlight-Methode). Der
    # dezimale Code wird über einen Zwischen-LVar in BCO16 gewandelt — direkt
    # dezimal gesendet verfälscht MSFS ihn (z. B. 3521 -> 0541). Das ersetzt das
    # fehleranfällige Ziffer-für-Ziffer-Timing über S_PED_ATC_X.
    execute_calc(
        f"{squawk} (>L:FENIX_PANEL_XPNDR,number) "
        f"(L:FENIX_PANEL_XPNDR,bco16) (>K:XPNDR_SET)"
    )
    mf_set_lvar(FENIX_XPDR_CHAR_LVAR, 0.0)
    pump_fenix_settle(rounds=4, settle_s=0.05)
    if fenix_squawk_matches(lvar, squawk):
        return True
    # Fallback: Fenix ignoriert evtl. K:XPNDR_SET (eigene Systeme). Dann den
    # Code sauber & gut getaktet über das Fenix-Keypad (S_PED_ATC_X) eintippen.
    return _enter_squawk_via_keypad(lvar, squawk)


def _enter_squawk_via_keypad(lvar: TcasLvarClient, squawk: int) -> bool:
    _ensure_xpdr_on(lvar)
    for _ in range(4):
        fenix_transponder_key("L:S_PED_ATC_CLR", lvar_client=lvar)
        time.sleep(0.06)
    for ch in f"{squawk:04d}":
        name = FENIX_DIGIT_LVARS.get(int(ch))
        if not name or not fenix_transponder_key(name, lvar_client=lvar):
            return False
        time.sleep(0.08)
    mf_set_lvar(FENIX_XPDR_CHAR_LVAR, 0.0)
    pump_fenix_settle(rounds=4, settle_s=0.05)
    return fenix_squawk_matches(lvar, squawk)


def _squawk_to_bcd(code: int) -> int:
    s = f"{int(code):04d}"
    return (int(s[0]) << 12) | (int(s[1]) << 8) | (int(s[2]) << 4) | int(s[3])


def fenix_squawk_matches(lvar: TcasLvarClient, code: int) -> bool:
    from app.services.tcas_lvars import is_valid_xpdr_code

    if not is_valid_xpdr_code(code):
        return False
    target = int(code)
    bcd = _squawk_to_bcd(target)
    for name in (FENIX_XPDR_ACTIVE_LVAR, FENIX_XPDR_STBY_LVAR):
        raw = lvar.get_fast(name, max_age=0.0)
        if raw is not None and int(raw) == target:
            return True
    # (A:TRANSPONDER CODE:1, Number) liefert den BCD-codierten Wert
    # (z. B. 3521 -> 0x3521 = 13601), daher beide Formen vergleichen.
    raw = lvar.get_fast("(A:TRANSPONDER CODE:1, Number)", max_age=0.0)
    if raw is not None and int(raw) in (target, bcd):
        return True
    return False


def _ensure_xpdr_on(lvar: TcasLvarClient) -> None:
    """Fenix akzeptiert Ziffern/CLR oft nur bei AUTO/ON — nicht in STBY."""
    op = lvar.get_fast("L:S_XPDR_OPERATION", max_age=1.0)
    if op is not None and int(op) >= 1:
        return
    mf_set_lvar("L:S_XPDR_OPERATION", 2.0)
    pump_fenix_settle(rounds=1, settle_s=0.02)


def _pulse_fenix_key(
    lvar_name: str,
    lvar: TcasLvarClient,
    *,
    timeout_s: float = 0.35,
) -> bool:
    """Fenix-Taste — ein Impuls (schnell, kein blockierendes Retry)."""
    del timeout_s
    key = lvar_name if lvar_name.startswith("L:") else f"L:{lvar_name}"
    if not fenix_transponder_key(key, lvar_client=lvar):
        return False
    pump_fenix_settle(rounds=2, settle_s=0.02)
    return True


def execute_tcas_clr_release(
    press_duration: float,
    lvar: TcasLvarClient,
    backend,
) -> bool:
    """CLR beim Loslassen — kurz=1×, lang (0,8–1,05 s)=3×."""
    del backend
    _ensure_xpdr_on(lvar)
    reset_xpndr_edit_state()
    if (
        press_duration >= TCAS_CLR_LONG_PRESS_SEC
        and press_duration <= TCAS_CLR_LONG_MAX_HELD_SEC
    ):
        return _pulse_clr_all(lvar)
    if press_duration > TCAS_CLR_LONG_MAX_HELD_SEC:
        return True
    return _pulse_fenix_key("L:S_PED_ATC_CLR", lvar)


def execute_tcas_clr(
    press_duration: float,
    lvar: TcasLvarClient,
    backend,
) -> bool:
    if press_duration >= TCAS_CLR_LONG_PRESS_SEC:
        if not execute_tcas_clr_press(lvar, backend):
            return False
        return execute_tcas_clr_release(press_duration, lvar, backend)
    return execute_tcas_clr_press(lvar, backend)


def process_xpndr_act(
    lvar: TcasLvarClient,
    backend,
    *,
    sim_time: float | None = None,
) -> bool:
    """MobiFlight XPNDR_act-Handler — Ziffer committen (Mapping-Fallback)."""
    act = lvar.get_fast("L:XPNDR_act", max_age=0.0)
    if act is None or float(act) <= 0:
        return False

    key = int(lvar.get_fast("L:XPNDR_key", max_age=0.0) or 0)
    temp = int(lvar.get_fast("L:XPNDR_temp", max_age=0.0) or 0)
    pos = int(lvar.get_fast("L:XPNDR_pos", max_age=0.0) or 0)
    clr = int(lvar.get_fast("L:XPNDR_clr", max_age=0.0) or 0)

    lvar.set("L:XPNDR_act", 0.0)
    if sim_time is not None:
        lvar.set("L:XPNDR_timeout", float(sim_time) + 7.0)
    if clr == 2:
        lvar.set("L:XPNDR_clr", 1.0)

    temp = temp * 10 + key
    pos = min(pos + 1, 4)
    lvar.set("L:XPNDR_temp", float(temp))
    lvar.set("L:XPNDR_pos", float(pos))

    if pos >= 4:
        execute_calc("(L:XPNDR_temp,bco16) (>K:XPNDR_SET)")
        lvar.set("L:XPNDR_timeout", 0.0)
        lvar.set("L:XPNDR_temp", 0.0)
        lvar.set("L:XPNDR_pos", 0.0)
        lvar.set("L:XPNDR_clr", 0.0)
        pump_fenix_settle(rounds=8, settle_s=0.05)
    return True


def apply_xpndr_digit(
    lvar: TcasLvarClient,
    digit: int,
    *,
    sim_time: float | None = None,
) -> bool:
    """XPNDR-Ziffer committen — lokaler Zähler + K:XPNDR_SET bei 4. Ziffer."""
    global _xpndr_edit_temp, _xpndr_edit_pos

    lvar.set("L:XPNDR_act", 0.0)
    if sim_time is not None:
        lvar.set("L:XPNDR_timeout", float(sim_time) + 7.0)

    _xpndr_edit_temp = _xpndr_edit_temp * 10 + int(digit)
    _xpndr_edit_pos = min(_xpndr_edit_pos + 1, 4)
    lvar.set("L:XPNDR_temp", float(_xpndr_edit_temp))
    lvar.set("L:XPNDR_pos", float(_xpndr_edit_pos))
    mf_set_lvar("L:XPNDR_temp", float(_xpndr_edit_temp))
    mf_set_lvar("L:XPNDR_pos", float(_xpndr_edit_pos))

    if _xpndr_edit_pos >= 4:
        execute_calc("(L:XPNDR_temp,bco16) (>K:XPNDR_SET)")
        lvar.set("L:XPNDR_timeout", 0.0)
        lvar.set("L:XPNDR_temp", 0.0)
        lvar.set("L:XPNDR_pos", 0.0)
        lvar.set("L:XPNDR_clr", 0.0)
        mf_set_lvar("L:XPNDR_temp", 0.0)
        mf_set_lvar("L:XPNDR_pos", 0.0)
        mf_set_lvar("L:XPNDR_clr", 0.0)
        reset_xpndr_edit_state()
        pump_fenix_settle(rounds=8, settle_s=0.05)
    return True


def prime_xpndr_edit(lvar: TcasLvarClient) -> None:
    clr = lvar.get_fast("L:XPNDR_clr", max_age=999.0)
    if clr is None or float(clr) <= 0:
        mf_set_lvar("L:XPNDR_clr", 1.0)


def _pulse_clr_all(lvar: TcasLvarClient) -> bool:
    _ensure_xpdr_on(lvar)
    reset_xpndr_edit_state()
    for index in range(FENIX_CLR_PULSE_COUNT):
        if not _pulse_fenix_key("L:S_PED_ATC_CLR", lvar):
            return False
        if index + 1 < FENIX_CLR_PULSE_COUNT:
            time.sleep(0.05)
    return True


def _press_digit(digit: int, lvar: TcasLvarClient, *, sim_time: float | None = None) -> bool:
    """Fenix-Ziffer — wird lokal akkumuliert (Display optimistisch).

    Kein unzuverlässiger S_PED_ATC_X-Tastendruck pro Ziffer mehr: das ließ
    Fenix im Halb-Eingabe-Zustand zurück und verstümmelte den Code. Der
    komplette 4-stellige Code wird am Ende atomar per K:XPNDR_SET gesetzt
    (siehe commit_fenix_squawk).
    """
    del sim_time, lvar
    return digit in FENIX_DIGIT_LVARS


def _press_digit_xpndr_fallback(digit: int, lvar: TcasLvarClient) -> bool:
    """Legacy — apply_xpndr_digit direkt."""
    prime_xpndr_edit(lvar)
    calc = (
        f"{digit} (>L:XPNDR_key) 1 (>L:XPNDR_act) "
        f"(>H:A320_Neo_ATC_BTN_{digit})"
    )
    if not execute_calc(calc):
        return False
    pump_fenix_settle()
    return apply_xpndr_digit(lvar, digit)


def _pulse_ident(lvar: TcasLvarClient) -> bool:
    del lvar
    return fenix_transponder_key("L:S_XPDR_IDENT")


def _set_fenix_value(lvar: TcasLvarClient, name: str, value: float) -> bool:
    if mf_set_lvar(name, value):
        return True
    key = name if name.startswith("L:") else f"L:{name}"
    return bool(lvar.set(key, value))


def _xpdr_full_snapshot(lvar: TcasLvarClient) -> tuple[float | None, float | None, float | None]:
    return (
        lvar.get_fast(FENIX_XPDR_CHAR_LVAR, max_age=0.0),
        lvar.get_fast(FENIX_XPDR_STBY_LVAR, max_age=0.0),
        lvar.get_fast(FENIX_XPDR_ACTIVE_LVAR, max_age=0.0),
    )


def xpdr_snapshot(lvar: TcasLvarClient) -> tuple[float | None, float | None]:
    char, stby, _active = _xpdr_full_snapshot(lvar)
    return char, stby


def _xpdr_changed(
    lvar: TcasLvarClient,
    before: tuple[float | None, float | None, float | None],
    *,
    timeout_s: float = FENIX_HEVENT_VERIFY_SEC,
) -> bool:
    before_char, before_stby, before_active = before
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        pump_fenix_settle(rounds=1, settle_s=0.03)
        char = lvar.get_fast(FENIX_XPDR_CHAR_LVAR, max_age=0.0)
        stby = lvar.get_fast(FENIX_XPDR_STBY_LVAR, max_age=0.0)
        active = lvar.get_fast(FENIX_XPDR_ACTIVE_LVAR, max_age=0.0)
        if (char, stby) != (before_char, before_stby):
            return True
        if (
            active is not None
            and before_active is not None
            and int(active) != int(before_active)
            and int(active) != 8000
        ):
            return True
        time.sleep(0.04)
    return False


def xpdr_changed(
    lvar: TcasLvarClient,
    before: tuple[float | None, float | None],
    *,
    timeout_s: float = 0.75,
) -> bool:
    extended = (before[0], before[1], lvar.get_fast(FENIX_XPDR_ACTIVE_LVAR, max_age=0.0))
    return _xpdr_changed(lvar, extended, timeout_s=timeout_s)
