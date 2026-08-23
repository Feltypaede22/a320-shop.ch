"""Fenix RMP — LVAR-Polling für Captain (RMP1) und FO (RMP2)."""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QThread, Signal

from app.services.rmp_lvar_client import RmpLvarClient
from app.services.rmp_lvars import (
    DEFAULT_RMP_SLOT,
    RMP_PROFILES,
    RmpProfile,
    all_rmp_sync_lvar_names,
    format_active_frequency,
    format_standby_frequency,
    get_rmp_profile,
)
from app.services.pedestal_sim_backend import (
    acquire_pedestal_sim_backend,
    release_pedestal_sim_backend,
)
from app.services.settings_manager import SettingsManager
from app.services.sim_backend.wasm_push import add_lvar_listener, remove_lvar_listener


@dataclass
class RmpBridgeState:
    running: bool = False
    msfs_connected: bool = False
    message: str = "Gestoppt"
    slot: str = DEFAULT_RMP_SLOT
    slot_title: str = ""
    active_text: str = "———"
    standby_text: str = "———"
    power_on: bool = False
    sel_on: bool = False
    indicators: dict[str, bool] = field(default_factory=dict)


def _all_rmp_lvar_names() -> list[str]:
    names: set[str] = set()
    for profile in RMP_PROFILES.values():
        names.update(
            (
                profile.active_lvar,
                profile.standby_lvar,
                profile.power_lvar,
                profile.xfer_lvar,
                profile.inner_enc_lvar,
                profile.outer_enc_lvar,
                profile.sel_indicator_lvar,
            )
        )
        for channel in profile.channels:
            names.add(channel.switch_lvar)
            names.add(channel.indicator_lvar)
    return sorted(names)


