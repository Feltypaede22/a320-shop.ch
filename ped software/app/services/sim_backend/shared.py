"""Gemeinsame MSFS-Verbindung — verhindert parallele SimConnect/WASM-Sessions."""

from __future__ import annotations

import threading

from app.services.settings_manager import SettingsManager
from app.services.sim_backend.factory import create_sim_backend


class _SharedSimBackend:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._backend = None
        self._refcount = 0
        self._settings: SettingsManager | None = None

    def acquire(self, settings: SettingsManager | None = None) -> object:
        settings = settings or SettingsManager()
        with self._lock:
            if self._backend is not None:
                self._refcount += 1
                return self._backend

            self._settings = settings
            self._backend = create_sim_backend(settings)
            self._refcount = 1
            return self._backend

    def release(self) -> None:
        with self._lock:
            if self._refcount <= 0:
                return
            self._refcount -= 1
            if self._refcount > 0:
                return
            if self._backend is not None:
                try:
                    self._backend.disconnect()
                except Exception:
                    pass
            self._backend = None


_SHARED = _SharedSimBackend()


def acquire_shared_sim_backend(settings: SettingsManager | None = None):
    return _SHARED.acquire(settings)


def try_acquire_shared_sim_backend(settings: SettingsManager | None = None):
    """Verbindet mit MSFS wenn möglich — sonst None (kein Absturz)."""
    try:
        return acquire_shared_sim_backend(settings)
    except Exception:
        return None


def peek_shared_sim_backend():
    """Liefert die bestehende MSFS-Session ohne Refcount zu erhöhen."""
    with _SHARED._lock:
        backend = _SHARED._backend
        if backend is None:
            return None
        try:
            if backend.ping():
                return backend
        except Exception:
            pass
    return None


def shared_sim_backend_holders() -> int:
    with _SHARED._lock:
        return _SHARED._refcount


def release_shared_sim_backend() -> None:
    _SHARED.release()


def reset_shared_sim_backend() -> None:
    """Trennt die gecachte MSFS-Verbindung (z. B. nach Backend-Wechsel)."""
    with _SHARED._lock:
        if _SHARED._backend is not None:
            try:
                _SHARED._backend.disconnect()
            except Exception:
                pass
        _SHARED._backend = None
        _SHARED._refcount = 0


def try_upgrade_shared_backend_to_wasm(settings: SettingsManager | None = None) -> object | None:
    """Bevorzugt eigenen fenix-panel-bridge WASM; sonst belässt bestehenden Backend."""
    settings = settings or SettingsManager()
    with _SHARED._lock:
        current = _SHARED._backend
        if current is not None:
            name = getattr(current, "name", "")
            ready = bool(getattr(current, "wasm_lvars_ready", False))
            if name == "wasm" and ready:
                return current
            if name == "mobiflight_push" and ready:
                # Versuch Upgrade auf eigenen WASM
                pass
            elif ready:
                return current

    try:
        from app.services.sim_backend.wasm_backend import WasmSimBackend

        port = int(getattr(settings, "wasm_bridge_port", 28765) or 28765)
        auto = bool(getattr(settings, "wasm_auto_start_host", True))
        backend = WasmSimBackend(port=port, auto_start_host=auto)
        backend.connect(quick=True)
        with _SHARED._lock:
            if _SHARED._backend is not None:
                try:
                    _SHARED._backend.disconnect()
                except Exception:
                    pass
            _SHARED._backend = backend
            _SHARED._refcount = max(_SHARED._refcount, 1)
        return backend
    except Exception:
        with _SHARED._lock:
            return _SHARED._backend
