"""RMP → Fenix LVar-Schreiben.

- **S_PED_RMP*** (Tasten): Python 0→1→0-Impuls — Fenix pollt steigende Flanken.
- **E_PED_RMP*** (Encoder): primär Fenix ``B:FNX320_Input_Knob_PushPull_*_Knob_Inc/Dec``
  (wie Cockpit-Maus). Reines LVar-``++``/absolut meldet oft Erfolg ohne Frequenzwechsel.
"""
from __future__ import annotations

import re
import time

from app.services.wasm_interface_service import WasmInterfaceService

RMP_BUTTON_MIN_HOLD_SEC = 0.50
# Kurz — Fenix braucht die Flanke; zu lang blockiert den Bridge-Thread.
RMP_PULSE_SETTLE_S = 0.02
# ≥ MF-Command-Gap (~22ms), sonst überschreibt ACP den Buffer bevor WASM liest.
# Kurz — langer Sleep im Encoder-Tick blockiert den Bridge-Thread (alle COMs tot).
# Kein Sleep im Encoder-Tick — settle nur als MF-Gap-Hinweis; 0 = Bridge bleibt flüssig.
RMP_ENCODER_SETTLE_S = 0.0
RMP_ENCODER_FAST_SETTLE_S = 0.02
RMP_ENCODER_CATCHUP_MAX = 1
RMP_ENCODER_CALC_RETRIES = 1
RMP_ENCODER_CALC_RETRY_GAP_S = 0.0

_E_PED_RE = re.compile(
    r"^L:E_PED_RMP([123])_(INNER|OUTER)$", re.IGNORECASE
)

# Fenix E_PED_* — lokaler Zähler wenn Push-Cache leer (sonst immer 0→1→1…).
_ped_rmp_enc_track: dict[str, int] = {}
_rmp_enc_method_cache: dict[str, str] = {}


def _normalize_lvar(name: str) -> str:
    key = (name or "").strip()
    if not key:
        return ""
    return key if key.startswith("L:") else f"L:{key}"


def _short_name(name: str) -> str:
    key = _normalize_lvar(name)
    return key[2:] if key.startswith("L:") else key


def note_e_ped_rmp_push(name: str, value: float) -> None:
    """WASM-Push — lokalen Encoder-Zähler synchron halten."""
    short = _short_name(name)
    if short:
        _ped_rmp_enc_track[short] = int(value)


def _client():
    svc = WasmInterfaceService.instance()
    if not svc.is_connected:
        return None
    with svc._lock:
        return svc._client


def _write_lvar_calc_literal(
    name: str, value: float, *, sim_backend=None
) -> bool:
    key = _normalize_lvar(name)
    if not key:
        return False
    if float(value).is_integer():
        literal = str(int(value))
    else:
        literal = format(float(value), ".6g")
    calc = f"{literal} (>{key})"
    mf_cmds = (
        f"MF.SimVars.Set.1 {calc}",
        f"MF.SimVars.Set.({key}) {literal} (>{key})",
    )

    if sim_backend is not None:
        send = getattr(sim_backend, "send_lvar_calc_code", None) or getattr(
            sim_backend, "send_calc_code", None
        )
        if send is not None and send(calc):
            from app.services.sim_backend.wasm_push import emit_lvar_push

            emit_lvar_push(key, float(value))
            return True

    svc = WasmInterfaceService.instance()
    for mf_cmd in mf_cmds:
        if svc.is_connected and svc.send_mf_command(
            mf_cmd, settle_s=RMP_ENCODER_SETTLE_S, lane="rmp"
        ):
            from app.services.sim_backend.wasm_push import emit_lvar_push

            emit_lvar_push(key, float(value))
            return True

    client = _client()
    if client is not None:
        for mf_cmd in mf_cmds:
            try:
                if client.run_command(
                    mf_cmd, settle_s=RMP_ENCODER_SETTLE_S, lane="rmp"
                ):
                    from app.services.sim_backend.wasm_push import emit_lvar_push

                    emit_lvar_push(key, float(value))
                    return True
            except TypeError:
                try:
                    if client.run_command(mf_cmd, settle_s=RMP_ENCODER_SETTLE_S):
                        from app.services.sim_backend.wasm_push import emit_lvar_push

                        emit_lvar_push(key, float(value))
                        return True
                except Exception:
                    pass
            except Exception:
                pass

    try:
        from app.services.sim_backend.fenix_wasm_gateway import send_calc_code

        for mf_cmd in mf_cmds:
            if send_calc_code(mf_cmd):
                from app.services.sim_backend.wasm_push import emit_lvar_push

                emit_lvar_push(key, float(value))
                return True
    except Exception:
        pass

    return False


