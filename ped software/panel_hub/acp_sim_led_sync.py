"""Sim → ACP Sidecar: Annunciator-LEDs + Backlight (Bridge überspringt ACP-COM)."""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import QObject, QTimer

_log = logging.getLogger(__name__)

_ANN_LT_TEST_LVAR = "L:S_OH_INT_LT_ANN_LT"
_ANNU_BL_FLOOR = 100
_ANNU_LIT_PWM = 255

# SR-Bit → Fenix I_* LVar (acp.json / acp_fo.json ShiftRegister Outputs)
_ACP1_ANNU: tuple[tuple[int, str], ...] = (
    (7, "L:I_ASP_PA_SEND"),
    (8, "L:I_ASP_VHF_1_SEND"),
    (9, "L:I_ASP_VHF_2_SEND"),
    (10, "L:I_ASP_VHF_3_SEND"),
    (11, "L:I_ASP_HF_1_SEND"),
    (12, "L:I_ASP_HF_2_SEND"),
    (13, "L:I_ASP_INT_SEND"),
    (14, "L:I_ASP_CAB_SEND"),
    (15, "L:I_ASP_VOICE"),
)
_ACP2_ANNU: tuple[tuple[int, str], ...] = (
    (7, "L:I_ASP2_PA_SEND"),
    (8, "L:I_ASP2_VHF_1_SEND"),
    (9, "L:I_ASP2_VHF_2_SEND"),
    (10, "L:I_ASP2_VHF_3_SEND"),
    (11, "L:I_ASP2_HF_1_SEND"),
    (12, "L:I_ASP2_HF_2_SEND"),
    (13, "L:I_ASP2_INT_SEND"),
    (14, "L:I_ASP2_CAB_SEND"),
    (15, "L:I_ASP2_VOICE"),
)
# GSX/Hotkeys setzen oft S_* statt I_* — beide für Annunciatoren auswerten.
_ACP1_S_ANNU: tuple[tuple[int, str], ...] = tuple(
    (bit, name.replace("L:I_", "L:S_", 1)) for bit, name in _ACP1_ANNU
)
_ACP2_S_ANNU: tuple[tuple[int, str], ...] = tuple(
    (bit, name.replace("L:I_", "L:S_", 1)) for bit, name in _ACP2_ANNU
)
_LVAR_TO_MODULE: dict[str, str] = {}
for _bit, _name in _ACP1_ANNU + _ACP1_S_ANNU:
    _LVAR_TO_MODULE[_name.upper()] = "ACP"
for _bit, _name in _ACP2_ANNU + _ACP2_S_ANNU:
    _LVAR_TO_MODULE[_name.upper()] = "ACP-FO"
_SUBSCRIBE_LVARS: tuple[str, ...] = tuple(
    dict.fromkeys(
        ["L:A_PED_LIGHTING_PEDESTAL", _ANN_LT_TEST_LVAR]
        + [name for _, name in _ACP1_ANNU]
        + [name for _, name in _ACP2_ANNU]
        + [name for _, name in _ACP1_S_ANNU]
        + [name for _, name in _ACP2_S_ANNU]
    )
)
_MODULE_ANNU = {
    "ACP": _ACP1_ANNU,
    "ACP-FO": _ACP2_ANNU,
}
_MODULE_S_ANNU = {
    "ACP": _ACP1_S_ANNU,
    "ACP-FO": _ACP2_S_ANNU,
}
_ALL_ANNU_BITS = sum(1 << bit for bit in range(7, 16))


def _asp_lit(raw: float | None) -> bool:
    if raw is None:
        return False
    try:
        return float(raw) > 0.01
    except (TypeError, ValueError):
        return False


def _normalize_lvar(name: str) -> str:
    key = (name or "").strip().upper()
    if not key.startswith("L:"):
        key = f"L:{key.lstrip(':')}"
    return key


