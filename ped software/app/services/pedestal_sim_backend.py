"""Gemeinsame SimConnect-Session für RMP + TCAS (MSFS2024: eine Session pro Prozess)."""

from __future__ import annotations

import threading

from app.services.settings_manager import SettingsManager
from app.services.sim_backend.factory import create_rmp_sim_backend

_lock = threading.Lock()
_backend = None
_refcount = 0


def acquire_pedestal_sim_backend(settings: SettingsManager | None = None):
    global _backend, _refcount
    settings = settings or SettingsManager()
    with _lock:
        if _backend is not None:
            try:
                if _backend.ping():
                    _refcount += 1
                    return _backend
            except Exception:
                pass
            try:
                _backend.disconnect()
            except Exception:
                pass
            _backend = None
            _refcount = 0

        _backend = create_rmp_sim_backend(settings)
        _refcount = 1
        return _backend


def release_pedestal_sim_backend() -> None:
    global _backend, _refcount
    with _lock:
        if _refcount <= 0:
            return
        _refcount -= 1
        if _refcount > 0:
            return
        if _backend is not None:
            try:
                _backend.disconnect()
            except Exception:
                pass
        _backend = None
