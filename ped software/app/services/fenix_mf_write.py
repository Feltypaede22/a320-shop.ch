"""Fenix LVar-Writes über PanelHubRmp.Command.

Absolut-Sets (Potis) → coalesce set_lvar (kein Command-Spam).
RPN/++/-- (Tasten) → MF.SimVars.Set.1 als priorisierte __CMD__.
"""

from __future__ import annotations

import logging

_log = logging.getLogger(__name__)


def fenix_mf_set_lvar(
    name: str,
    value: float,
    *,
    settle_s: float = 0.02,
    coalesce: bool = True,
) -> bool:  # noqa: D401 — coalesce API für ACP-Volumes
    """Absolutwert — coalesce, damit Potis den Command-Buffer nicht fluten."""
    key = str(name or "").strip()
    if not key:
        return False
    if not key.startswith("L:"):
        key = f"L:{key}"
    from app.services.mf_lanes import FORCE_WRITE_LANE, infer_mf_lane
    from app.services.wasm_interface_service import WasmInterfaceService

    svc = WasmInterfaceService.instance()
    if not svc.is_connected:
        try:
            svc.start()
        except Exception:
            pass
    if not svc.is_connected:
        return False

    lane = infer_mf_lane(key) or FORCE_WRITE_LANE
    try:
        ok = bool(
            svc.set_lvar(key, float(value), coalesce=coalesce, lane=lane)
        )
    except TypeError:
        try:
            ok = bool(svc.set_lvar(key, float(value), coalesce=coalesce))
        except Exception:
            ok = False
    except Exception as exc:
        _log.debug("fenix_mf_set_lvar %s: %s", key, exc)
        ok = False
    if not ok:
        # Fallback: ein einzelner Calc-Command
        level = float(value)
        literal = str(int(level)) if level.is_integer() else format(level, ".6g")
        return fenix_mf_calc(f"{literal} (>{key})", settle_s=settle_s)
    if not coalesce and settle_s > 0:
        try:
            client = getattr(svc, "_client", None)
            if client is not None and hasattr(client, "flush_write"):
                client.flush_write(lane=lane)
        except Exception:
            pass
        import time

        time.sleep(min(0.05, float(settle_s)))
    return True


def fenix_mf_calc(calc: str, *, settle_s: float = 0.02) -> bool:
    """RPN/Calc (++, Tasten) — priorisierte __CMD__ auf PanelHubRmp."""
    stripped = (calc or "").strip()
    if not stripped:
        return False
    from app.services.mf_lanes import FORCE_WRITE_LANE, infer_mf_lane
    from app.services.wasm_interface_service import WasmInterfaceService

    svc = WasmInterfaceService.instance()
    if not svc.is_connected:
        try:
            svc.start()
        except Exception:
            pass
    if not svc.is_connected:
        return False

    lane = infer_mf_lane(stripped) or FORCE_WRITE_LANE
    mf_cmds = (
        f"MF.SimVars.Set.1 {stripped}",
        f"MF.SimVars.Set.{stripped}",
    )
    for mf_cmd in mf_cmds:
        try:
            if svc.send_mf_command(mf_cmd, settle_s=settle_s, lane=lane):
                client = getattr(svc, "_client", None)
                if client is not None and hasattr(client, "flush_write"):
                    try:
                        client.flush_write(lane=lane)
                    except TypeError:
                        try:
                            client.flush_write()
                        except Exception:
                            pass
                return True
        except Exception as exc:
            _log.debug("fenix_mf_calc %s lane=%s: %s", mf_cmd, lane, exc)
    return False


def fenix_mf_pulse_high(name: str, *, settle_s: float = 0.08) -> bool:
    """0→1 Impuls, dann ++ — Fenix-Tasten brauchen oft die steigende Flanke."""
    key = str(name or "").strip()
    if not key:
        return False
    if not key.startswith("L:"):
        key = f"L:{key}"
    # ++ zuerst (Fenix ECAM/OH-Tasten)
    if fenix_mf_calc(f"({key}) ++ (>{key})", settle_s=settle_s):
        return True
    ok0 = fenix_mf_set_lvar(key, 0.0, settle_s=0.02, coalesce=False)
    ok1 = fenix_mf_set_lvar(key, 1.0, settle_s=settle_s, coalesce=False)
    return bool(ok0 and ok1)
