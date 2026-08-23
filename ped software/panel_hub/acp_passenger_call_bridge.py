"""Crew-Ansagen Passagier-Ruf ↔ Panel-Hub ACP (PA bestätigen, Call-LED)."""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import QObject, QTimer

_log = logging.getLogger(__name__)

_PAX_CALL_LVAR = "L:CREW_ANSAGEN_PAX_CALL"
_PAX_ACK_LVAR = "L:CREW_ANSAGEN_PAX_CALL_ACK"
_PA_LVARS = frozenset(
    {
        "L:S_ASP_PA_SEND",
        "L:S_ASP2_PA_SEND",
    }
)


class AcpPassengerCallBridge(QObject):
    """PA auf CPT oder FO bestätigt aktiven Pax-Call; LED auf beiden ACPs."""

    def __init__(self, sidecar_host, *, parent=None) -> None:
        super().__init__(parent)
        self._host = sidecar_host
        self._listener = None
        self._pax_active = False
        self._pa_prev: dict[str, bool] = {}
        self._ack_clear_at = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        self._register_listener()
        self._timer.start()
        self._sync_call_leds()

    def stop(self) -> None:
        self._timer.stop()
        if self._listener is not None:
            try:
                from app.services.sim_backend.wasm_push import remove_lvar_listener

                remove_lvar_listener(self._listener)
            except Exception:
                pass
            self._listener = None
        self._set_call_leds(False)

    def on_pa_edge(self, module: str, pressed: bool) -> None:
        if not pressed:
            return
        if not self._pax_call_active():
            return
        self._ack_pax_call(module)

    def _register_listener(self) -> None:
        if self._listener is not None:
            return
        try:
            from app.services.sim_backend.wasm_push import add_lvar_listener

            def _on_lvar(name: str, value: float) -> None:
                key = (name or "").strip().upper()
                if not key.startswith("L:"):
                    key = f"L:{key.lstrip(':')}"
                if key == _PAX_CALL_LVAR:
                    active = float(value) > 0.5
                    if active != self._pax_active:
                        self._pax_active = active
                        self._sync_call_leds()
                    return
                if key in _PA_LVARS:
                    prev = self._pa_prev.get(key, False)
                    on = float(value) > 0.5
                    if on and not prev and self._pax_call_active():
                        mod = "ACP-FO" if "ASP2" in key else "ACP"
                        self._ack_pax_call(mod)
                    self._pa_prev[key] = on

            self._listener = _on_lvar
            add_lvar_listener(_on_lvar)
        except Exception as exc:
            _log.debug("Pax-Call listener: %s", exc)

    def _pax_call_active(self) -> bool:
        if self._pax_active:
            return True
        try:
            from app.services.sim_backend.wasm_push import lvar_cache_get

            raw = lvar_cache_get(_PAX_CALL_LVAR, max_age=2.0)
            return raw is not None and float(raw) > 0.5
        except Exception:
            return False

    def _tick(self) -> None:
        active = self._pax_call_active()
        if active != self._pax_active:
            self._pax_active = active
            self._sync_call_leds()
        now = time.monotonic()
        if self._ack_clear_at and now >= self._ack_clear_at:
            self._ack_clear_at = 0.0
            self._write_lvar(_PAX_ACK_LVAR, 0.0)

    def _sync_call_leds(self) -> None:
        self._set_call_leds(self._pax_active)

    def _set_call_leds(self, active: bool) -> None:
        for module in ("ACP", "ACP-FO"):
            sidecar = self._host._sidecars.get(module)
            if sidecar is None:
                continue
            try:
                sidecar.set_passenger_call_led(bool(active))
            except Exception:
                pass

    def _ack_pax_call(self, module: str) -> None:
        self._write_lvar(_PAX_ACK_LVAR, 1.0)
        self._write_lvar(_PAX_CALL_LVAR, 0.0)
        self._write_lvar("L:I_ASP_PA_SEND", 0.0)
        self._write_lvar("L:I_ASP2_PA_SEND", 0.0)
        self._ack_clear_at = time.monotonic() + 1.2
        self._pax_active = False
        self._set_call_leds(False)
        _log.info("Passagier-Ruf bestätigt via PA (%s)", module)

    def _write_lvar(self, name: str, value: float) -> None:
        key = name if name.startswith("L:") else f"L:{name}"
        try:
            from app.services.wasm_interface_service import WasmInterfaceService

            svc = WasmInterfaceService.instance()
            if svc.is_connected:
                svc.set_lvar(key, float(value), coalesce=False, lane="acp")
        except Exception as exc:
            _log.debug("Pax-Call LVar %s=%s: %s", key, value, exc)