def _write_lvar_direct(name: str, value: float, *, sim_backend=None) -> bool:
    key = _normalize_lvar(name)
    if not key:
        return False
    svc = WasmInterfaceService.instance()
    if svc.is_connected and svc.set_lvar(key, float(value), lane="rmp"):
        from app.services.sim_backend.wasm_push import emit_lvar_push

        emit_lvar_push(key, float(value))
        note_e_ped_rmp_push(key, float(value))
        return True
    client = _client()
    if client is not None:
        try:
            client.set_lvar(key, float(value), lane="rmp")
            from app.services.sim_backend.wasm_push import emit_lvar_push

            emit_lvar_push(key, float(value))
            note_e_ped_rmp_push(key, float(value))
            return True
        except TypeError:
            try:
                client.set_lvar(key, float(value))
                from app.services.sim_backend.wasm_push import emit_lvar_push

                emit_lvar_push(key, float(value))
                note_e_ped_rmp_push(key, float(value))
                return True
            except Exception:
                pass
        except Exception:
            pass
    if _write_lvar_calc_literal(key, value, sim_backend=sim_backend):
        note_e_ped_rmp_push(key, float(value))
        return True
    return False


def _read_lvar_cached(name: str) -> int | None:
    key = _normalize_lvar(name)
    if not key:
        return None
    from app.services.sim_backend.wasm_push import lvar_cache_get

    for max_age in (0.8, 999.0):
        raw = lvar_cache_get(key, max_age=max_age)
        if raw is not None:
            return int(raw)
    return None


def _read_e_ped_counter(name: str) -> int:
    key = _normalize_lvar(name)
    short = _short_name(key)
    raw = _read_lvar_cached(key)
    if raw is not None:
        _ped_rmp_enc_track[short] = int(raw)
        return int(raw)
    return int(_ped_rmp_enc_track.get(short, 0))


def pump_fenix_settle(*, rounds: int = 1, settle_s: float = RMP_PULSE_SETTLE_S) -> None:
    if float(settle_s) <= 0.0:
        return
    svc = WasmInterfaceService.instance()
    run_pump = getattr(svc, "run_pump", None)
    for _ in range(rounds):
        if svc.is_connected and run_pump is not None:
            run_pump(settle_s=settle_s)
        else:
            time.sleep(settle_s)


def fenix_rmp_begin_pulse(
    name: str,
    *,
    min_hold_sec: float = RMP_BUTTON_MIN_HOLD_SEC,
    sim_backend=None,
) -> tuple[bool, float]:
    """LOW → HIGH; Rückgabe = frühester Zeitpunkt für LOW (monotonic)."""
    key = _normalize_lvar(name)
    if not key:
        return False, 0.0
    # Wie MobiFlight: 0→1 Impuls. Kein Extra-++ — das verdoppelt/zerstört
    # VHF/NAV-Tasten (MF setzt nur 1 onPress / 0 onRelease).
    svc = WasmInterfaceService.instance()
    if svc.is_connected:
        low_ok = svc.send_mf_command(
            f"MF.SimVars.Set.1 0 (>{key})",
            settle_s=0.02,
            lane="rmp",
        )
        high_ok = svc.send_mf_command(
            f"MF.SimVars.Set.1 1 (>{key})",
            settle_s=0.03,
            lane="rmp",
        )
        if low_ok and high_ok:
            return True, time.monotonic() + max(0.05, float(min_hold_sec))
    if not _write_lvar_direct(key, 0.0, sim_backend=sim_backend):
        return False, 0.0
    if not _write_lvar_direct(key, 1.0, sim_backend=sim_backend):
        return False, 0.0
    return True, time.monotonic() + max(0.05, float(min_hold_sec))


