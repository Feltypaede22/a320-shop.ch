"""Erstellt das Sim-Backend — eigener fenix-panel-bridge WASM, Fallback MobiFlight."""

from __future__ import annotations

import logging
import time

from app.services.settings_manager import SettingsManager
from app.services.sim_backend.wasm_backend import WasmSimBackend
from app.services.sim_backend.wasm_interface_backend import WasmInterfaceSimBackend
from app.services.wasm_interface_service import WasmInterfaceService

_log = logging.getLogger(__name__)


def _own_wasm_backend(settings: SettingsManager, *, quick: bool) -> WasmSimBackend:
    """Eigener Community-WASM: fenix-panel-bridge + Bridge-Host (TCP 28765)."""
    port = int(getattr(settings, "wasm_bridge_port", 28765) or 28765)
    auto = bool(getattr(settings, "wasm_auto_start_host", True))
    backend = WasmSimBackend(port=port, auto_start_host=auto)
    backend.connect(quick=quick)
    return backend


def _mobiflight_backend(*, wait_s: float = 8.0) -> WasmInterfaceSimBackend | None:
    service = WasmInterfaceService.instance()
    if not service.is_connected:
        try:
            service.start()
        except Exception:
            pass
    deadline = time.monotonic() + max(0.0, wait_s)
    while time.monotonic() < deadline:
        if service.is_connected:
            return WasmInterfaceSimBackend()
        time.sleep(0.12)
    if service.is_connected:
        return WasmInterfaceSimBackend()
    return None


def create_sim_backend(settings: SettingsManager | None = None):
    """Fenix → MSFS: eigener WASM kurz versuchen, sonst MobiFlight (stabil)."""
    settings = settings or SettingsManager()
    errors: list[str] = []

    # 1) Schneller Versuch eigener WASM (kein 12s-Block — sonst UI/Bridge-Crash)
    try:
        backend = _own_wasm_backend(settings, quick=True)
        _log.info(
            "Sim-Backend: fenix-panel-bridge WASM (%s).",
            getattr(backend, "lvar_route", "wasm"),
        )
        return backend
    except Exception as exc:
        errors.append(f"fenix-panel-bridge: {exc}")
        _log.warning("Eigener WASM nicht sofort bereit — Fallback MobiFlight: %s", exc)

    # 2) MobiFlight (wasm_interface) — zuverlässig wenn MSFS läuft
    try:
        push = _mobiflight_backend(wait_s=10.0)
        if push is not None:
            _log.info("Sim-Backend: wasm_interface.py (MobiFlight-WASM Fallback).")
            return push
        errors.append("MobiFlight/wasm_interface.py nicht verbunden")
    except Exception as exc:
        errors.append(f"MobiFlight: {exc}")

    # 3) Letzter Versuch eigener WASM mit längerer Wartezeit
    try:
        backend = _own_wasm_backend(settings, quick=False)
        _log.info("Sim-Backend: fenix-panel-bridge WASM (zweiter Versuch).")
        return backend
    except Exception as exc:
        errors.append(f"fenix-panel-bridge(retry): {exc}")

    raise ConnectionError(
        f"{' | '.join(errors)} — MSFS + Community\\fenix-panel-bridge prüfen."
    )


def create_rmp_sim_backend(settings: SettingsManager | None = None):
    return create_sim_backend(settings)
