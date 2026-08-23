"""App-Lifecycle — Shutdown, Session, Recovery (aus MainWindow ausgelagert)."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from app.i18n.translator import tr
from app.services.app_runtime import debug_event
from app.services.app_session_state import AppSessionState

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow, QStackedWidget, QStatusBar


class AppLifecycleController:
    def __init__(
        self,
        *,
        window: QMainWindow,
        session_state: AppSessionState,
        pages: QStackedWidget,
        status_bar: QStatusBar,
        fenix_bridge,
        pcb_manager,
        pcbs_tab,
        on_stop_all_bridges: Callable[[], None],
        on_power_off_hardware: Callable[[], None],
        on_show_goodbye_hardware: Callable[[int], None],
        on_shutdown_tabs: Callable[[], None],
        on_start_bridge: Callable[[], None],
    ) -> None:
        self._window = window
        self._session_state = session_state
        self._pages = pages
        self._status = status_bar
        self._fenix_bridge = fenix_bridge
        self._pcb_manager = pcb_manager
        self._pcbs = pcbs_tab
        self._panels_shutdown_done = False
        self._stop_all_bridges = on_stop_all_bridges
        self._power_off_hardware = on_power_off_hardware
        self._show_goodbye_hardware = on_show_goodbye_hardware
        self._shutdown_tabs = on_shutdown_tabs
        self._start_bridge = on_start_bridge
        self._stop_usb_hotplug: Callable[[], None] | None = None
        self._stop_timers: Callable[[], None] | None = None

    @property
    def panels_shutdown_done(self) -> bool:
        return self._panels_shutdown_done

    def set_stop_hooks(
        self,
        *,
        stop_usb_hotplug: Callable[[], None] | None = None,
        stop_timers: Callable[[], None] | None = None,
    ) -> None:
        self._stop_usb_hotplug = stop_usb_hotplug
        self._stop_timers = stop_timers

    def persist_session_state(self) -> None:
        #region debug-point B:session-timer
        debug_event(
            "ui.timer.session.enter",
            panels_shutdown_done=bool(self._panels_shutdown_done),
            nav_index=int(self._pages.currentIndex()),
            fenix_running=bool(self._fenix_bridge.is_running),
        )
        try:
            if self._panels_shutdown_done:
                return
            self._session_state.mark_running(
                fenix_connect_running=self._fenix_bridge.is_running,
                nav_index=self._pages.currentIndex(),
            )
        finally:
            debug_event(
                "ui.timer.session.exit",
                panels_shutdown_done=bool(self._panels_shutdown_done),
                nav_index=int(self._pages.currentIndex()),
                fenix_running=bool(self._fenix_bridge.is_running),
            )
        #endregion

    def offer_crash_recovery(self) -> None:
        # Crash-Recovery Meldung auf Wunsch des Nutzers deaktiviert.
        self._session_state.clear_recovery()
        return

    def emergency_shutdown(self) -> None:
        answer = QMessageBox.warning(
            self._window,
            tr("menu.file.emergency_exit"),
            tr("menu.file.emergency_confirm"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._panels_shutdown_done = False
        self.goodbye_sequence(goodbye_secs=0)

    def shutdown_panels(self) -> None:
        if self._panels_shutdown_done:
            return
        self.goodbye_sequence(goodbye_secs=0)

    def goodbye_sequence(self, goodbye_secs: int = 30) -> None:
        if self._panels_shutdown_done:
            return
        self._panels_shutdown_done = True

        self._status.showMessage("Wird beendet…")
        QApplication.processEvents()

        self._stop_all_bridges()
        if self._stop_usb_hotplug:
            self._stop_usb_hotplug()
        if self._stop_timers:
            self._stop_timers()

        if goodbye_secs > 0:
            self._show_goodbye_hardware(goodbye_secs)
        self._power_off_hardware()
        self._shutdown_tabs()

        self._status.showMessage("Hardware heruntergefahren.")
        self._session_state.mark_clean_exit()
