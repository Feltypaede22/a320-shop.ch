"""Fenix ATC-TCAS — Squawk-Anzeige (4 Ziffern, getrennt vom RMP)."""
from __future__ import annotations

TCAS_DISPLAY_WIDTH = 4

FENIX_XPDR_CHAR_LVAR = "L:N_PED_XPDR_CHAR_DISPLAYED"
FENIX_XPDR_ACTIVE_LVAR = "L:N_FREQ_XPDR_SELECTED"
FENIX_XPDR_STBY_LVAR = "L:N_FREQ_STANDBY_XPDR_SELECTED"
FENIX_XPDR_TEST_LVAR = "L:FNX2PLD_xpdr"
FENIX_XPDR_INVALID_CODES = frozenset({8000, 8888})


def is_valid_xpdr_code(code: int | None) -> bool:
    if code is None:
        return False
    value = int(code)
    return value > 0 and value not in FENIX_XPDR_INVALID_CODES


TCAS_SHIFT_LED_BITS: dict[str, int] = {
    "TRAFFIC_ALL": 0,
    "TRAFFIC_ABV": 1,
    "TRAFFIC_BLW": 2,
    "ON": 3,
    "TCAS_TARA": 4,
    "TCAS_TA": 5,
    "TCAS_STBY": 6,
    "TRAFFIC_THRT": 7,
}


def tcas_rotary_led_mask(lvars, *, max_age: float = 0.15) -> int:
    indicators = read_tcas_indicators(lvars, max_age=max_age)
    mask = 0
    for key, bit in TCAS_SHIFT_LED_BITS.items():
        if indicators.get(key):
            mask |= 1 << bit
    return mask


def read_tcas_indicators(lvars, *, max_age: float = 0.05) -> dict[str, bool]:
    get = lvars.get_fast if hasattr(lvars, "get_fast") else lvars.get

    operation = _read_indicator_int(get, "L:S_XPDR_OPERATION", max_age)
    if operation is None:
        operation = int(get("L:A32NX_TRANSPONDER_MODE", max_age=max_age) or 0)

    alt = _read_indicator_int(get, "L:S_XPDR_ALTREPORTING", max_age)
    if alt is None:
        alt = int(get("L:A32NX_SWITCH_ATC_ALT", max_age=max_age) or 0)

    tcas = _read_indicator_int(get, "L:S_XPDR_MODE", max_age)
    if tcas is None:
        tcas = int(get("L:A32NX_SWITCH_TCAS_Position", max_age=max_age) or 0)

    traffic = _read_indicator_int(get, "L:S_XPDR_TCAS_MODE", max_age)
    if traffic is None:
        traffic = int(get("L:A32NX_SWITCH_TCAS_TRAFFIC_POSITION", max_age=max_age) or 0)

    xpdr = _read_indicator_int(get, "L:S_XPDR_ATC", max_age)
    if xpdr is None:
        xpdr = int(get("L:A32NX_TRANSPONDER_SYSTEM", max_age=max_age) or 0)

    return {
        "STBY": operation == 0,
        "AUTO": operation == 1,
        "ON": operation == 2,
        "ALT_OFF": alt == 1,
        "ALT_ON": alt == 0,
        "XPDR1": xpdr == 0,
        "XPDR2": xpdr == 1,
        "TCAS_STBY": tcas == 0,
        "TCAS_TA": tcas == 1,
        "TCAS_TARA": tcas == 2,
        "TRAFFIC_THRT": traffic == 0,
        "TRAFFIC_ALL": traffic == 1,
        "TRAFFIC_ABV": traffic == 2,
        "TRAFFIC_BLW": traffic == 3,
    }


def _read_indicator_int(get, name: str, max_age: float) -> int | None:
    raw = get(name, max_age=max_age)
    if raw is None:
        return None
    return int(raw)