def fenix_rmp_end_pulse(name: str, *, sim_backend=None) -> bool:
    return _write_lvar_direct(name, 0.0, sim_backend=sim_backend)


def _purge_competing_lvar_writes() -> None:
    """No-op: kein Panel darf Volume/Writes eines anderen verwerfen."""
    return


def _fenix_rmp_bvar_inc_dec(key: str, sign: int) -> tuple[str, str] | None:
    """B:FNX320_Input_Knob_PushPull_E_PED_RMPn_*_Knob_Inc/Dec aus LVar-Namen."""
    match = _E_PED_RE.match(key)
    if not match:
        return None
    ring = match.group(2).upper()
    # Template: FNX320_Input_Knob_PushPull_#VAR_NAME#_Knob_Inc
    # VAR_NAME in Cockpit_Behavior ist ohne L: — z.B. E_PED_RMP1_OUTER
    short = _short_name(key)
    suffix = "Inc" if sign > 0 else "Dec"
    bvar = f"B:FNX320_Input_Knob_PushPull_{short}_Knob_{suffix}"
    _ = ring
    return bvar, f"1 (>{bvar})"


def _strip_mf_set_prefix(mf_cmd: str) -> str:
    """``MF.SimVars.Set.<rpn>`` → rohes RPN für Gateway."""
    text = (mf_cmd or "").strip()
    upper = text.upper()
    if upper.startswith("MF.SIMVARS.SET."):
        return text.split(".", 3)[3] if text.count(".") >= 3 else text
    return text


def _standby_lvar_for_ped(key: str) -> tuple[str, int] | None:
    """E_PED_RMPn_{INNER|OUTER} → N_PED_STDBY + Schrittweite (kHz)."""
    match = _E_PED_RE.match(_normalize_lvar(key))
    if not match:
        return None
    from app.services.rmp_lvars import RMP_INNER_STEP_HZ, RMP_OUTER_STEP_HZ

    rmp_num = int(match.group(1))
    ring = match.group(2).upper()
    step = RMP_INNER_STEP_HZ if ring == "INNER" else RMP_OUTER_STEP_HZ
    return f"L:N_PED_RMP{rmp_num}_STDBY", int(step)


def _read_hz_lvar(name: str) -> int | None:
    key = _normalize_lvar(name)
    if not key:
        return None
    from app.services.sim_backend.wasm_push import lvar_cache_get

    for max_age in (0.15, 0.8, 999.0):
        raw = lvar_cache_get(key, max_age=max_age)
        if raw is not None:
            try:
                return int(raw)
            except (TypeError, ValueError):
                return None
    client = _client()
    if client is not None:
        get = getattr(client, "get_lvar", None)
        if get is not None:
            try:
                raw = get(key)
                if raw is not None:
                    return int(raw)
            except Exception:
                pass
    return None


def _send_one_mf(mf_cmd: str, *, settle_s: float) -> bool:
    svc = WasmInterfaceService.instance()
    if svc.is_connected and svc.send_mf_command(
        mf_cmd, settle_s=settle_s, lane="rmp"
    ):
        return True
    client = _client()
    if client is not None:
        try:
            if client.run_command(mf_cmd, settle_s=settle_s, lane="rmp"):
                return True
        except TypeError:
            try:
                if client.run_command(mf_cmd, settle_s=settle_s):
                    return True
            except Exception:
                pass
        except Exception:
            pass
    try:
        from app.services.sim_backend.fenix_wasm_gateway import send_calc_code

        if send_calc_code(_strip_mf_set_prefix(mf_cmd)):
            return True
    except Exception:
        pass
    return False


