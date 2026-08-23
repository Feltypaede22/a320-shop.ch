"""Sim-Backend ausschließlich über wasm_interface.py (MobiFlight-WASM)."""

from __future__ import annotations

import logging

from app.services.sim_backend.simconnect_backend import _parse_lvar_calc_code
from app.services.sim_backend.wasm_push import lvar_cache_get

_log = logging.getLogger(__name__)


class WasmInterfaceSimBackend:
    """Nutzt WasmInterfaceService / wasm_interface.py — kein FSUIPC, kein fenix-panel-bridge."""

    name = "mobiflight_push"
    lvar_route = "wasm_interface.py (MobiFlight-WASM)"

    def connect(self, *, quick: bool = False) -> None:
        if not self.ping():
            raise ConnectionError(
                "wasm_interface.py noch nicht verbunden — MSFS starten und "
                "mobiflight-event-module im Community-Ordner prüfen."
            )

    def disconnect(self) -> None:
        # Gemeinsame Verbindung — WasmInterfaceService bleibt aktiv.
        pass

    @property
    def wasm_lvars_ready(self) -> bool:
        return self.ping()

    def ping(self) -> bool:
        from app.services.wasm_interface_service import WasmInterfaceService

        return WasmInterfaceService.instance().is_connected

    def subscribe_lvars(self, names: list[str], *, live_names: set[str] | None = None) -> bool:
        from app.services.wasm_interface_service import WasmInterfaceService

        return WasmInterfaceService.instance().subscribe_lvars(
            names,
            live_names=live_names,
        )

    def get_lvar(self, name: str) -> float | None:
        return self.get_lvar_fast(name, max_age=0.0)

    def get_lvar_fast(self, name: str, max_age: float = 0.04) -> float | None:
        cache_age = 5.0 if max_age <= 0.0 else max(max_age, 0.5)
        value = lvar_cache_get(name, max_age=cache_age)
        if value is not None:
            return value
        return lvar_cache_get(name, max_age=0.0)

    def set_lvar(self, name: str, value: float) -> bool:
        from app.services.fenix_mf_write import fenix_mf_set_lvar

        return fenix_mf_set_lvar(name, value, settle_s=0.0)

    def batch_get_lvars(self, names: list[str]) -> dict[str, float | None]:
        return {name: self.get_lvar_fast(name, max_age=0.0) for name in names}

    def send_calc_code(self, code: str) -> bool:
        return self.send_lvar_calc_code(code)

    def send_lvar_calc_code(self, code: str) -> bool:
        from app.services.fenix_mf_write import fenix_mf_calc

        stripped = (code or "").strip()
        if not stripped:
            return False
        if fenix_mf_calc(stripped, settle_s=0.0):
            return True
        parsed = _parse_lvar_calc_code(stripped)
        if parsed is not None:
            lvar_name, lvar_value = parsed
            if self.set_lvar(lvar_name, lvar_value):
                return True
        return False

    def send_hevent(self, name: str) -> bool:
        from app.services.fenix_mf_write import fenix_mf_calc
        from app.services.wasm_interface_service import WasmInterfaceService

        iface = WasmInterfaceService.instance()
        if iface.is_connected and iface.send_hevent(name):
            return True
        event = name[2:] if name.startswith("H:") else name
        return fenix_mf_calc(f"(>H:{event})", settle_s=0.0)

    def get_simvar(self, name: str, units: str = "Number", index: int = 0) -> float | None:
        for key in (
            f"(A:{name}, {units})",
            f"(A:{name}, {units.upper()})",
            f"(A:{name}, {units.title()})",
        ):
            value = lvar_cache_get(key, max_age=999.0)
            if value is not None:
                return float(value)
        return None