def format_tcas_squawk_display(
    lvars,
    *,
    simvars=None,
    max_age: float = 0.05,
    squawk_cache: int | None = None,
) -> tuple[str, int | None]:
    """Liefert 4-Ziffern-Text für TCAS (nicht RMP-Frequenz)."""
    get = lvars.get_fast if hasattr(lvars, "get_fast") else lvars.get

    fenix_text = format_fenix_xpdr_display(get, max_age=max_age)
    if fenix_text is not None:
        freq = _read_squawk_code(get, simvars, max_age)
        cache = int(freq) if is_valid_xpdr_code(freq) else squawk_cache
        return fenix_text, cache

    clr = get("L:XPNDR_clr", max_age=max_age)
    if clr is not None and float(clr) > 0:
        pos_raw = get("L:XPNDR_pos", max_age=max_age)
        temp_raw = get("L:XPNDR_temp", max_age=max_age)
        pos = int(pos_raw or 0)
        temp = int(temp_raw or 0)
        code = f"{temp:04d}"[-4:]
        if pos == 0:
            return "    ", squawk_cache
        if pos == 1:
            return "@   ", squawk_cache
        if pos == 2:
            return f"@{code[1:].rjust(3)}", squawk_cache
        if pos == 3:
            return f"@{code[2:].rjust(2)}", squawk_cache
        return code.rjust(4), squawk_cache

    freq = _read_squawk_code(get, simvars, max_age)
    if is_valid_xpdr_code(freq):
        return f"{freq:04d}"[-4:], int(freq)

    if freq == 8000:
        return "    ", None

    if squawk_cache is not None:
        return f"{squawk_cache:04d}"[-4:], squawk_cache

    return "    ", squawk_cache


def format_fenix_xpdr_display(
    get, *, max_age: float = 0.05, allow_partial: bool = True
) -> str | None:
    """Fenix Squawk — MAQ-Routing: N_PED_XPDR_CHAR_DISPLAYED + Standby/Active."""
    ages = (max_age, 2.0) if max_age < 2.0 else (max_age,)

    test_raw = None
    for age in ages:
        test_raw = get(FENIX_XPDR_TEST_LVAR, max_age=age)
        if test_raw is not None:
            break
    if test_raw is not None and int(test_raw) == 8888:
        return None

    char_raw = None
    for age in ages:
        char_raw = get(FENIX_XPDR_CHAR_LVAR, max_age=age)
        if char_raw is not None:
            break
    if char_raw is not None:
        char_count = int(char_raw)
        if char_count == 0:
            active = _read_lvar_int(get, FENIX_XPDR_ACTIVE_LVAR, ages)
            if active is not None and is_valid_xpdr_code(active):
                return f"{active:04d}"[-4:]
            if active is not None and active == 8000:
                return "    "
        if allow_partial and 1 <= char_count <= 3:
            stby = _read_lvar_int(get, FENIX_XPDR_STBY_LVAR, ages)
            if stby is not None:
                if stby < 0 or not is_valid_xpdr_code(stby):
                    return "    "
                return format_partial_entry(stby, char_count)
        if char_count >= 4:
            stby = _read_lvar_int(get, FENIX_XPDR_STBY_LVAR, ages)
            if stby is not None and is_valid_xpdr_code(stby):
                return f"{stby:04d}"[-4:]
            active = _read_lvar_int(get, FENIX_XPDR_ACTIVE_LVAR, ages)
            if active is not None and is_valid_xpdr_code(active):
                return f"{active:04d}"[-4:]

    # Nicht in Eingabe (char 0): der ÜBERNOMMENE Code steht im AKTIVEN LVar.
    # Standby hält nach dem Commit oft Eingabe-Reste (z. B. 0545/5455) und darf
    # die Anzeige dann nicht überschreiben.
    active = _read_lvar_int(get, FENIX_XPDR_ACTIVE_LVAR, ages)
    if active is not None:
        if is_valid_xpdr_code(active):
            return f"{active:04d}"[-4:]
        if active == 8000 or active < 0:
            return "    "

    stby = _read_lvar_int(get, FENIX_XPDR_STBY_LVAR, ages)
    if stby is not None:
        if stby < 0:
            return "    "
        if is_valid_xpdr_code(stby):
            return f"{stby:04d}"[-4:]
        if stby == 8000:
            return "    "

    return None


