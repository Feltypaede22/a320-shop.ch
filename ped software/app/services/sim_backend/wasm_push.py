"""WASM-Status + LVar-Push vom Bridge-Host (kein App-Polling)."""

from __future__ import annotations

import logging
import threading
import time
import queue
from collections.abc import Callable
from PySide6.QtCore import QObject, Signal, Qt, QTimer, Slot

class WasmPushSignals(QObject):
    wasm_live_changed = Signal(bool)
    lvar_pushed = Signal(str, float)

    def __init__(self):
        super().__init__()
        self.q = queue.Queue()
        self.live_q = queue.Queue()
        self.timer = QTimer(self)
        self.timer.setInterval(10)
        self.timer.timeout.connect(self.drain)

    @Slot()
    def start_timer(self):
        self.timer.start()

    def drain(self):
        try:
            for _ in range(200):
                key, val = self.q.get_nowait()
                self.lvar_pushed.emit(key, val)
        except queue.Empty:
            pass
            
        try:
            while True:
                live = self.live_q.get_nowait()
                self.wasm_live_changed.emit(live)
        except queue.Empty:
            pass

_signals = None
_lock = threading.Lock()
_wasm_live = False
_event = threading.Event()
_lvar_cache: dict[str, float] = {}
_lvar_cache_time: dict[str, float] = {}
_int_lt_diag_last: dict[str, int] = {}
_int_lt_diag_at: dict[str, float] = {}
_log = logging.getLogger(__name__)

def _init_signals():
    global _signals
    if _signals is None:
        _signals = WasmPushSignals()
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QTimer
        app = QApplication.instance()
        if app is not None:
            _signals.moveToThread(app.thread())
            QTimer.singleShot(0, _signals.start_timer)
        else:
            _signals.start_timer()

def wasm_live() -> bool:
    with _lock:
        return _wasm_live

def set_wasm_live(value: bool) -> None:
    global _wasm_live
    with _lock:
        prev = _wasm_live
        _wasm_live = bool(value)
        if _wasm_live:
            if _event is not None:
                _event.set()
        else:
            if _event is not None:
                _event.clear()
    if prev != _wasm_live:
        if _signals is not None:
            _signals.live_q.put(_wasm_live)

def add_listener(callback: Callable[[bool], None]) -> None:
    _init_signals()
    _signals.wasm_live_changed.connect(callback, Qt.ConnectionType.QueuedConnection)

def remove_listener(callback: Callable[[bool], None]) -> None:
    if _signals is None: return
    try:
        _signals.wasm_live_changed.disconnect(callback)
    except Exception:
        pass

def add_lvar_listener(callback: Callable[[str, float], None]) -> None:
    _init_signals()
    # DirectConnection: drain() läuft auf dem UI-Thread, Callbacks werden
    # direkt in drain() aufgerufen — kein Event-Queue-Overhead mehr.
    # (QueuedConnection erzeugte ~15.000 gequeuete Events/sec und blockierte den UI-Thread.)
    _signals.lvar_pushed.connect(callback, Qt.ConnectionType.DirectConnection)

def remove_lvar_listener(callback: Callable[[str, float], None]) -> None:
    if _signals is None: return
    try:
        _signals.lvar_pushed.disconnect(callback)
    except Exception:
        pass


def _cache_key(name: str) -> str:
    key = (name or "").strip()
    if not key:
        return key
    if key.startswith("(") or key.startswith("A:"):
        return key
    if key.startswith("L:"):
        return key
    return f"L:{key}"


def _lvar_key_base(name: str) -> str:
    """Einheitlicher LVar-Schlüssel: (L:FOO, Number) und L:FOO → L:FOO."""
    key = _cache_key(name)
    if key.startswith("(L:"):
        inner = key[3:]
        end = inner.find(",")
        if end == -1:
            end = inner.find(")")
        token = inner[:end].strip() if end != -1 else inner.strip()
        key = token if token.upper().startswith("L:") else f"L:{token}"
    comma = key.find(",")
    if comma != -1:
        key = key[:comma].strip()
    return key.upper()


def emit_lvar_push(name: str, value: float) -> None:
    key = _cache_key(name)
    if key.upper().startswith("L:") or key.startswith("(L:"):
        key = _lvar_key_base(key)
    with _lock:
        _lvar_cache[key] = float(value)
        _lvar_cache_time[key] = time.monotonic()
    # Diagnose: INT LT — nur bei Wertwechsel, max. 1x/s (sonst Console-Flood)
    try:
        from app.services.int_lt_mapping import (
            describe_mapping,
            is_int_lt_source,
            normalize_int_lt_value,
        )

        if is_int_lt_source(key):
            raw = float(value)
            mapped = normalize_int_lt_value(raw)
            now = time.monotonic()
            prev = _int_lt_diag_last.get(key)
            last_at = float(_int_lt_diag_at.get(key, 0.0) or 0.0)
            if prev != mapped and (now - last_at) >= 1.0:
                _int_lt_diag_last[key] = mapped
                _int_lt_diag_at[key] = now
                print(describe_mapping(key, raw, mapped), flush=True)
    except Exception:
        pass
    if _signals is not None:
        _signals.q.put((key, float(value)))


def lvar_cache_get(name: str, max_age: float = 0.05) -> float | None:
    key = _cache_key(name)
    base = _lvar_key_base(key) if key.upper().startswith("L:") or key.startswith("(L:") else key.upper()
    now = time.monotonic()

    with _lock:
        def _read(k: str) -> float | None:
            if k not in _lvar_cache:
                return None
            if max_age > 0 and now - _lvar_cache_time.get(k, 0.0) > max_age:
                return None
            return _lvar_cache[k]

        hit = _read(base)
        if hit is not None:
            return hit
        hit = _read(key)
        if hit is not None:
            return hit
        # Defensive snapshot: protects against edge cases where cache mutation
        # can happen during iteration via nested callbacks.
        for cached_key, value in list(_lvar_cache.items()):
            cached_base = (
                _lvar_key_base(cached_key)
                if cached_key.upper().startswith("L:") or cached_key.startswith("(L:")
                else cached_key.upper()
            )
            if cached_base != base and cached_key.upper() != key.upper():
                continue
            if max_age > 0 and now - _lvar_cache_time.get(cached_key, 0.0) > max_age:
                return None
            return value
    return None


def lvar_cache_snapshot(*, max_age: float = 0.0) -> dict[str, float]:
    now = time.monotonic()
    snapshot: dict[str, float] = {}
    with _lock:
        for key, value in _lvar_cache.items():
            if max_age > 0 and now - _lvar_cache_time.get(key, 0.0) > max_age:
                continue
            snapshot[key] = float(value)
    return snapshot


def handle_lvar_push_payload(payload: dict) -> None:
    for entry in payload.get("values", []):
        if not isinstance(entry, list) or len(entry) < 2:
            continue
        try:
            emit_lvar_push(str(entry[0]), float(entry[1]))
        except (TypeError, ValueError):
            continue


def wait_for_wasm(timeout: float = 30.0) -> bool:
    if wasm_live():
        return True
    return _event.wait(timeout=timeout) and wasm_live()


def reset() -> None:
    set_wasm_live(False)
    with _lock:
        _lvar_cache.clear()
        _lvar_cache_time.clear()
