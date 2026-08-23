"""Zentraler App-Zustand — ersetzt verstreute Timer/Callbacks schrittweise."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class AppState(QObject):
    sim_connected_changed = Signal(bool, str)
    fenix_running_changed = Signal(bool, str)
    panels_changed = Signal(int, int)
    warnings_changed = Signal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._sim_connected = False
        self._sim_message = ""
        self._fenix_running = False
        self._fenix_message = ""
        self._panels_online = 0
        self._panels_total = 0
        self._warning_count = 0

    @property
    def sim_connected(self) -> bool:
        return self._sim_connected

    @property
    def sim_message(self) -> str:
        return self._sim_message

    @property
    def fenix_running(self) -> bool:
        return self._fenix_running

    @property
    def fenix_message(self) -> str:
        return self._fenix_message

    @property
    def panels_online(self) -> int:
        return self._panels_online

    @property
    def panels_total(self) -> int:
        return self._panels_total

    @property
    def warning_count(self) -> int:
        return self._warning_count

    def set_sim(self, connected: bool, message: str = "") -> None:
        if connected == self._sim_connected and message == self._sim_message:
            return
        self._sim_connected = connected
        self._sim_message = message
        self.sim_connected_changed.emit(connected, message)

    def set_fenix(self, running: bool, message: str = "") -> None:
        if running == self._fenix_running and message == self._fenix_message:
            return
        self._fenix_running = running
        self._fenix_message = message
        self.fenix_running_changed.emit(running, message)

    def set_panels(self, online: int, total: int) -> None:
        if online == self._panels_online and total == self._panels_total:
            return
        self._panels_online = online
        self._panels_total = total
        self.panels_changed.emit(online, total)

    def set_warning_count(self, count: int) -> None:
        if count == self._warning_count:
            return
        self._warning_count = count
        self.warnings_changed.emit(count)