class AcpSimLedSync(QObject):
    """Sim-I_ASP* / S_ASP* / ANN-LT-Test → Sidecar LED1/LED2/BL/AN."""

    def __init__(self, sidecar_host, *, parent=None) -> None:
        super().__init__(parent)
        self._host = sidecar_host
        self._subscribed = False
        self._listener = None
        self._lit_cache: dict[str, bool] = {}
        self._ped_pct = 0.0
        self._ann_lt_test = False
        self._last_push_at = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        self._ensure_subscribe()
        self._register_listener()
        self._timer.start()
        self._push_all(force=True)

    def stop(self) -> None:
        self._timer.stop()
        if self._listener is not None:
            try:
                from app.services.sim_backend.wasm_push import remove_lvar_listener

                remove_lvar_listener(self._listener)
            except Exception:
                pass
            self._listener = None

    def _register_listener(self) -> None:
        if self._listener is not None:
            return
        try:
            from app.services.sim_backend.wasm_push import add_lvar_listener

            def _on_lvar(name: str, value: float) -> None:
                self._on_sim_lvar(name, value)

            self._listener = _on_lvar
            add_lvar_listener(_on_lvar)
        except Exception as exc:
            _log.debug("ACP Sim-LED listener: %s", exc)

    def _ensure_subscribe(self) -> None:
        if self._subscribed:
            return
        try:
            from app.services.wasm_interface_service import WasmInterfaceService

            iface = WasmInterfaceService.instance()
            if iface.is_connected:
                if iface.subscribe_lvars(
                    list(_SUBSCRIBE_LVARS),
                    live_names={n for n in _SUBSCRIBE_LVARS},
                ):
                    self._subscribed = True
                    return
        except Exception as exc:
            _log.debug("ACP Sim-LED subscribe: %s", exc)

    def _on_sim_lvar(self, name: str, value: float) -> None:
        key = _normalize_lvar(name)
        if key == _ANN_LT_TEST_LVAR.upper():
            lit = _asp_lit(value)
            if self._ann_lt_test != lit:
                self._ann_lt_test = lit
                self._push_all(force=True)
            return
        if key == "L:A_PED_LIGHTING_PEDESTAL":
            prev = float(self._ped_pct or 0.0)
            try:
                ped_f = float(value)
                self._ped_pct = ped_f * 100.0 if ped_f <= 1.5 else ped_f
                self._ped_pct = max(0.0, min(100.0, self._ped_pct))
            except (TypeError, ValueError):
                self._ped_pct = 0.0
            if abs(self._ped_pct - prev) >= 4.0:
                bl, _an = self._bl_an()
                msg = f"[ACP-BL] INT LT PED={self._ped_pct:.0f}% → BL={bl}"
                try:
                    log_fn = getattr(self._host, "_log", None)
                    if callable(log_fn):
                        log_fn(msg, "ok")
                    else:
                        _log.info("%s", msg)
                except Exception:
                    _log.info("%s", msg)
            self._push_all()
            return
        module = _LVAR_TO_MODULE.get(key)
        if not module:
            return
        lit = _asp_lit(value)
        if self._lit_cache.get(key) == lit:
            return
        self._lit_cache[key] = lit
        self._push_module(module)
        sidecar = self._host._sidecars.get(module)
        if sidecar is not None and lit:
            try:
                bit_map = _MODULE_ANNU.get(module, ())
                s_map = _MODULE_S_ANNU.get(module, ())
                s_by_bit = {b: n for b, n in s_map}
                for bit, i_lvar in bit_map:
                    i_key = _normalize_lvar(i_lvar)
                    if i_key == key:
                        with sidecar._lock:
                            sidecar._tx_annu_latch_mask &= ~(1 << int(bit))
                        break
                    s_lvar = s_by_bit.get(bit, "")
                    if s_lvar and _normalize_lvar(s_lvar) == key:
                        i_lit = self._lit_cache.get(i_key)
                        if i_lit is True:
                            with sidecar._lock:
                                sidecar._tx_annu_latch_mask &= ~(1 << int(bit))
                        break
            except Exception:
                pass

    def _tick(self) -> None:
        if not self._subscribed:
            self._ensure_subscribe()
        if not self._ann_lt_test:
            try:
                from app.services.sim_backend.wasm_push import lvar_cache_get

                raw = lvar_cache_get(_ANN_LT_TEST_LVAR, max_age=2.0)
                if raw is not None:
                    lit = _asp_lit(raw)
                    if lit != self._ann_lt_test:
                        self._ann_lt_test = lit
            except ImportError:
                pass
        self._push_all()

    def _bl_an(self) -> tuple[int, int]:
        ped_pct = self._ped_pct
        if ped_pct <= 0.0:
            try:
                from app.services.sim_backend.wasm_push import lvar_cache_get

                ped_raw = lvar_cache_get("L:A_PED_LIGHTING_PEDESTAL", max_age=3.0)
                if ped_raw is not None:
                    ped_f = float(ped_raw)
                    ped_pct = ped_f * 100.0 if ped_f <= 1.5 else ped_f
                    ped_pct = max(0.0, min(100.0, ped_pct))
                    self._ped_pct = ped_pct
            except ImportError:
                pass
        # Panel-Label-BL folgt INT LT PED (nicht starr auf Floor 100 kleben).
        if ped_pct <= 2.0:
            bl = 0
        else:
            bl = max(40, min(255, int(round(ped_pct * 2.55))))
        return bl, 50

    def _bit_lit(
        self,
        bit: int,
        i_lvar: str,
        s_lvar: str,
        *,
        lvar_cache_get,
    ) -> bool:
        del bit
        for lvar in (i_lvar, s_lvar):
            key = _normalize_lvar(lvar)
            cached = self._lit_cache.get(key)
            if cached is True:
                return True
            if lvar_cache_get is not None:
                raw = lvar_cache_get(lvar, max_age=5.0)
                if raw is not None:
                    lit = _asp_lit(raw)
                    self._lit_cache[key] = lit
                    if lit:
                        return True
        return False

    def _mask_for_module(self, module: str) -> int:
        if self._ann_lt_test:
            return _ALL_ANNU_BITS
        i_map = _MODULE_ANNU.get(module, ())
        s_map = _MODULE_S_ANNU.get(module, ())
        s_by_bit = {bit: name for bit, name in s_map}
        mask = 0
        try:
            from app.services.sim_backend.wasm_push import lvar_cache_get
        except ImportError:
            lvar_cache_get = None  # type: ignore[assignment]
        for bit, i_lvar in i_map:
            s_lvar = s_by_bit.get(bit, i_lvar.replace("L:I_", "L:S_", 1))
            if self._bit_lit(bit, i_lvar, s_lvar, lvar_cache_get=lvar_cache_get):
                mask |= 1 << bit
        return mask

    def _push_module(self, module: str) -> None:
        sidecar = self._host._sidecars.get(module)
        if sidecar is None:
            return
        thread = getattr(sidecar, "_thread", None)
        alive = thread is not None and thread.is_alive()
        if not getattr(sidecar, "is_active", False) and not alive:
            return
        mask = self._mask_for_module(module)
        latch_active = False
        try:
            with sidecar._lock:
                latch_mask = int(getattr(sidecar, "_tx_annu_latch_mask", 0) or 0)
                latch_until = float(getattr(sidecar, "_tx_annu_latch_until", 0.0) or 0.0)
            if latch_mask and time.monotonic() < latch_until:
                latch_active = True
                mask |= latch_mask & 0xFF80
        except Exception:
            pass
        bl, an_idle = self._bl_an()
        if mask or self._ann_lt_test or latch_active:
            an = _ANNU_LIT_PWM
            bl = max(bl, _ANNU_BL_FLOOR)
        else:
            an = an_idle
        try:
            if self._ann_lt_test:
                sidecar.set_forced_annu_mask(_ALL_ANNU_BITS, hold_sec=0.35)
            sidecar.update_sim_leds(mask, bl, an)
        except Exception as exc:
            _log.debug("ACP Sim-LED %s: %s", module, exc)

    def _push_all(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_push_at < 0.35:
            return
        self._last_push_at = now
        if force:
            self._lit_cache.clear()
        for module in ("ACP", "ACP-FO"):
            self._push_module(module)
