"""
Fire-and-Forget UDP-Dispatcher: A320-Status → Tür-Display.

Primaer fuer Home-Cockpit: Fenix DOME Kippschalter
  L:S_OH_INSP_DOME / L:S_OH_INT_LT_DOME  -> {"dome_lt": 0|1|2}

Fallback: Multi-Aircraft INT LT (Asobo / FBW / Fenix INT LT)

Default: 127.0.0.1:5005  (DOOR_DISPLAY_HOST / DOOR_DISPLAY_PORT)
"""

from __future__ import annotations

import json
import logging
import socket
import threading
from typing import Any, Optional

from PySide6.QtCore import QObject, QTimer

from app.services.int_lt_mapping import (
    INT_LT_SOURCES,
    describe_mapping,
    is_int_lt_source,
    normalize_int_lt_value,
    source_priority,
)

_log = logging.getLogger(__name__)

# Fenix Overhead DOME — NUR INT_LT_DOME (INSP_DOME spoilt mit stur 0)
DOME_LVARS: tuple[str, ...] = (
    "L:S_OH_INT_LT_DOME",
)

LVAR_BEACON = "L:S_OH_EXT_LT_BEACON"
LVAR_SEATBELTS = "L:S_OH_SIGNS_SEAT_BELTS"
# FBW Seatbelts / Beacon Fallbacks
LVAR_FBW_SEATBELTS = "L:A32NX_OVHD_SIGNS_SEATBELTS"
LVAR_FBW_BEACON = "L:A32NX_OVHD_EXT_LT_BEACON"

SIM_ENG1 = "GENERAL ENG COMBUSTION:1"
SIM_ENG2 = "GENERAL ENG COMBUSTION:2"
SIM_SEATBELTS = "CABIN SEATBELTS ALERT SWITCH"
SIM_BEACON = "LIGHT BEACON"

DEFAULT_DOOR_HOST = "127.0.0.1"
DEFAULT_DOOR_PORT = 5005


def _truthy(value: float | int | bool | None) -> bool:
    try:
        return float(value or 0) > 0.5
    except (TypeError, ValueError):
        return bool(value)


