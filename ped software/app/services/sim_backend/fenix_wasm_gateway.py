"""Schreibzugriff auf fenix-panel-bridge WASM via TCP Bridge-Host (Port 28765)."""

from __future__ import annotations

import logging
import threading

_log = logging.getLogger(__name__)

_client = None
_lock = threading.Lock()
_last_wasm_live = False
_last_check = 0.0


def _client():
    global _client
    if _client is None:
        from app.services.sim_backend.wasm_client import WasmBridgeClient

        _client = WasmBridgeClient(timeout=1.5)
    return _client


def fenix_wasm_live(*, force: bool = False) -> bool:
    """True wenn Bridge-Host erreichbar und fenix-panel-bridge WASM antwortet."""
    import time

    global _last_wasm_live, _last_check
    now = time.monotonic()
    if not force and now - _last_check < 2.0:
        return _last_wasm_live

    with _lock:
        _last_check = now
        client = _client()
        try:
            if not client.is_connected:
                client.connect()
            _last_wasm_live = client.wasm_ping()
        except Exception as exc:
            _log.debug("fenix_wasm_gateway: wasm_ping fehlgeschlagen (%s)", exc)
            _last_wasm_live = False
            try:
                client.disconnect()
            except Exception:
                pass
        return _last_wasm_live


def send_hevent(name: str) -> bool:
    key = name[2:] if name.startswith("H:") else name
    with _lock:
        if not fenix_wasm_live(force=True):
            return False
        try:
            return _client().send_hevent(key)
        except Exception as exc:
            _log.debug("fenix_wasm_gateway: send_hevent %s (%s)", key, exc)
            return False


def set_lvar(name: str, value: float) -> bool:
    key = name if name.startswith("L:") else f"L:{name}"
    with _lock:
        if not fenix_wasm_live(force=True):
            return False
        try:
            return _client().set_lvar(key, value)
        except Exception as exc:
            _log.debug("fenix_wasm_gateway: set_lvar %s (%s)", key, exc)
            return False


def send_calc_code(code: str) -> bool:
    stripped = (code or "").strip()
    if not stripped:
        return False
    with _lock:
        if not fenix_wasm_live(force=True):
            return False
        try:
            client = _client()
            send = getattr(client, "send_calc_code", None)
            if send is not None:
                return bool(send(stripped))
            response = client.request({"op": "send_calc", "code": stripped}, timeout=2.0)
            return bool(response.get("ok"))
        except Exception as exc:
            _log.debug("fenix_wasm_gateway: calc (%s)", exc)
            return False
