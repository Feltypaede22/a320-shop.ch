"""SimConnect-Backend mit mehrstufigem H:Event-Routing."""

from __future__ import annotations

import logging
import re
import threading

_log = logging.getLogger(__name__)

try:
    from SimConnect import SimConnect
except ImportError:
    SimConnect = None

from app.services.calc_code_client import CalcCodeClient
from app.services.hevent_client import HeventClient
from app.services.lvar_client import LvarClient
from app.services.mobiflight_hevent_client import FsuipcHeventClient, MobiflightCommandHeventClient
from app.services.simvar_client import SimVarClient
from app.services.wasm_hevent_client import WasmHeventClient


class SimConnectSimBackend:
    name = "simconnect"

    def __init__(self) -> None:
        self._io_lock = threading.RLock()
        self._simconnect = None
        self._lvars: LvarClient | None = None
        self._hevents: HeventClient | None = None
        self._fsuipc: FsuipcHeventClient | None = None
        self._mobiflight: MobiflightCommandHeventClient | None = None
        self._wasm_hevent: WasmHeventClient | None = None
        self._calc: CalcCodeClient | None = None
        self._simvars: SimVarClient | None = None
        self._hevent_mode = "keiner"

    @property
    def hevent_mode(self) -> str:
        return self._hevent_mode

    @property
    def wasm_lvars_ready(self) -> bool:
        return self._wasm_hevent is not None and self._wasm_hevent.is_ready

    @property
    def lvar_route(self) -> str:
        from app.services.wasm_interface_service import WasmInterfaceService

        if self._wasm_hevent is not None and self._wasm_hevent.is_ready:
            return self._hevent_mode
        if WasmInterfaceService.instance().is_connected:
            return "MobiFlight-WASM (direkt, kein Fenix-Output-Push)"
        if self._fsuipc is not None:
            return "FSUIPC7 CalcCode"
        if self._mobiflight is not None:
            return "MobiFlight.Command"
        if self._calc is not None and self._calc.is_available:
            return "SimConnect CalcCode (Fenix oft ohne Wirkung)"
        return "SimConnect LVar (Fallback)"

    def connect(self, *, quick: bool = False) -> None:
        from app.services.wasm_interface_service import WasmInterfaceService

        if WasmInterfaceService.instance().is_connected:
            raise RuntimeError(
                "MobiFlight-WASM Push aktiv — kein zweites SimConnect (MSFS2024)."
            )
        if SimConnect is None:
            raise ImportError("SimConnect-Paket fehlt. Installiere mit: pip install SimConnect")
        self._simconnect = SimConnect()
        self._lvars = LvarClient(self._simconnect)
        self._hevents = HeventClient(self._simconnect)
        self._simvars = SimVarClient(self._simconnect)
        self._calc = CalcCodeClient(self._simconnect)

        wasm = WasmHeventClient()
        if not quick and wasm.connect():
            self._wasm_hevent = wasm
            self._hevent_mode = wasm.mode_label
            _log.info("H:Events via %s", self._hevent_mode)
        else:
            if not quick:
                wasm.close()
            fsuipc = FsuipcHeventClient()
            if fsuipc.connect():
                self._fsuipc = fsuipc
                self._hevent_mode = "FSUIPC7 WASM (CalcCode)"
                _log.info("H:Events via FSUIPC7 CalcCode — fenix-panel-bridge nicht geladen")
            else:
                mf = MobiflightCommandHeventClient()
                if mf.connect():
                    self._mobiflight = mf
                    self._hevent_mode = "MobiFlight.Command"
                    _log.info("H:Events via MobiFlight.Command")
                elif self._calc.is_available:
                    self._hevent_mode = "SimConnect ExecuteCalculatorCode"
                    _log.info("H:Events via ExecuteCalculatorCode")
                else:
                    self._hevent_mode = "SimConnect TransmitClientEvent (Fallback)"
                    _log.info(
                        "H:Events Fallback — installiere fenix-panel-bridge WASM "
                        "oder starte FSUIPC7"
                    )

    def disconnect(self) -> None:
        if self._wasm_hevent is not None:
            self._wasm_hevent.close()
            self._wasm_hevent = None
        if self._fsuipc is not None:
            self._fsuipc.close()
            self._fsuipc = None
        if self._mobiflight is not None:
            self._mobiflight.close()
            self._mobiflight = None
        if self._simconnect is not None:
            try:
                self._simconnect.exit()
            except Exception:
                pass
        self._simconnect = None
        self._lvars = None
        self._hevents = None
        self._calc = None
        self._simvars = None
        self._hevent_mode = "keiner"

    def ping(self) -> bool:
        return self._simconnect is not None

    def get_lvar(self, name: str) -> float | None:
        with self._io_lock:
            if self._wasm_hevent is not None and self._wasm_hevent.is_ready:
                value = self._wasm_hevent.get_lvar(name)
                if value is not None:
                    return value
            if not self._lvars:
                return None
            return self._lvars.get(name)

    def get_lvar_fast(self, name: str, max_age: float = 0.04) -> float | None:
        with self._io_lock:
            if self._wasm_hevent is not None and self._wasm_hevent.is_ready:
                value = self._wasm_hevent.get_lvar_fast(name, max_age=max_age)
                if value is not None:
                    return value
            if not self._lvars:
                return None
            return self._lvars.get_fast(name, max_age=max_age)

    def set_lvar(self, name: str, value: float) -> bool:
        with self._io_lock:
            if self._wasm_hevent is not None and self._wasm_hevent.is_ready:
                if self._wasm_hevent.set_lvar(name, value):
                    return True
            if not self._lvars:
                return False
            return self._lvars.set(name, value)

    def batch_get_lvars(self, names: list[str]) -> dict[str, float | None]:
        with self._io_lock:
            if self._wasm_hevent is not None and self._wasm_hevent.is_ready:
                return self._wasm_hevent.batch_get_lvars(names)
            if not self._lvars:
                return {}
            return {name: self._lvars.get_fast(name, max_age=0.0) for name in names}

    def send_calc_code(self, code: str) -> bool:
        with self._io_lock:
            parsed = _parse_lvar_calc_code(code)
            if parsed is not None:
                lvar_name, lvar_value = parsed
                if self._wasm_hevent is not None and self._wasm_hevent.is_ready:
                    if self._wasm_hevent.set_lvar(lvar_name, lvar_value):
                        return True
                if self._fsuipc is not None and self._fsuipc.execute_calc(code):
                    return True
                if self._mobiflight is not None and self._mobiflight.execute_calc(code):
                    return True
                if self._lvars is not None and self._lvars.set(lvar_name, lvar_value):
                    return True
                if self._calc is not None and self._calc.is_available:
                    return bool(self._calc.execute(code))
                return False
            if self._fsuipc is not None and self._fsuipc.execute_calc(code):
                return True
            if self._mobiflight is not None and self._mobiflight.execute_calc(code):
                return True
            if self._calc is not None and self._calc.is_available:
                return bool(self._calc.execute(code))
            return False

    def send_lvar_calc_code(self, code: str) -> bool:
        """CalcCode mit direktem LVar-Set als Fallback (RMP ohne WASM)."""
        with self._io_lock:
            parsed = _parse_lvar_calc_code(code)
            if parsed is not None:
                lvar_name, lvar_value = parsed
                if self._wasm_hevent is not None and self._wasm_hevent.is_ready:
                    if self._wasm_hevent.set_lvar(lvar_name, lvar_value):
                        return True
                if self._fsuipc is not None and self._fsuipc.execute_calc(code):
                    return True
                if self._mobiflight is not None and self._mobiflight.execute_calc(code):
                    return True
                if self._lvars is not None and self._lvars.set(lvar_name, lvar_value):
                    return True
                if self._calc is not None and self._calc.is_available:
                    return bool(self._calc.execute(code))
                return False
            stripped = (code or "").strip()
            if "++" in stripped or "--" in stripped:
                target = _extract_lvar_calc_target(stripped)
                if target is None:
                    return False
                current = self.get_lvar(target)
                if current is None:
                    current = 0.0
                delta = 1.0 if "++" in stripped else -1.0
                return self.set_lvar(target, float(current) + delta)
            if self._fsuipc is not None and self._fsuipc.execute_calc(code):
                return True
            if self._mobiflight is not None and self._mobiflight.execute_calc(code):
                return True
            if self._calc is not None and self._calc.is_available:
                return bool(self._calc.execute(code))
            return False

    def send_hevent(self, name: str) -> bool:
        with self._io_lock:
            if self._wasm_hevent is not None and self._wasm_hevent.is_ready:
                if self._wasm_hevent.send_hevent(name):
                    return True

            if self._fsuipc is not None:
                if self._fsuipc.send_hevent(name):
                    return True

            if self._mobiflight is not None:
                if self._mobiflight.send_hevent(name):
                    return True

            if self._calc is not None and self._calc.is_available:
                if self._calc.send_hevent(name):
                    return True

            if self._hevents is not None:
                return self._hevents.send(name)
            return False

    def get_simvar(self, name: str, units: str = "Number", index: int = 0) -> float | None:
        with self._io_lock:
            if not self._simvars:
                return None
            if index:
                return self._simvars.get(f"{name}:{index}", units)
            return self._simvars.get(name, units)


_LVAR_CALC_RE = re.compile(
    r"^([\d.]+(?:e[+-]?\d+)?)\s*\(>L:([^)]+)\)\s*$",
    re.IGNORECASE,
)


def _parse_lvar_calc_code(code: str) -> tuple[str, float] | None:
    match = _LVAR_CALC_RE.match((code or "").strip())
    if not match:
        return None
    try:
        value = float(match.group(1))
    except ValueError:
        return None
    return f"L:{match.group(2).strip()}", value


def _extract_lvar_calc_target(code: str) -> str | None:
    match = re.search(r"\(>L:([^)]+)\)", code, re.IGNORECASE)
    if not match:
        return None
    return f"L:{match.group(1).strip()}"
