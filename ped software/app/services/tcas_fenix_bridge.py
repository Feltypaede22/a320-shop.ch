"""Fenix TCAS — Squawk-Sync über SimConnect (ohne Fenix-WASM)."""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QThread, Signal, Slot

from app.services.pedestal_sim_backend import (
    acquire_pedestal_sim_backend,
    release_pedestal_sim_backend,
)
from app.services.settings_manager import SettingsManager
from app.services.tcas_commands import execute_tcas_button
from app.services.tcas_lvar_client import TcasLvarClient
from app.services.tcas_lvars import format_tcas_squawk_display, read_tcas_indicators
from app.services.fenix_bridge import _resolve_tcas_atc_fail


@dataclass
class TcasBridgeState:
    running: bool = False
    msfs_connected: bool = False
    message: str = "Gestoppt"
    squawk_text: str = "    "
    squawk_code: int | None = None
    atc_fail: bool = False
    indicators: dict[str, bool] = field(default_factory=dict)


class TcasFenixBridgeWorker(QThread):
    state_changed = Signal(object)
    log_message = Signal(str, str)

    def __init__(self, settings: SettingsManager | None = None, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings or SettingsManager()
        self._stop_event = threading.Event()
        self._sim_backend = None
        self._lvar: TcasLvarClient | None = None
        self._holds_backend = False
        self._squawk_cache: int | None = None
        self._last_error = ""
        self._cmd_queue: queue.Queue[str] = queue.Queue()

    def press_button(self, key: str) -> None:
        if key:
            self._cmd_queue.put(key)

    def _process_commands(self) -> None:
        while True:
            try:
                key = self._cmd_queue.get_nowait()
            except queue.Empty:
                break
            lvar = self._lvar
            backend = self._sim_backend
            if lvar is None or backend is None:
                continue
            execute_tcas_button(key, lvar, backend)

    def run(self) -> None:
        self._stop_event.clear()
        self._last_error = ""
        self.state_changed.emit(
            TcasBridgeState(running=True, message="Verbinde mit MSFS…")
        )
        try:
            while not self._stop_event.is_set():
                self._process_commands()
                if not self._ensure_backend():
                    msg = self._last_error or "MSFS nicht erreichbar"
                    self.state_changed.emit(
                        TcasBridgeState(
                            running=True,
                            msfs_connected=False,
                            message=msg,
                        )
                    )
                    time.sleep(1.0)
                    continue

                text, cache = format_tcas_squawk_display(
                    self._lvar,
                    simvars=self._sim_backend,
                    max_age=0.05,
                    squawk_cache=self._squawk_cache,
                )
                self._squawk_cache = cache
                atc_fail = bool(_resolve_tcas_atc_fail(self._lvar, max_age=0.05))
                indicators = read_tcas_indicators(self._lvar, max_age=0.05)
                route = getattr(
                    self._sim_backend, "lvar_route", getattr(self._sim_backend, "name", "MSFS")
                )
                self.state_changed.emit(
                    TcasBridgeState(
                        running=True,
                        msfs_connected=True,
                        message=f"Verbunden ({route})",
                        squawk_text=text,
                        squawk_code=cache,
                        atc_fail=atc_fail,
                        indicators=indicators,
                    )
                )
                time.sleep(0.1)
        finally:
            if self._holds_backend:
                release_pedestal_sim_backend()
                self._holds_backend = False
            self._sim_backend = None
            self._lvar = None
            self.state_changed.emit(TcasBridgeState(message="Gestoppt"))

    def stop_worker(self) -> None:
        self._stop_event.set()

    def _ensure_backend(self) -> bool:
        backend = self._sim_backend
        if backend is not None and backend.ping():
            return True

        if self._holds_backend:
            release_pedestal_sim_backend()
            self._holds_backend = False
        self._sim_backend = None
        self._lvar = None

        try:
            backend = acquire_pedestal_sim_backend(self._settings)
        except Exception as exc:
            self._last_error = str(exc)
            self.log_message.emit(self._last_error, "warn")
            return False

        self._sim_backend = backend
        self._lvar = TcasLvarClient(backend)
        self._holds_backend = True
        self._last_error = ""
        return True


class TcasFenixBridge(QObject):
    state_changed = Signal(object)
    log_message = Signal(str, str)

    def __init__(self, settings: SettingsManager | None = None, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings or SettingsManager()
        self._worker: TcasFenixBridgeWorker | None = None
        self._state = TcasBridgeState()

    @property
    def is_running(self) -> bool:
        return bool(self._worker and self._worker.isRunning())

    @property
    def state(self) -> TcasBridgeState:
        return self._state

    def start(self) -> None:
        if self.is_running:
            return
        self._worker = TcasFenixBridgeWorker(settings=self._settings)
        from PySide6.QtCore import Qt
        self._worker.state_changed.connect(self._on_worker_state, Qt.ConnectionType.QueuedConnection)
        self._worker.log_message.connect(self.log_message.emit, Qt.ConnectionType.QueuedConnection)
        self._worker.finished.connect(self._on_worker_finished, Qt.ConnectionType.QueuedConnection)
        self._worker.start()

    def stop(self) -> None:
        worker = self._worker
        if not worker or not worker.isRunning():
            return
        worker.stop_worker()
        from PySide6.QtWidgets import QApplication
        import time
        deadline = time.monotonic() + 3.0
        while worker.isRunning() and time.monotonic() < deadline:
            if QApplication.instance():
                QApplication.processEvents()
            time.sleep(0.05)

    def press_button(self, key: str) -> None:
        worker = self._worker
        if worker and worker.isRunning():
            worker.press_button(key)

    # @Slot(...): verhindert PySide6/shiboken Proxy-Erstellungs-Race bei der
    # QueuedConnection vom Worker-Thread (siehe rmp_fenix_bridge.py für Details).
    @Slot(object)
    def _on_worker_state(self, state: TcasBridgeState) -> None:
        self._state = state
        self.state_changed.emit(state)

    @Slot()
    def _on_worker_finished(self) -> None:
        self._worker = None
        self._state = TcasBridgeState(message="Gestoppt")
        self.state_changed.emit(self._state)
