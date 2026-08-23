"""Serial-Diagnose: HW ↔ Bridge — RX/TX/IDENT/WASM-Trace (optional)."""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass

from PySide6.QtCore import QObject, QCoreApplication, QThread, QTimer, Signal


@dataclass(frozen=True)
class SerialDiagEntry:
    ts: float
    category: str  # connect | ident | rx | tx | wasm | error
    panel: str
    port: str
    text: str


@dataclass
class SerialPanelState:
    panel: str
    port: str = ""
    online: bool = False
    rx_count: int = 0
    tx_count: int = 0
    last_rx_at: float = 0.0
    last_tx_at: float = 0.0


_MAX_LINES = 800


class _SerialDiagStore:
    """Thread-sicherer Ringpuffer — darf aus dem Bridge-Worker aufgerufen werden."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._enabled = False
        self._panels: dict[str, SerialPanelState] = {}
        self._buffers: dict[str, deque[SerialDiagEntry]] = {
            key: deque(maxlen=_MAX_LINES)
            for key in ("connect", "ident", "rx", "tx", "wasm", "error")
        }
        self._pending: list[SerialDiagEntry] = []
        self._pending_panels = False

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def set_enabled(self, enabled: bool) -> bool:
        with self._lock:
            self._enabled = bool(enabled)
            return self._enabled

    def snapshot_panels(self) -> list[SerialPanelState]:
        with self._lock:
            return sorted(
                self._panels.values(),
                key=lambda item: (item.panel, item.port),
            )

    def snapshot_buffer(self, category: str) -> list[SerialDiagEntry]:
        with self._lock:
            buf = self._buffers.get(category)
            if buf is None:
                return []
            return list(buf)

    def clear(self, category: str | None = None) -> None:
        with self._lock:
            if category is None:
                for buf in self._buffers.values():
                    buf.clear()
                self._pending.clear()
                self._pending_panels = False
                for state in self._panels.values():
                    state.rx_count = 0
                    state.tx_count = 0
                self._pending_panels = True
            else:
                buf = self._buffers.get(category)
                if buf is not None:
                    buf.clear()
                if category == "rx":
                    for state in self._panels.values():
                        state.rx_count = 0
                    self._pending_panels = True
                elif category == "tx":
                    for state in self._panels.values():
                        state.tx_count = 0
                    self._pending_panels = True

    def drain_pending(self) -> tuple[list[SerialDiagEntry], bool]:
        with self._lock:
            entries = self._pending
            self._pending = []
            panels_changed = self._pending_panels
            self._pending_panels = False
            return entries, panels_changed

    def _append_entry(
        self,
        category: str,
        panel: str,
        port: str,
        text: str,
    ) -> bool:
        if not text:
            return False
        entry = SerialDiagEntry(
            ts=time.time(),
            category=category,
            panel=panel or "?",
            port=port or "",
            text=text,
        )
        with self._lock:
            if not self._enabled and category not in ("connect",):
                return False
            buf = self._buffers.get(category)
            if buf is None:
                return False
            buf.append(entry)
            self._pending.append(entry)
            self._pending_panels = True
        return True

    @staticmethod
    def _is_ident_line(text: str) -> bool:
        upper = text.upper()
        return (
            "IDENT:" in upper
            or upper.startswith("VER")
            or '"status"' in text.lower()
            or "MAQ" in upper and "SN:" in upper
        )

    def set_all_panels_offline(self) -> None:
        with self._lock:
            for state in self._panels.values():
                state.online = False
            self._pending_panels = True

    def set_panel_online(
        self,
        panel: str,
        *,
        port: str = "",
        online: bool,
    ) -> None:
        if not panel:
            return
        verb = "CONNECTED" if online else "DISCONNECTED"
        with self._lock:
            state = self._panels.setdefault(panel, SerialPanelState(panel=panel))
            state.port = port or state.port
            state.online = bool(online)
            saved_port = state.port
            self._pending_panels = True
        if self._enabled:
            self._append_entry("connect", panel, saved_port, f"PANEL {verb}")

    def record_ident(self, panel: str, port: str, line: str) -> None:
        self._append_entry("ident", panel, port, line.strip())

    def record_rx(self, panel: str, port: str, line: str) -> None:
        text = line.strip()
        if not text:
            return
        if self._is_ident_line(text):
            self.record_ident(panel, port, text)
        self._append_entry("rx", panel, port, text)
        with self._lock:
            state = self._panels.setdefault(panel, SerialPanelState(panel=panel))
            state.port = port or state.port
            state.rx_count += 1
            state.last_rx_at = time.monotonic()
            self._pending_panels = True

    def record_tx(self, panel: str, port: str, payload: str) -> None:
        text = (payload or "").replace("\r", "").strip()
        if not text:
            return
        tx_lines = 0
        for part in text.split("\n"):
            part = part.strip()
            if part and self._append_entry("tx", panel, port, part):
                tx_lines += 1
        if tx_lines <= 0:
            return
        with self._lock:
            state = self._panels.setdefault(panel, SerialPanelState(panel=panel))
            state.port = port or state.port
            state.tx_count += tx_lines
            state.last_tx_at = time.monotonic()
            self._pending_panels = True

    def record_wasm(self, panel: str, port: str, text: str) -> None:
        self._append_entry("wasm", panel, port, text.strip())

    def record_error(self, panel: str, port: str, text: str) -> None:
        self._append_entry("error", panel, port, text.strip())


class SerialDiagHub(QObject):
    """Qt-Signale nur vom Main-Thread — Store ist thread-sicher."""

    entry_added = Signal(object)
    panels_changed = Signal()

    def __init__(self, store: _SerialDiagStore) -> None:
        super().__init__()
        self._store = store
        self._flush_scheduled = False

    @property
    def enabled(self) -> bool:
        return self._store.enabled

    def set_enabled(self, enabled: bool) -> None:
        self._store.set_enabled(enabled)
        if enabled:
            self.panels_changed.emit()
        self.schedule_flush()

    def snapshot_panels(self) -> list[SerialPanelState]:
        return self._store.snapshot_panels()

    def snapshot_buffer(self, category: str) -> list[SerialDiagEntry]:
        return self._store.snapshot_buffer(category)

    def clear(self, category: str | None = None) -> None:
        self._store.clear(category)
        if category in (None, "rx", "tx"):
            self.panels_changed.emit()

    def set_all_panels_offline(self) -> None:
        self._store.set_all_panels_offline()
        self.schedule_flush()

    def set_panel_online(
        self,
        panel: str,
        *,
        port: str = "",
        online: bool,
    ) -> None:
        self._store.set_panel_online(panel, port=port, online=online)
        self.schedule_flush()

    def record_ident(self, panel: str, port: str, line: str) -> None:
        self._store.record_ident(panel, port, line)
        self.schedule_flush()

    def record_rx(self, panel: str, port: str, line: str) -> None:
        self._store.record_rx(panel, port, line)
        self.schedule_flush()

    def record_tx(self, panel: str, port: str, payload: str) -> None:
        self._store.record_tx(panel, port, payload)
        self.schedule_flush()

    def record_wasm(self, panel: str, port: str, text: str) -> None:
        self._store.record_wasm(panel, port, text)
        self.schedule_flush()

    def record_error(self, panel: str, port: str, text: str) -> None:
        self._store.record_error(panel, port, text)
        self.schedule_flush()

    def schedule_flush(self) -> None:
        if self._flush_scheduled:
            return
        self._flush_scheduled = True
        QTimer.singleShot(0, self._flush_ui)

    def _flush_ui(self) -> None:
        self._flush_scheduled = False
        entries, panels_changed = self._store.drain_pending()
        for entry in entries:
            self.entry_added.emit(entry)
        if panels_changed:
            self.panels_changed.emit()


_store = _SerialDiagStore()
_hub: SerialDiagHub | None = None


def ensure_serial_diag_hub() -> SerialDiagHub:
    """Hub auf dem Main-Thread anlegen (beim App-Start oder Tab-Open)."""
    global _hub
    if _hub is None:
        _hub = SerialDiagHub(_store)
    return _hub


def serial_diag() -> SerialDiagHub:
    """Hub für UI — nur vom Main-Thread verwenden."""
    return ensure_serial_diag_hub()


def _notify_ui_flush() -> None:
    hub = _hub
    if hub is None:
        return
    app = QCoreApplication.instance()
    if app is None or QThread.currentThread() == app.thread():
        hub.schedule_flush()
    else:
        QTimer.singleShot(0, hub.schedule_flush)


def record_rx(panel: str, port: str, line: str) -> None:
    _store.record_rx(panel, port, line)
    _notify_ui_flush()


def record_tx(panel: str, port: str, payload: str) -> None:
    _store.record_tx(panel, port, payload)
    _notify_ui_flush()


def record_wasm(panel: str, port: str, text: str) -> None:
    _store.record_wasm(panel, port, text)
    _notify_ui_flush()


def record_error(panel: str, port: str, text: str) -> None:
    _store.record_error(panel, port, text)
    _notify_ui_flush()


def set_all_panels_offline() -> None:
    _store.set_all_panels_offline()
    _notify_ui_flush()


def set_panel_online(panel: str, *, port: str = "", online: bool) -> None:
    _store.set_panel_online(panel, port=port, online=online)
    _notify_ui_flush()