def _fenix_rmp_encoder_calc_tick(
    key: str,
    sign: int,
    *,
    new_val: int,
    sim_backend=None,
) -> bool:
    """E_PED_RMP* — genau EIN MF-Befehl pro Detent.

    Gleiches ``MF.SimVars.Set.1 …``-Format wie funktionierendes XFER
    (``Set.1 (L:S_PED_…) ++ (>L:…)``). ``Set.(L:…)`` ohne ``1`` wird vom
    MobiFlight-WASM oft nicht als Calc ausgeführt.
    """
    _ = (sim_backend, new_val)
    settle = RMP_ENCODER_SETTLE_S
    op = "++" if sign > 0 else "--"
    # Primär wie funktionierendes XFER: Set.1 + RPN ++/-- .
    calc_pp = f"({key}) {op} (>{key})"
    return _send_one_mf(f"MF.SimVars.Set.1 {calc_pp}", settle_s=settle)


def _stby_moved(before: int | None, after: int | None) -> bool:
    if after is None:
        return False
    if before is None:
        return True
    return int(after) != int(before)


def _stby_step_ok(
    before: int | None,
    after: int | None,
    *,
    sign: int,
    step_hz: int,
    outer: bool = False,
) -> bool:
    """STBY muss pro Detent in erwarteter Richtung und Größe springen."""
    from app.services.rmp_lvars import RMP_STDBY_SIM_MATCH_TOLERANCE_HZ

    if after is None:
        return False
    if before is None:
        return True
    delta = int(after) - int(before)
    if delta == 0:
        return False
    if sign > 0 and delta < 0:
        return False
    if sign < 0 and delta > 0:
        return False
    if outer:
        # Fenix-Außenring: oft ganze MHz (122850 → 123000), nicht exakt +1000.
        before_mhz = int(before) // 1000
        after_mhz = int(after) // 1000
        mhz_delta = after_mhz - before_mhz
        if mhz_delta == 0:
            return False
        return (mhz_delta > 0) == (sign > 0)
    expected = sign * int(step_hz)
    tol = max(int(RMP_STDBY_SIM_MATCH_TOLERANCE_HZ), abs(expected) // 5)
    return abs(delta - expected) <= tol


def fenix_rmp_encoder_tick(
    name: str,
    delta: int,
    *,
    panel: str = "RMP",
    port: str = "",
    sim_backend=None,
    max_steps: int = 1,
) -> int:
    """Fenix E_PED_RMP* — E_PED ++/-- wie XFER; Erfolg nur wenn STBY in Fenix springt."""
    key = _normalize_lvar(name)
    if not key:
        return 0
    try:
        raw = int(delta)
    except (TypeError, ValueError):
        return 0
    if raw == 0:
        return 0
    sign = 1 if raw > 0 else -1
    steps = min(max(1, abs(raw)), max(1, int(max_steps)), RMP_ENCODER_CATCHUP_MAX)

    short = _short_name(key)
    tracked = int(_read_e_ped_counter(key))

    from app.services.serial_diag import record_wasm

    settle = RMP_ENCODER_FAST_SETTLE_S
    stby_info = _standby_lvar_for_ped(key)
    stby_lvar = stby_info[0] if stby_info else None
    step_hz = int(stby_info[1]) if stby_info else 0
    outer_ring = "OUTER" in key.upper()
    before_hz: int | None = None

    op = "++" if sign > 0 else "--"
    e_ped_cmd = f"MF.SimVars.Set.1 ({key}) {op} (>{key})"

    sent = 0
    for _ in range(steps):
        step_before = _read_hz_lvar(stby_lvar) if stby_lvar else before_hz
        mf_ok = _send_one_mf(e_ped_cmd, settle_s=settle)
        if not mf_ok:
            break
        if stby_lvar:
            pump_fenix_settle(rounds=2, settle_s=0.04)
            step_after = _read_hz_lvar(stby_lvar)
            if _stby_step_ok(
                step_before,
                step_after,
                sign=sign,
                step_hz=step_hz,
                outer=outer_ring,
            ):
                sent += 1
                tracked += sign
                before_hz = step_after
            elif step_before is None:
                sent += 1
                tracked += sign
                before_hz = step_after
            elif _stby_moved(step_before, step_after) and (
                (sign > 0 and int(step_after) > int(step_before))
                or (sign < 0 and int(step_after) < int(step_before))
            ):
                # MF akzeptiert, STBY springt leicht versetzt — nicht als Fehler werten.
                sent += 1
                tracked += sign
                before_hz = step_after
            else:
                break
        else:
            sent += 1
            tracked += sign

    if sent > 0:
        _ped_rmp_enc_track[short] = tracked
        _rmp_enc_method_cache[short] = "e_ped"
        record_wasm(
            panel,
            port,
            f"E_PED {key} x{sent} ({'+' if sign > 0 else '-'}) -> {before_hz}",
        )
        return sent

    # Fallback: Fenix Cockpit-Knob (B:), falls E_PED allein nicht greift.
    bvar_pair = _fenix_rmp_bvar_inc_dec(key, sign)
    if bvar_pair is not None and stby_lvar and step_hz > 0:
        bvar, rpn = bvar_pair
        step_before = _read_hz_lvar(stby_lvar)
        if _send_one_mf(f"MF.SimVars.Set.1 {rpn}", settle_s=settle):
            pump_fenix_settle(rounds=2, settle_s=0.04)
            step_after = _read_hz_lvar(stby_lvar)
            if _stby_step_ok(
                step_before,
                step_after,
                sign=sign,
                step_hz=step_hz,
                outer=outer_ring,
            ) or _stby_moved(step_before, step_after):
                tracked += sign
                _ped_rmp_enc_track[short] = tracked
                _rmp_enc_method_cache[short] = "bvar"
                record_wasm(
                    panel,
                    port,
                    f"BVAR {bvar} ({'+' if sign > 0 else '-'}) -> {step_after}",
                )
                return 1

    return 0


def _fenix_rmp_s_ped_calc_tick(name: str, delta: int, *, sim_backend=None) -> bool:
    """S_PED_RMP* (++/--) — Fenix reagiert zuverlässig auf MF-Calc, nicht nur set_lvar."""
    key = _normalize_lvar(name)
    if not key:
        return False
    sign = 1 if int(delta) > 0 else -1
    if int(delta) == 0:
        return False
    op = "++" if sign > 0 else "--"
    calc = f"({key}) {op} (>{key})"
    mf_cmds = (
        f"MF.SimVars.Set.1 {calc}",
        f"MF.SimVars.Set.({key}) {op} (>{key})",
    )

    if sim_backend is not None:
        send = getattr(sim_backend, "send_lvar_calc_code", None) or getattr(
            sim_backend, "send_calc_code", None
        )
        if send is not None and send(calc):
            pump_fenix_settle(rounds=1, settle_s=RMP_PULSE_SETTLE_S)
            return True

    svc = WasmInterfaceService.instance()
    for mf_cmd in mf_cmds:
        if svc.is_connected and svc.send_mf_command(
            mf_cmd, settle_s=RMP_PULSE_SETTLE_S, lane="rmp"
        ):
            pump_fenix_settle(rounds=1, settle_s=RMP_PULSE_SETTLE_S)
            return True

    client = _client()
    if client is not None:
        for mf_cmd in mf_cmds:
            try:
                if client.run_command(
                    mf_cmd, settle_s=RMP_PULSE_SETTLE_S, lane="rmp"
                ):
                    pump_fenix_settle(rounds=1, settle_s=RMP_PULSE_SETTLE_S)
                    return True
            except TypeError:
                try:
                    if client.run_command(mf_cmd, settle_s=RMP_PULSE_SETTLE_S):
                        pump_fenix_settle(rounds=1, settle_s=RMP_PULSE_SETTLE_S)
                        return True
                except Exception:
                    pass
            except Exception:
                pass

    try:
        from app.services.sim_backend.fenix_wasm_gateway import send_calc_code

        for mf_cmd in mf_cmds:
            if send_calc_code(mf_cmd):
                pump_fenix_settle(rounds=1, settle_s=RMP_PULSE_SETTLE_S)
                return True
    except Exception:
        pass

    return False


def fenix_rmp_xfer(name: str, *, sim_backend=None) -> bool:
    """Fenix XFR — nur MF-Calc ++ (direkter set_lvar auf S_PED_XFER tauscht nicht)."""
    key = _normalize_lvar(name)
    if not key:
        return False
    calc = f"({key}) ++ (>{key})"
    mf_cmds = (
        f"MF.SimVars.Set.1 {calc}",
        f"MF.SimVars.Set.({key}) ++ (>{key})",
    )

    if sim_backend is not None:
        send = getattr(sim_backend, "send_lvar_calc_code", None) or getattr(
            sim_backend, "send_calc_code", None
        )
        if send is not None and send(calc):
            pump_fenix_settle(rounds=1, settle_s=RMP_PULSE_SETTLE_S)
            return True

    svc = WasmInterfaceService.instance()
    for mf_cmd in mf_cmds:
        if svc.is_connected and svc.send_mf_command(
            mf_cmd, settle_s=RMP_PULSE_SETTLE_S, lane="rmp"
        ):
            pump_fenix_settle(rounds=1, settle_s=RMP_PULSE_SETTLE_S)
            return True

    client = _client()
    if client is not None:
        for mf_cmd in mf_cmds:
            try:
                if client.run_command(
                    mf_cmd, settle_s=RMP_PULSE_SETTLE_S, lane="rmp"
                ):
                    pump_fenix_settle(rounds=1, settle_s=RMP_PULSE_SETTLE_S)
                    return True
            except TypeError:
                try:
                    if client.run_command(mf_cmd, settle_s=RMP_PULSE_SETTLE_S):
                        pump_fenix_settle(rounds=1, settle_s=RMP_PULSE_SETTLE_S)
                        return True
                except Exception:
                    pass
            except Exception:
                pass

    try:
        from app.services.sim_backend.fenix_wasm_gateway import send_calc_code

        for mf_cmd in mf_cmds:
            if send_calc_code(mf_cmd):
                pump_fenix_settle(rounds=1, settle_s=RMP_PULSE_SETTLE_S)
                return True
    except Exception:
        pass

    return False


def fenix_rmp_increment(name: str, *, steps: int = 1, sim_backend=None) -> bool:
    count = max(0, int(steps))
    if count <= 0:
        return False
    key = _normalize_lvar(name)
    use_calc = "E_PED_RMP" not in key.upper()
    for _ in range(count):
        if use_calc:
            if not _fenix_rmp_s_ped_calc_tick(name, 1, sim_backend=sim_backend):
                return False
        elif not fenix_rmp_encoder_tick(name, 1, sim_backend=sim_backend):
            return False
    return True


def fenix_rmp_decrement(name: str, *, steps: int = 1, sim_backend=None) -> bool:
    count = max(0, int(steps))
    if count <= 0:
        return False
    key = _normalize_lvar(name)
    use_calc = "E_PED_RMP" not in key.upper()
    for _ in range(count):
        if use_calc:
            if not _fenix_rmp_s_ped_calc_tick(name, -1, sim_backend=sim_backend):
                return False
        elif not fenix_rmp_encoder_tick(name, -1, sim_backend=sim_backend):
            return False
    return True


def fenix_rmp_set_literal(name: str, value: float, *, sim_backend=None) -> bool:
    return _write_lvar_direct(name, value, sim_backend=sim_backend)


def fenix_rmp_encoder_rpn(
    name: str,
    delta: int,
    *,
    panel: str = "RMP",
    port: str = "",
    sim_backend=None,
) -> bool:
    """Kompatibilitäts-Wrapper — True wenn mindestens ein Tick gesendet wurde."""
    return bool(
        fenix_rmp_encoder_tick(
            name,
            delta,
            panel=panel,
            port=port,
            sim_backend=sim_backend,
        )
    )