class RmpFenixBridgeWorker(QThread):
    state_changed = Signal(object)
    log_message = Signal(str, str)

    def __init__(
        self,
        settings: SettingsManager | None = None,
        slot: str = DEFAULT_RMP_SLOT,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings or SettingsManager()
        self._slot = slot
        self._profile = get_rmp_profile(slot)
        self._stop_event = threading.Event()
        self._sim_backend = None
        self._lvar: RmpLvarClient | None = None
        self._holds_backend = False
        self._slot_lock = threading.Lock()
        self._subscribed = False
        self._cmd_queue: queue.Queue[tuple] = queue.Queue()
        self._push_dirty = threading.Event()
        self._sync_lvar_names = all_rmp_sync_lvar_names()
        self._lvar_listener = self._on_lvar_push

    def set_slot(self, slot: str) -> None:
        with self._slot_lock:
            self._slot = slot
            self._profile = get_rmp_profile(slot)

    def run(self) -> None:
        self._stop_event.clear()
        self._subscribed = False
        self._last_error = ""
        self.state_changed.emit(
            RmpBridgeState(
                running=True,
                slot=self._profile.key,
                slot_title=self._profile.title_key,
                message="Verbinde mit MSFS…",
            )
        )

        from app.services.sim_backend.wasm_push import add_lvar_listener, remove_lvar_listener
        add_lvar_listener(self._on_lvar_push)
        try:
            while not self._stop_event.is_set():
                self._process_commands()
                if not self._ensure_backend():
                    msg = self._last_error or "MSFS nicht erreichbar — Fenix A320 im Cockpit?"
                    self.state_changed.emit(
                        RmpBridgeState(
                            running=True,
                            msfs_connected=False,
                            slot=self._profile.key,
                            slot_title=self._profile.title_key,
                            message=msg,
                        )
                    )
                    time.sleep(1.0)
                    continue

                self._refresh_lvar_cache()
                self._emit_current_state()
                if self._push_dirty.wait(0.05):
                    self._push_dirty.clear()
                    self._emit_current_state()
        finally:
            try:
                remove_lvar_listener(self._on_lvar_push)
            except Exception:
                pass
            self._lvar_listener = None

        if self._sim_backend is not None:
            if self._holds_backend:
                release_pedestal_sim_backend()
                self._holds_backend = False
            self._sim_backend = None
        self._lvar = None
        self.state_changed.emit(
            RmpBridgeState(
                running=False,
                slot=self._profile.key,
                slot_title=self._profile.title_key,
                message="Gestoppt",
            )
        )

    def stop_worker(self) -> None:
        self._stop_event.set()

    def pulse_channel(self, key: str) -> None:
        self._cmd_queue.put(("pulse", key))

    def set_power(self, on: bool) -> None:
        self._cmd_queue.put(("power", on))

    def xfer(self) -> None:
        self._cmd_queue.put(("xfer",))

    def nudge_encoder(self, inner: bool, direction: int) -> None:
        self._cmd_queue.put(("enc", inner, direction))

    def _process_commands(self) -> None:
        while True:
            try:
                cmd = self._cmd_queue.get_nowait()
            except queue.Empty:
                break
            op = cmd[0]
            if op == "pulse":
                self._do_pulse_channel(str(cmd[1]))
            elif op == "power":
                self._do_set_power(bool(cmd[1]))
            elif op == "xfer":
                self._do_xfer()
            elif op == "enc":
                self._do_nudge_encoder(bool(cmd[1]), int(cmd[2]))

    def _ensure_backend(self) -> bool:
        backend = self._sim_backend
        if backend is not None and backend.ping():
            return True

        if backend is not None:
            if self._holds_backend:
                release_pedestal_sim_backend()
                self._holds_backend = False
        self._sim_backend = None
        self._lvar = None
        self._subscribed = False

        try:
            backend = acquire_pedestal_sim_backend(self._settings)
        except Exception as exc:
            self._last_error = str(exc)
            self.log_message.emit(self._last_error, "warn")
            return False

        self._sim_backend = backend
        self._lvar = RmpLvarClient(backend)
        self._holds_backend = True
        self._last_error = ""
        self._subscribe_lvars()
        self._prime_state()
        return True

    def _prime_state(self) -> None:
        self._refresh_lvar_cache()

    def _refresh_lvar_cache(self) -> None:
        backend = self._sim_backend
        if backend is None:
            return
        batch = getattr(backend, "batch_get_lvars", None)
        if batch is None:
            return
        profile = self._current_profile()
        names = [
            profile.active_lvar,
            profile.standby_lvar,
            profile.power_lvar,
            profile.sel_indicator_lvar,
            *[ch.indicator_lvar for ch in profile.channels],
        ]
        try:
            batch(names)
        except Exception:
            pass

    def _on_lvar_push(self, name: str, _value: float) -> None:
        if name in self._sync_lvar_names:
            self._push_dirty.set()

    def _emit_current_state(self) -> None:
        if self._stop_event.is_set() or self._lvar is None:
            return
        backend = self._sim_backend
        if backend is None or not backend.ping():
            return
        state = self._read_state()
        state.running = True
        state.msfs_connected = True
        route = getattr(backend, "lvar_route", getattr(backend, "name", "MSFS"))
        if self._lvars_ready():
            state.message = f"Verbunden ({route})"
        else:
            state.message = f"MSFS ok ({route}) — LVARs laden (Fenix A320 im Cockpit?)"
        self.state_changed.emit(state)

    def _subscribe_lvars(self) -> None:
        names = _all_rmp_lvar_names()
        live = all_rmp_sync_lvar_names()
        backend = self._sim_backend
        if backend is not None and hasattr(backend, "subscribe_lvars"):
            try:
                backend.subscribe_lvars(names, live_names=live)
            except TypeError:
                backend.subscribe_lvars(names)
        self._subscribed = True

    def _lvars_ready(self) -> bool:
        lvar = self._lvar
        profile = self._current_profile()
        if not lvar:
            return False
        probe = lvar.get_fast(profile.power_lvar, max_age=2.0)
        if probe is not None:
            return True
        probe = lvar.get_fast(profile.active_lvar, max_age=2.0)
        return probe is not None

    def _current_profile(self) -> RmpProfile:
        with self._slot_lock:
            return self._profile

    def _read_state(self) -> RmpBridgeState:
        profile = self._current_profile()
        lvar = self._lvar
        if not lvar:
            return RmpBridgeState(slot=profile.key, slot_title=profile.title_key)
        power_raw = lvar.get_fast(profile.power_lvar, max_age=0.25)
        power_on = power_raw is not None and int(power_raw) == 0
        indicators: dict[str, bool] = {}
        for channel in profile.channels:
            raw = lvar.get_fast(channel.indicator_lvar, max_age=0.25)
            indicators[channel.key] = bool(raw and int(raw))
        sel_raw = lvar.get_fast(profile.sel_indicator_lvar, max_age=0.25)
        return RmpBridgeState(
            slot=profile.key,
            slot_title=profile.title_key,
            active_text=format_active_frequency(
                lvar.get_fast(profile.active_lvar, max_age=0.25)
            ),
            standby_text=format_standby_frequency(
                lvar.get_fast(profile.standby_lvar, max_age=0.25)
            ),
            power_on=power_on,
            sel_on=bool(sel_raw and int(sel_raw)),
            indicators=indicators,
        )

    def _do_pulse_channel(self, key: str) -> None:
        profile = self._current_profile()
        lvar = self._lvar
        if not lvar:
            return
        for channel in profile.channels:
            if channel.key != key:
                continue
            if channel.pulse:
                lvar.increment(channel.switch_lvar)
            else:
                lvar.set(channel.switch_lvar, 1.0)
                time.sleep(0.04)
                lvar.set(channel.switch_lvar, 0.0)
            self._emit_current_state()
            return

    def _do_set_power(self, on: bool) -> None:
        profile = self._current_profile()
        if self._lvar:
            self._lvar.set(profile.power_lvar, 0.0 if on else 1.0)
            self._emit_current_state()

    def _do_xfer(self) -> None:
        profile = self._current_profile()
        if self._lvar:
            self._lvar.increment(profile.xfer_lvar)
            self._emit_current_state()

    def _do_nudge_encoder(self, inner: bool, direction: int) -> None:
        profile = self._current_profile()
        if not self._lvar:
            return
        name = profile.inner_enc_lvar if inner else profile.outer_enc_lvar
        if direction > 0:
            self._lvar.increment(name)
        else:
            self._lvar.decrement(name)
        self._emit_current_state()


class RmpFenixBridge(QObject):
    state_changed = Signal(object)
    log_message = Signal(str, str)

    def __init__(
        self,
        settings: SettingsManager | None = None,
        slot: str = DEFAULT_RMP_SLOT,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings or SettingsManager()
        self._slot = slot
        self._worker: RmpFenixBridgeWorker | None = None
        self._state = RmpBridgeState(
            slot=slot,
            slot_title=get_rmp_profile(slot).title_key,
        )

    @property
    def slot(self) -> str:
        return self._slot

    @property
    def is_running(self) -> bool:
        return bool(self._worker and self._worker.isRunning())

    @property
    def state(self) -> RmpBridgeState:
        return self._state

    def set_slot(self, slot: str) -> None:
        self._slot = slot
        worker = self._worker
        if worker and worker.isRunning():
            worker.set_slot(slot)
        profile = get_rmp_profile(slot)
        self._state = RmpBridgeState(
            running=self._state.running,
            msfs_connected=self._state.msfs_connected,
            message=self._state.message,
            slot=profile.key,
            slot_title=profile.title_key,
            active_text=self._state.active_text,
            standby_text=self._state.standby_text,
            power_on=self._state.power_on,
            sel_on=self._state.sel_on,
            indicators=dict(self._state.indicators),
        )
        self.state_changed.emit(self._state)

    def start(self) -> None:
        if self.is_running:
            return
        self._worker = RmpFenixBridgeWorker(
            settings=self._settings,
            slot=self._slot,
        )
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

    def pulse_channel(self, key: str) -> None:
        worker = self._worker
        if worker and worker.isRunning():
            worker.pulse_channel(key)

    def set_power(self, on: bool) -> None:
        worker = self._worker
        if worker and worker.isRunning():
            worker.set_power(on)

    def xfer(self) -> None:
        worker = self._worker
        if worker and worker.isRunning():
            worker.xfer()

    def nudge_encoder(self, inner: bool, direction: int) -> None:
        worker = self._worker
        if worker and worker.isRunning():
            worker.nudge_encoder(inner, direction)

    def _on_worker_state(self, state: RmpBridgeState) -> None:
        self._state = state
        self.state_changed.emit(state)

    def _on_worker_finished(self) -> None:
        if self.sender() is self._worker:
            self._worker = None
        profile = get_rmp_profile(self._slot)
        self._state = RmpBridgeState(
            running=False,
            slot=profile.key,
            slot_title=profile.title_key,
            message="Gestoppt",
        )
        self.state_changed.emit(self._state)