class DoorDisplayUdpDispatcher(QObject):
    """LVar/SimVar-Push → JSON-UDP an das Tür-Display."""

    def __init__(
        self,
        host: str = DEFAULT_DOOR_HOST,
        port: int = DEFAULT_DOOR_PORT,
        enabled: bool = True,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.host = (host or "").strip() or DEFAULT_DOOR_HOST
        self.port = int(port) if port else DEFAULT_DOOR_PORT
        self.enabled = bool(enabled)
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {
            "dome_lt": 0,
            "int_lt": 0,
            "lvar": DOME_LVARS[0],
            "value": 0,
            "beacon": False,
            "seatbelts": False,
            "engines": False,
            "status": "COLD_DARK",
            "reason": "DOME_OFF",
            "source": "",
        }
        self._last_sent: Optional[str] = None
        self._last_int_source = ""
        self._last_int_prio = -1
        self._last_dome_source = ""
        self._dome_by_source: dict[str, int] = {}
        self._dome_active = False  # True sobald ein DOME-LVar Werte liefert
        self._sock: Optional[socket.socket] = None
        self._started = False

        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(200)
        self._flush_timer.timeout.connect(self._flush_if_dirty)
        self._dirty = False

    def start(self) -> None:
        if self._started or not self.enabled:
            return
        self._started = True
        try:
            from app.services.sim_backend import wasm_push

            wasm_push.add_lvar_listener(self._on_lvar)
            wasm_push.add_listener(self._on_wasm_live)
        except Exception as exc:  # noqa: BLE001
            _log.warning("DoorDisplayUdp: wasm_push hook fehlgeschlagen: %s", exc)
            print(f"[UDP DISPATCH] wasm_push hook fehlgeschlagen: {exc}", flush=True)

        self._ensure_socket()
        self._flush_timer.start()
        self._subscribe_when_live()
        print(f"[UDP DISPATCH] gestartet -> {self.host}:{self.port}", flush=True)
        print("[UDP DISPATCH] Fenix DOME L-Vars (primaer fuer Home-Cockpit):", flush=True)
        for src in DOME_LVARS:
            print(f"  - {src}", flush=True)
        print(
            f"[UDP DISPATCH] INT LT Fallback ({len(INT_LT_SOURCES)} Quellen)",
            flush=True,
        )

    def stop(self) -> None:
        self._flush_timer.stop()
        if self._started:
            try:
                from app.services.sim_backend import wasm_push

                wasm_push.remove_lvar_listener(self._on_lvar)
                wasm_push.remove_listener(self._on_wasm_live)
            except Exception:  # noqa: BLE001
                pass
        self._started = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _on_wasm_live(self, live: bool) -> None:
        print(f"[UDP DISPATCH] WASM live={live}", flush=True)
        if live:
            self._subscribe_when_live()

    def _subscribe_when_live(self) -> None:
        try:
            from app.services.wasm_interface_service import WasmInterfaceService
            from app.services.sim_backend import wasm_push

            if not wasm_push.wasm_live():
                print("[UDP DISPATCH] subscribe wartet auf WASM live…", flush=True)
                return
            iface = WasmInterfaceService.instance()
            names = [
                *DOME_LVARS,
                *INT_LT_SOURCES,
                LVAR_BEACON,
                LVAR_SEATBELTS,
                LVAR_FBW_BEACON,
                LVAR_FBW_SEATBELTS,
                f"(A:{SIM_ENG1}, Bool)",
                f"(A:{SIM_ENG2}, Bool)",
                f"(A:{SIM_SEATBELTS}, Bool)",
                f"(A:{SIM_BEACON}, Bool)",
            ]
            ok = iface.subscribe_lvars(names, live_names=set(names))
            print(
                f"[UDP DISPATCH] subscribe_lvars ok={ok} count={len(names)}",
                flush=True,
            )
        except Exception as exc:  # noqa: BLE001
            _log.warning("DoorDisplayUdp subscribe: %s", exc)
            print(f"[UDP DISPATCH] subscribe Fehler: {exc}", flush=True)

    @staticmethod
    def _is_dome_source(name: str) -> bool:
        u = (name or "").upper().replace("L:", "")
        return (
            "INSP_DOME" in u
            or "INT_LT_DOME" in u
            or u.endswith("DOME_LIGHT")
            or u == "A324_DOME_LIGHT"
        )

    @staticmethod
    def _normalize_dome(raw: float) -> int:
        try:
            iv = int(round(float(raw)))
        except (TypeError, ValueError):
            return 0
        return max(0, min(2, iv))

    def _pick_dome(self) -> tuple[str, Optional[int]]:
        """Waehlt besten DOME-Wert. INT_LT_DOME gewinnt gegen stuck INSP=0."""
        # 1) Explizit INT_LT_DOME
        for key, val in self._dome_by_source.items():
            if "INT_LT_DOME" in key.upper():
                return key, val
        # 2) Irgendein DOME der nicht 0 ist
        for pref in DOME_LVARS:
            for key, val in self._dome_by_source.items():
                if pref.upper().replace("L:", "") in key.upper().replace("L:", ""):
                    if val != 0:
                        return key, val
        # 3) Erste bekannte Quelle
        for pref in DOME_LVARS:
            for key, val in self._dome_by_source.items():
                if pref.upper().replace("L:", "") in key.upper().replace("L:", ""):
                    return key, val
        if self._dome_by_source:
            key, val = next(iter(self._dome_by_source.items()))
            return key, val
        return "", None

    def _on_lvar(self, name: str, value: float) -> None:
        key = (name or "").upper()
        changed = False
        with self._lock:
            # --- Fenix DOME Kippschalter (Vorrang vor INT LT) ---
            # Prioritaet: INT_LT_DOME > INSP_DOME (INSP bleibt oft stur 0)
            if self._is_dome_source(name):
                raw = float(value)
                mapped = self._normalize_dome(raw)
                print(
                    f"[SIMVAR DETECTED] DOME {name} raw={raw} -> dome_lt={mapped}",
                    flush=True,
                )
                self._dome_active = True
                self._dome_by_source[name] = mapped
                best_name, best_val = self._pick_dome()
                if best_val is not None and (
                    best_val != self._state.get("dome_lt")
                    or best_name != self._last_dome_source
                ):
                    self._state["dome_lt"] = best_val
                    self._state["int_lt"] = best_val
                    self._state["value"] = best_val
                    self._state["lvar"] = best_name
                    self._state["source"] = best_name
                    self._last_dome_source = best_name
                    changed = True

            # --- INT LT nur wenn kein DOME-LVar aktiv ---
            elif is_int_lt_source(name) and not self._dome_active:
                raw = float(value)
                mapped = normalize_int_lt_value(raw)
                prio = source_priority(name)
                if prio >= self._last_int_prio and mapped != self._state["int_lt"]:
                    print(describe_mapping(name, raw, mapped), flush=True)
                    self._state["dome_lt"] = mapped
                    self._state["int_lt"] = mapped
                    self._state["value"] = mapped
                    self._state["lvar"] = name
                    self._state["source"] = name
                    self._last_int_source = name
                    self._last_int_prio = prio
                    changed = True
                elif prio > self._last_int_prio:
                    self._last_int_source = name
                    self._last_int_prio = prio
                    self._state["source"] = name

            if (
                "S_OH_EXT_LT_BEACON" in key
                or "OVHD_EXT_LT_BEACON" in key
                or key.endswith("BEACON")
                or "LIGHT BEACON" in key
            ) and "INT_LT" not in key:
                v = _truthy(value)
                if self._state["beacon"] != v:
                    self._state["beacon"] = v
                    changed = True
                    print(f"[SIMVAR DETECTED] Quelle: {name} | BEACON={v}", flush=True)

            if "SEAT_BELTS" in key or "SEATBELTS" in key:
                v = _truthy(value)
                if self._state["seatbelts"] != v:
                    self._state["seatbelts"] = v
                    changed = True
                    print(f"[SIMVAR DETECTED] Quelle: {name} | SEATBELTS={v}", flush=True)

            if "ENG COMBUSTION" in key:
                engines = _truthy(value) or self._state["engines"]
                try:
                    from app.services.sim_backend import wasm_push

                    e1 = wasm_push.lvar_cache_get(f"(A:{SIM_ENG1}, Bool)", max_age=2.0)
                    e2 = wasm_push.lvar_cache_get(f"(A:{SIM_ENG2}, Bool)", max_age=2.0)
                    if e1 is not None or e2 is not None:
                        engines = _truthy(e1) or _truthy(e2)
                except Exception:  # noqa: BLE001
                    pass
                if self._state["engines"] != engines:
                    self._state["engines"] = engines
                    changed = True

            if changed:
                self._state.update(self._derive_status(self._state))
                self._dirty = True

    @staticmethod
    def _derive_status(state: dict[str, Any]) -> dict[str, str]:
        if state.get("beacon") or state.get("engines"):
            return {"status": "DO_NOT_DISTURB", "reason": "ENGINES RUNNING"}
        if state.get("seatbelts"):
            return {"status": "DO_NOT_DISTURB", "reason": "SEATBELTS ON"}
        # DOME: 0=OFF Standby | 1=DIM Flight | 2=BRT Boarding
        dome = int(state.get("dome_lt", state.get("int_lt") or 0) or 0)
        if dome <= 0:
            return {"status": "DOME_OFF", "reason": "DOME_OFF"}
        if dome == 1:
            return {"status": "FLIGHT_IN_PROGRESS", "reason": "DOME_DIM"}
        return {"status": "BOARDING", "reason": "DOME_BRT"}

    def _flush_if_dirty(self) -> None:
        with self._lock:
            if not self._dirty:
                return
            payload = dict(self._state)
            self._dirty = False
        self._send_async(payload)

    def send_now(self, **overrides: Any) -> None:
        with self._lock:
            self._state.update(overrides)
            if "int_lt" in overrides:
                self._state["value"] = int(overrides["int_lt"])
            self._state.update(self._derive_status(self._state))
            payload = dict(self._state)
        self._send_async(payload)

    def _ensure_socket(self) -> None:
        if self._sock is not None:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        self._sock = sock

    def _send_async(self, payload: dict[str, Any]) -> None:
        if not self.enabled:
            return
        try:
            raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError):
            return
        text = raw.decode("utf-8")
        if text == self._last_sent:
            return
        self._last_sent = text
        print(
            f"[UDP DISPATCH] Sendet an {self.host}:{self.port} -> {payload}",
            flush=True,
        )
        threading.Thread(
            target=self._send_raw,
            args=(raw,),
            name="DoorDisplayUdpSend",
            daemon=True,
        ).start()

    def _send_raw(self, raw: bytes) -> None:
        try:
            self._ensure_socket()
            assert self._sock is not None
            self._sock.sendto(raw, (self.host, self.port))
        except (BlockingIOError, InterruptedError, OSError) as exc:
            _log.debug("DoorDisplayUdp send ignored: %s", exc)
            print(f"[UDP DISPATCH] send Fehler (ignoriert): {exc}", flush=True)
