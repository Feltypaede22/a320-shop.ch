"""ATC-TCAS Schreiben — wasm_interface.py (Fenix S_PED_ATC_* Press/Release)."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from app.services.wasm_interface_service import WasmInterfaceService

if TYPE_CHECKING:
    from app.services.tcas_lvar_client import TcasLvarClient

TCAS_PULSE_GAP_S = 0.045
TCAS_MF_SETTLE_S = 0.05
TCAS_DIGIT_SETTLE_S = 0.05

# Fenix zählt S_PED_ATC_* intern hoch; ohne Push-Cache sonst immer 0+2=2 (kein Effekt).
_ped_atc_track: dict[str, int] = {}


def _client():
    svc = WasmInterfaceService.instance()
    if not svc.is_connected:
        return None
    with svc._lock:
        return svc._client


def _write_lvar_direct(name: str, value: float) -> bool:
    key = name if name.startswith("L:") else f"L:{name}"
    # PanelHubRmp ist bei diesem Rig der einzige MF-Client, den Fenix zuverlässig
    # ausführt — tcas/acp/other lieferten oft OK ohne Effekt.
    try:
        from app.services.fenix_mf_write import fenix_mf_set_lvar

        if fenix_mf_set_lvar(key, float(value), settle_s=0.02):
            from app.services.sim_backend.wasm_push import emit_lvar_push

            emit_lvar_push(key, float(value))
            return True
    except Exception:
        pass
    client = _client()
    if client is None:
        return False
    try:
        client.set_lvar(key, float(value), lane="rmp")
        from app.services.sim_backend.wasm_push import emit_lvar_push

        emit_lvar_push(key, float(value))
        return True
    except TypeError:
        try:
            client.set_lvar(key, float(value))
            from app.services.sim_backend.wasm_push import emit_lvar_push

            emit_lvar_push(key, float(value))
            return True
        except Exception:
            return False
    except Exception:
        return False


def _read_ped_atc(short: str, lvar_client: TcasLvarClient | None = None) -> int:
    key = f"L:{short}"
    if lvar_client is not None:
        raw = lvar_client.get_fast(key, max_age=0.8)
        if raw is not None:
            return int(raw)
    from app.services.sim_backend.wasm_push import lvar_cache_get

    for age in (0.8, 999.0):
        raw = lvar_cache_get(key, max_age=age)
        if raw is not None:
            return int(raw)
    return _ped_atc_track.get(short, 0)


def note_ped_atc_push(short: str, value: float) -> None:
    """Vom WASM-Push — lokalen +2-Zähler synchron halten."""
    _ped_atc_track[short] = int(value)


def execute_calc(code: str, *, settle_s: float = TCAS_MF_SETTLE_S) -> bool:
    svc = WasmInterfaceService.instance()
    if not code or not svc.is_connected:
        return False
    try:
        from app.services.fenix_mf_write import fenix_mf_calc

        if fenix_mf_calc(code.strip(), settle_s=settle_s):
            return True
    except Exception:
        pass
    return svc.send_mf_command(
        f"MF.SimVars.Set.1 {code.strip()}",
        settle_s=settle_s,
        lane="rmp",
    )


def pump_fenix_settle(*, rounds: int = 2, settle_s: float = 0.02) -> None:
    svc = WasmInterfaceService.instance()
    run_pump = getattr(svc, "run_pump", None)
    for _ in range(rounds):
        if svc.is_connected and run_pump is not None:
            run_pump(settle_s=settle_s)
        elif settle_s > 0:
            time.sleep(settle_s)


def set_lvar(name: str, value: float) -> bool:
    key = name if name.startswith("L:") else f"L:{name}"
    if _write_lvar_direct(key, value):
        short = key[2:]
        if short.startswith("S_PED_ATC"):
            _ped_atc_track[short] = int(value)
        return True
    svc = WasmInterfaceService.instance()
    if not svc.is_connected:
        return False
    from app.services.mf_lanes import infer_mf_lane

    ok = svc.set_lvar(key, value, lane=infer_mf_lane(key))
    if ok:
        short = key[2:]
        if short.startswith("S_PED_ATC"):
            _ped_atc_track[short] = int(value)
    return ok


def _press_release_lvar(key: str, *, release: float = 0.0) -> bool:
    """Fenix-Taste: sauberes Low → Press 1 (lange halten) → Release 0.

    Fenix pollt die LVar nur mit seiner Frame-Rate. Eine zu kurze 1-Flanke wird
    verpasst -> einzelne Ziffern gehen verloren. Darum die gedrückte Phase
    ~150 ms halten, damit mehrere Fenix-Frames die steigende Flanke sicher
    erfassen.
    """
    # Sicheres Low, damit eine echte steigende Flanke entsteht.
    set_lvar(key, 0.0)
    pump_fenix_settle(rounds=1, settle_s=0.03)
    if not set_lvar(key, 1.0):
        return False
    pump_fenix_settle(rounds=3, settle_s=0.05)
    ok = set_lvar(key, release)
    pump_fenix_settle(rounds=2, settle_s=0.04)
    return ok


def _pulse_plus2(key: str, short: str, *, lvar_client: TcasLvarClient | None = None) -> bool:
    """FSUIPC FNX320_TRANSPONDER_KEY — lokaler Zähler +2 (WASM-Calc kann L: nicht lesen)."""
    base = _read_ped_atc(short, lvar_client)
    new_val = base + 2
    _ped_atc_track[short] = new_val
    if not _write_lvar_direct(key, float(new_val)):
        return False
    pump_fenix_settle(rounds=2, settle_s=0.03)
    return True


def fenix_transponder_key(
    name: str,
    *,
    lvar_client: TcasLvarClient | None = None,
) -> bool:
    """Fenix ATC-Taste — momentaner Press/Release-Impuls (0→1→0, primär).

    Über das MobiFlight-WASM-Modul reagiert Fenix auf die steigende Flanke der
    S_PED_ATC_X-LVar (1 = gedrückt, 0 = los). Der +2-Zähler ist eine reine
    FSUIPC-Konvention (FNX320_TRANSPONDER_KEY) und tut beim direkten LVar-Write
    nichts — deshalb kam die Eingabe nicht im Fenix-Cockpit an. +2 bleibt nur
    als Fallback.
    """
    key = name if name.startswith("L:") else f"L:{name}"
    short = key[2:]
    if _press_release_lvar(key, release=0.0):
        return True
    return _pulse_plus2(key, short, lvar_client=lvar_client)


def fenix_transponder_clr(*, lvar_client: TcasLvarClient | None = None) -> bool:
    return fenix_transponder_key("L:S_PED_ATC_CLR", lvar_client=lvar_client)


def fenix_transponder_press_release(
    name: str,
    *,
    release: float = 0.0,
) -> bool:
    key = name if name.startswith("L:") else f"L:{name}"
    return _press_release_lvar(key, release=release)


def send_hevent(name: str) -> bool:
    svc = _service()
    if svc is None:
        return False
    return svc.send_hevent(name)


def _service() -> WasmInterfaceService | None:
    svc = WasmInterfaceService.instance()
    if not svc.is_connected:
        return None
    return svc


def pulse_lvar(name: str, *, gap_s: float = TCAS_PULSE_GAP_S, settle_s: float = TCAS_MF_SETTLE_S) -> bool:
    del gap_s, settle_s
    return fenix_transponder_key(name)


def pulse_lvar_press_only(name: str) -> bool:
    return fenix_transponder_key(name)