def _read_lvar_int(get, name: str, ages: tuple[float, ...]) -> int | None:
    for age in ages:
        raw = get(name, max_age=age)
        if raw is not None:
            return int(raw)
    return None


def format_partial_entry(stby: int, char_count: int) -> str:
    """Fenix Squawk-Eingabe — linke N Ziffern der Standby-Frequenz."""
    if char_count <= 0:
        return "    "
    if char_count >= 4:
        return f"{int(stby):04d}"[-4:]
    code = str(int(stby))
    shown = (code or "0")[:char_count]
    return shown.ljust(TCAS_DISPLAY_WIDTH)


def format_tcas_partial_display(char_count: int, stby: int) -> str:
    return format_partial_entry(stby, char_count)


def squawk_digits_from_display(text: str | None, *, code: int | None = None) -> str:
    """Eingegebene Ziffern ohne Leerzeichen — führende Nullen aus Anzeige erhalten."""
    if text:
        digits = text.replace(" ", "")
        if digits.isdigit() and digits:
            return digits[:4]
    if code is not None and is_valid_xpdr_code(code):
        return f"{int(code):04d}"
    return ""


def tcas_optimistic_after_clr(
    *,
    char_count: int,
    stby: int,
    active: int,
    display_digits: str = "",
) -> tuple[str, int, int]:
    """Lokale CLR-Vorschau — stringbasiert (0043 → 004 → …)."""
    del char_count, stby, active
    digits = display_digits.replace(" ", "")
    if not digits:
        return "    ", 0, 0
    new_digits = digits[:-1]
    if not new_digits:
        return "    ", 0, 0
    char_count = len(new_digits)
    return new_digits.ljust(TCAS_DISPLAY_WIDTH), char_count, int(new_digits)


def tcas_optimistic_after_digit(
    *,
    char_count: int,
    stby: int,
    active: int,
    digit: int,
    display_digits: str = "",
) -> tuple[str, int, int]:
    """Lokale Ziffern-Vorschau — stringbasiert."""
    del char_count, stby, active
    d = max(0, min(9, int(digit)))
    digits = display_digits.replace(" ", "")
    if len(digits) >= 4:
        digits = str(d)
    elif not digits:
        digits = str(d)
    else:
        digits = f"{digits}{d}"[:4]
    char_count = len(digits)
    if char_count >= 4:
        code = int(digits)
        return digits, 4, code
    return digits.ljust(TCAS_DISPLAY_WIDTH), char_count, int(digits) if digits else 0


def _read_squawk_code(get, simvars, max_age: float) -> int | None:
    ages = (max_age, 2.0) if max_age < 2.0 else (max_age,)
    for age in ages:
        for name in (
            FENIX_XPDR_ACTIVE_LVAR,
            FENIX_XPDR_STBY_LVAR,
        ):
            freq_raw = get(name, max_age=age)
            if freq_raw is not None and is_valid_xpdr_code(int(freq_raw)):
                return int(freq_raw)
        for name in (
            "L:TRANSPONDER CODE:1",
            "L:XMLVAR_TransponderCode",
            "L:A32NX_TRANSPONDER_CODE",
        ):
            raw = get(name, max_age=age)
            if raw is not None and is_valid_xpdr_code(int(raw)):
                return int(raw)
        from app.services.sim_backend.wasm_push import lvar_cache_get

        for sim_key in (
            "(A:TRANSPONDER CODE:1, Number)",
            "A:TRANSPONDER CODE:1",
        ):
            cached = lvar_cache_get(sim_key, max_age=age if age > 0 else 999.0)
            if cached is not None and is_valid_xpdr_code(int(cached)):
                return int(cached)
    if simvars is not None:
        get_simvar = getattr(simvars, "get_simvar", None)
        if get_simvar is not None:
            code = get_simvar("TRANSPONDER CODE:1", "Number")
            if is_valid_xpdr_code(code):
                return int(code)
        get_fn = getattr(simvars, "get", None)
        if get_fn is not None:
            code = get_fn("TRANSPONDER CODE:1", "Number")
            if is_valid_xpdr_code(code):
                return int(code)
    return None
