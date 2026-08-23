from __future__ import annotations

import logging
import os
import threading
import time
import traceback

from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

# MAX SPEED: Alle Debug-Funktionen deaktiviert
def debug_log(*args, **kwargs):
    pass
def debug_event(*args, **kwargs):
    pass

from app.i18n.translator import Translator, tr
from app.services.settings_manager import SettingsManager
from app.ui.dialogs.settings_dialog import SettingsDialog

from app.services.bridge_autoconnect import BridgeAutoConnect
from app.ui.styles import APP_STYLESHEET
from app.services.rmp_companion import write_control_status
from app.services.app_session_state import AppSessionState
from app.services.app_state import AppState
from app.services.usb_port_diagnostics import collect_duplicate_usb_warnings
from app.ui.controllers.navigation_controller import (
    NAV_ENTRIES,
    NavigationController,
    PAGE_ATC_COMMANDS,
    PAGE_LIVE_LOG,
    PAGE_HARDWARE_DIAG,
    PAGE_LVAR_EDITOR,
    PAGE_OHP_DIAG,
    PAGE_SERIAL_DIAG,
    PAGE_SOUND,
    PAGE_VERBINDUNG,
)
from app.ui.tabs.live_log_tab import LiveLogTab
from app.ui.widgets.lazy_tab_host import LazyTabHost
from app.services.winwing_fcu_device import WinwingFcuDevice
from app.services.winwing_hid_device import WinwingHidDevice


class MainWindow(QMainWindow):
    _update_check_done = Signal(object)

    def __init__(self, *, app_mode: str = "full", delayed_init: bool = False, parent=None) -> None:
        # Instrumentierung für Hypothese 5: PySide6-Installationsproblem
        debug_log("QT_INIT_START", "Starting Qt initialization check", {
            "app_mode": app_mode,
            "delayed_init": delayed_init,
            "parent_exists": parent is not None
        })
        
        # Qt-Versions-Check
        try:
            from PySide6 import QtCore
            debug_log("QT_VERSION_CHECK", "Qt version information", {
                "qt_version": QtCore.qVersion(),
                "pyside6_version": QtCore.__version__,
                "qt_module_loaded": True
            })
        except Exception as e:
            debug_log("QT_VERSION_ERROR", f"Qt version check failed: {e}", {
                "error": str(e),
                "error_type": type(e).__name__
            })
        super().__init__(parent)
        self._app_mode = str(app_mode or "full").strip().lower()
        self._flash_only_mode = self._app_mode == "flash"
        self._sim_only_mode = self._app_mode == "sim"
        self._integration_diag_mode = self._app_mode == "integration_diag"
        self._delayed_init = delayed_init
        self.resize(1180, 760)
        self.setMinimumSize(1100, 700)
        self.setStyleSheet(APP_STYLESHEET)

        self._translator = Translator.instance()
        self._settings = SettingsManager()
        self._translator.apply_language(self._settings.language)
        self._update_check_done.connect(self._on_update_check_result)
        self._settings.migrate_sim_backend_to_wasm()
        # SimConnect-Ballast entfernt. Die WasmInterfaceService Singleton ist nun
        # die Single Source of Truth.
        self._nav_items: list[tuple[str, int]] = []
        self._title_label: QLabel | None = None
        self._subtitle_label: QLabel | None = None
        self._version_label: QLabel | None = None
        self._menu_actions: dict[str, QAction] = {}
        self._startup_scan_done = False
        self._panels_shutdown_done = False
        self._hardware_powered_off = False
        self._sim_services_started = False
        self._last_wasm_connected = False
        self._autoconnect_started = False
        self._background_services_started_once = False
        self._door_display_udp = None
        self._autoconnect = None
        self._mcdu_autoconnect = None
        self._fcu_autoconnect = None
        self._sim_session = None
        self._session_state = AppSessionState(self._settings)
        self._app_state = AppState(parent=self)
        self._navigation: NavigationController | None = None
        self._simple_nav_mode = os.getenv("FENIX_SIMPLE_NAV", "1").strip().lower() not in {
            "0",
            "false",
            "no",
            "off",
        }
        self._simple_nav_buttons: dict[int, QPushButton] = {}
        self._simple_nav_locked = self._simple_nav_mode
        self._ui_ready = False
        self._lazy_hosts: dict[int, LazyTabHost] = {}
        self._mcdu_hub = None
        self._mcdu = None
        self._autopilot = None
        self._show_page_busy = False

        self._pcb_manager = None
        self._fenix_bridge = None
        self._live_log: LiveLogTab | None = None
        from app.ui.live_log_policy import LiveLogPolicy

        self._live_log_policy = LiveLogPolicy()
        self._status_update_timer: "QTimer | None" = None
        self._status_update_pending = False
        self._connection_refresh_timer: "QTimer | None" = None
        self._last_com_cache_invalidate_at = 0.0
        self._connection_refresh_busy = False
        self._msfs_offline_mode = False
        self._msfs_offline_debounce_timer: "QTimer | None" = None
        self._sound_tab = None
        self._serial_diag_tab = None
        self._hardware_diag_tab = None
        self._ohp_diag_tab = None
        self._lvar_editor_tab = None

        # config_loader frühzeitig importieren, damit er überall in __init__ verfügbar ist
        from app.services.config_loader import load_config
        self._loaded = load_config()

        self._nav_buttons: list[QPushButton] = []
        self._pages = QStackedWidget()

        self._fcu_device = WinwingFcuDevice(parent=self)
        self._mcdu_device = WinwingHidDevice(parent=self)
        self._mcdu_device.set_splash_provider(self._default_mcdu_splash)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._on_application_quit)

        # _pcbs wird später in _initialize_services() erstellt
        self._pcbs = None

        # Index 0: ungenutzt. Index 1: PcbsTab (Verbindung) — wird in _initialize_services() gesetzt.
        self._pages.addWidget(self._build_welcome_placeholder())
        self._pages.addWidget(self._build_welcome_placeholder())
        for page_index in range(2, 15):
            host = LazyTabHost(
                lambda idx=page_index: self._build_lazy_page(idx),
                parent=self._pages,
            )
            self._pages.addWidget(host)
            self._lazy_hosts[page_index] = host

        shell = QWidget()
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        shell_layout.addWidget(self._build_header())
        if self._simple_nav_mode:
            shell_layout.addWidget(self._build_simple_navbar())
            shell_layout.addWidget(self._pages, stretch=1)
        else:
            sidebar = self._build_sidebar()
            body = QWidget()
            body_layout = QHBoxLayout(body)
            body_layout.setContentsMargins(0, 0, 0, 0)
            body_layout.setSpacing(0)
            body_layout.addWidget(sidebar)
            body_layout.addWidget(self._pages, stretch=1)
            shell_layout.addWidget(body, stretch=1)
        self.setCentralWidget(shell)

        self._status = QStatusBar()
        self.setStatusBar(self._status)
        self._status.hide()

        self._build_menu_bar()
        self.retranslate_ui()
        self._translator.language_changed.connect(self.retranslate_ui)
        icon_path = Path(__file__).resolve().parent / "assets" / "logo.png"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))
        
        # Signal-Verbindung wird später in _initialize_services() hergestellt
        # self._pcb_manager.scan_finished.connect(self._on_startup_scan_finished)

        self._usb_hotplug = None
        self._lifecycle = None
        self._services_initializing = False
        self._services_initialized = False
        
        # Debug: Service-Status bei Initialisierung (Hypothese 1)
        debug_log("SERVICE_INIT_START", "Starting service initialization", {
            "delayed_init": bool(self._delayed_init),
            "lifecycle_is_none": self._lifecycle is None,
            "services_initializing": self._services_initializing,
            "services_initialized": self._services_initialized,
            "thread_name": threading.current_thread().name
        })
        
        # Sofortige Initialisierung nur wenn nicht verzögert
        if not self._delayed_init:
            debug_log("IMMEDIATE_SERVICE_INIT", "Starting services immediately")
            self._initialize_services()
        else:
            pass

        # Signal-Verbindungen werden später in _initialize_services() hergestellt
        debug_log("MAINWINDOW_INIT_COMPLETE", "MainWindow.__init__ completed successfully")
        
        # Nur Signal-Verbindungen herstellen wenn Bridges existieren
        # if self._mcdu_fenix_bridge is not None:
        #     self._mcdu_fenix_bridge.state_changed.connect(self._on_mcdu_bridge_state)
        #     self._mcdu_fenix_bridge.log_message.connect(self._pcbs.append_log)
        # 
        # if self._fcu_fenix_bridge is not None:
        #     self._fcu_fenix_bridge.state_changed.connect(self._on_fcu_bridge_state)
        #     self._fcu_fenix_bridge.log_message.connect(self._pcbs.append_log)
        # 
        # if self._fenix_bridge is not None:
        #     self._fenix_bridge.log_message.connect(self._pcbs.append_log)

        # config_loader importieren und self._loaded initialisieren (fehlte in init!)
        # self._loaded wurde bereits weiter oben importiert und geladen!
        
        self._apply_loaded_config()

        if self._usb_hotplug is not None:
            self._usb_hotplug.topology_changed.connect(self._update_app_status, Qt.ConnectionType.QueuedConnection)
        
        write_control_status(fenix_connect=False, msfs_connected=False)

        self._last_pcb_snapshot: tuple[tuple[str, str, str], ...] = ()
        # _pcb_manager wird später in _initialize_services() initialisiert
        # Signal-Verbindung wird dort hergestellt

        # _lifecycle wird in _initialize_services() erstellt
        # NICHT auf None setzen, wenn es bereits initialisiert wurde!
        # self._lifecycle = None  # Diese Zeile wurde entfernt, da sie den initialisierten Wert überschreibt

        self._companion_timer = QTimer(self)
        self._companion_timer.setInterval(3000)
        self._companion_timer.timeout.connect(self._heartbeat_companion_status)
        if not self._integration_diag_mode:
            self._companion_timer.start()

        # Diese Timer werden später in start_background_services() gestartet
        # QTimer.singleShot(0, self._start_port_scan)
        # QTimer.singleShot(1500, self._lifecycle.offer_crash_recovery)

        self._pages.setCurrentIndex(PAGE_VERBINDUNG)
        if self._integration_diag_mode:
            self._pages.setCurrentIndex(PAGE_OHP_DIAG)

    def _allowed_nav_pages(self) -> set[int] | None:
        if self._integration_diag_mode:
            return {PAGE_OHP_DIAG, PAGE_HARDWARE_DIAG, PAGE_LVAR_EDITOR}
        # In der normalen Main diese Reiter ausblenden.
        return {
            entry.page_index
            for entry in NAV_ENTRIES
            if entry.page_index
            not in {
                PAGE_OHP_DIAG,
                PAGE_HARDWARE_DIAG,
                PAGE_LVAR_EDITOR,
                PAGE_SERIAL_DIAG,
                PAGE_ATC_COMMANDS,
            }
        }

    def _show_verbindung(self) -> None:
        """Verbindung/PCBs anzeigen (Startseite, kein Nav-Reiter)."""
        self._pages.setCurrentIndex(PAGE_VERBINDUNG)
        self._settings.set_last_nav_index(PAGE_VERBINDUNG)
        if self._navigation is not None:
            self._navigation.set_active(PAGE_VERBINDUNG)
        else:
            self._apply_simple_nav_active(PAGE_VERBINDUNG)
            self._apply_home_nav_active(True)
        self._show_autosave_hint()
        self._start_sim_services_if_needed()
        if self._pcbs is not None:
            self._pcbs._schedule_table_refresh()
            self._pcbs.on_tab_shown()

    def _open_hardware_diag(self) -> None:
        if not self._integration_diag_mode:
            return
        if self._navigation is not None:
            self._navigation.show_page(PAGE_HARDWARE_DIAG)
        else:
            self._show_page(PAGE_HARDWARE_DIAG)

    def _schedule_connection_status_refresh(self) -> None:
        """USB/Bridge-Status in Fenix Connect + Serial Diag live nachziehen."""
        if getattr(self, "_panels_shutdown_done", False):
            return
        if self._connection_refresh_timer is None:
            from PySide6.QtCore import QTimer

            self._connection_refresh_timer = QTimer(self)
            self._connection_refresh_timer.setSingleShot(True)
            self._connection_refresh_timer.setInterval(250)
            self._connection_refresh_timer.timeout.connect(
                self._refresh_connection_status_ui
            )
        if not self._connection_refresh_timer.isActive():
            self._connection_refresh_timer.start()

    def _refresh_connection_status_ui(self) -> None:
        # processEvents() während goodbye/_power_off_hardware darf keinen
        # bereits geplanten Refresh mehr in sync_disconnects/probe_panel_identity
        # schicken — das hat access violations auf belegten/sterbenden COM-Ports
        # beim Schließen ausgelöst (crash_last.log 2026-07-13 21:06).
        if getattr(self, "_panels_shutdown_done", False):
            return
        if self._connection_refresh_busy:
            return
        self._connection_refresh_busy = True
        try:
            if getattr(self, "_panels_shutdown_done", False):
                return
            if self._pcb_manager is None:
                return
            from app.services.serial_devices import invalidate_comports_cache

            bridge_running = bool(
                self._fenix_bridge is not None and self._fenix_bridge.is_running
            )
            now = time.monotonic()
            if not bridge_running and (now - self._last_com_cache_invalidate_at) >= 1.0:
                invalidate_comports_cache()
                self._pcb_manager._ports_cache = None
                self._last_com_cache_invalidate_at = now
            if not bridge_running:
                self._pcb_manager.assign_missing_ports_from_last(emit=False)
                self._pcb_manager.sync_disconnects(emit=True)
            if self._pcbs is not None:
                # Entkoppelt vom UI-Thread: verhindert kurze Hänger bei großen Tabellen.
                self._pcbs._schedule_table_refresh()
            if self._serial_diag_tab is not None:
                self._serial_diag_tab._refresh_panels()
        finally:
            self._connection_refresh_busy = False

    def _append_live_log(self, message: str, level: str = "info") -> None:
        if self._live_log is None:
            return
        if not self._live_log_policy.allow(message, level):
            return
        self._live_log.append(message, level)

    def _ensure_lazy_page(self, index: int):
        host = self._lazy_hosts.get(index)
        if host is None:
            return self._pages.widget(index)
        return host.ensure_loaded()

    def _build_lazy_page(self, index: int):
        if index == 2:
            return QWidget()
        if index == 3:
            return QWidget()
        if index == 4:
            return QWidget()
        if index in {
            9,
            PAGE_HARDWARE_DIAG,
            PAGE_OHP_DIAG,
            PAGE_LVAR_EDITOR,
        }:
            # Lazy-Tabs aus dem Diagnose/System-Bereich benötigen _pcb_manager.
            # Bei sehr frühem Klick kann delayed init noch nicht durch sein.
            self._ensure_services_initialized()
            if self._pcb_manager is None:
                placeholder = QWidget(self._pages)
                layout = QVBoxLayout(placeholder)
                layout.setContentsMargins(20, 20, 20, 20)
                layout.addWidget(
                    QLabel("Services starten noch – bitte Reiter gleich erneut öffnen.")
                )
                layout.addStretch()
                return placeholder
        if index == 6:
            from app.ui.tabs.mcdu_hub_tab import McduHubTab

            self._mcdu_hub = McduHubTab(
                self._settings,
                self._fcu_device,
                mcdu_device=self._mcdu_device,
            )
            self._mcdu = self._mcdu_hub.mcdu
            self._autopilot = self._mcdu_hub.autopilot
            mcdu_bridge = getattr(self, "_mcdu_fenix_bridge", None)
            fcu_bridge = getattr(self, "_fcu_fenix_bridge", None)
            if mcdu_bridge is not None and self._mcdu is not None:
                mcdu_bridge.log_message.connect(
                    self._mcdu._log.append, Qt.ConnectionType.QueuedConnection
                )
            if fcu_bridge is not None and self._autopilot is not None:
                fcu_bridge.log_message.connect(
                    self._autopilot._log.append, Qt.ConnectionType.QueuedConnection
                )
            return self._mcdu_hub
        if index == 7:
            return QWidget()
        if index == 8:
            from app.ui.tabs.sound_settings_tab import SoundSettingsTab

            self._sound_tab = SoundSettingsTab(self._settings, parent=self._pages)
            return self._sound_tab
        if index == 9:
            from app.ui.tabs.serial_diag_tab import SerialDiagTab

            self._serial_diag_tab = SerialDiagTab(
                self._pcb_manager,
                bridge=self._fenix_bridge,
                parent=self._pages,
            )
            return self._serial_diag_tab
        if index == PAGE_HARDWARE_DIAG:
            from app.ui.tabs.hardware_diag_tab import HardwareDiagTab

            mappings = self._loaded.mappings if self._loaded is not None else {}
            self._hardware_diag_tab = HardwareDiagTab(
                self._pcb_manager,
                mappings=mappings,
                bridge_running_cb=lambda: (
                    bool(self._fenix_bridge.is_running)
                    if self._fenix_bridge is not None
                    else False
                ),
                bridge_stop_cb=lambda: (
                    self._fenix_bridge.stop()
                    if self._fenix_bridge is not None
                    else None
                ),
                parent=self._pages,
            )
            return self._hardware_diag_tab
        if index == PAGE_OHP_DIAG:
            from app.ui.tabs.ohp_diag_tab import OhpDiagTab

            mappings = self._loaded.mappings if self._loaded is not None else {}
            self._ohp_diag_tab = OhpDiagTab(
                self._pcb_manager,
                mappings=mappings,
                bridge_running_cb=lambda: (
                    bool(self._fenix_bridge.is_running)
                    if self._fenix_bridge is not None
                    else False
                ),
                bridge_stop_cb=lambda: (
                    self._fenix_bridge.stop()
                    if self._fenix_bridge is not None
                    else None
                ),
                parent=self._pages,
            )
            return self._ohp_diag_tab
        if index == PAGE_LVAR_EDITOR:
            from app.ui.tabs.lvar_editor import LvarEditorTab

            mappings = self._loaded.mappings if self._loaded is not None else {}
            self._lvar_editor_tab = LvarEditorTab(
                self._pcb_manager,
                mappings=mappings,
                bridge_running_cb=lambda: (
                    bool(self._fenix_bridge.is_running)
                    if self._fenix_bridge is not None
                    else False
                ),
                bridge_stop_cb=lambda: (
                    self._fenix_bridge.stop()
                    if self._fenix_bridge is not None
                    else None
                ),
                parent=self._pages,
            )
            return self._lvar_editor_tab
        if index == PAGE_ATC_COMMANDS:
            from app.ui.tabs.atc_commands_tab import AtcCommandsTab

            return AtcCommandsTab(parent=self._pages)
        raise ValueError(f"Unbekannter Lazy-Tab-Index: {index}")

    def _bridge_worker_running(self) -> bool:
        if self._fenix_bridge is None:
            return False
        return bool(self._fenix_bridge.is_running)

    def _start_sim_services_if_needed(self) -> None:
        if not getattr(self, '_services_initialized', False):
            return

        if getattr(self, '_panels_shutdown_done', False) or getattr(self, '_flash_only_mode', False):
            return

        sim_online = self._sim_session_connected()

        from app.services.wasm_interface_service import bootstrap_wasm_interface
        bootstrap_wasm_interface()

        # Lokale USB-/Autoconnect-Helfer immer aktiv halten (auch vor MSFS-Online),
        # damit Panels bereits erkannt werden und später sofort verbinden koennen.
        if getattr(self, '_usb_hotplug', None) is not None:
            self._usb_hotplug.start()

        if getattr(self, '_autoconnect', None) is not None and getattr(self, '_loaded', None):
            if self._loaded.mappings:
                self._autoconnect.set_mappings(self._loaded.mappings)

        # Solange MSFS/WASM noch offline ist, NICHT als "gestartet" markieren.
        # Sonst werden die Sim-Dienste beim späteren Online-Event nie mehr gestartet.
        if not sim_online:
            self._sim_services_started = False
            return

        if getattr(self, '_sim_services_started', False):
            return
        self._sim_services_started = True

        if sim_online and getattr(self, '_mcdu_autoconnect', None) is not None:
            self._mcdu_autoconnect.start()
            
        if sim_online and getattr(self, '_fcu_autoconnect', None) is not None:
            self._fcu_autoconnect.start()

        if sim_online and getattr(self, '_pcbs', None) is not None:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda: self._pcbs.connect_fenix_winwing(verbose=True))

    def _shutdown_tab_services(self) -> None:
        if getattr(self, "_mcdu_fenix_bridge", None) is not None:
            try:
                self._mcdu_fenix_bridge.stop()
            except Exception:
                pass
        if getattr(self, "_mcdu_autoconnect", None) is not None:
            try:
                self._mcdu_autoconnect.stop()
            except Exception:
                pass
        if self._hardware_diag_tab is not None:
            self._hardware_diag_tab.shutdown()
        if self._pcbs is not None:
            self._pcbs.shutdown()

    def _stop_status_timers(self) -> None:
        if hasattr(self, "_companion_timer"):
            self._companion_timer.stop()

    def _log_usb_port_warnings(self) -> None:
        from app.services.usb_port_diagnostics import collect_duplicate_usb_warnings

        for warning in collect_duplicate_usb_warnings(self._pcb_manager.boards):
            self._pcbs.append_log(warning.message, warning.severity)

    def _update_app_status(self) -> None:
        """Schedule a deferred status update (max 1× per 400 ms)."""
        if getattr(self, "_panels_shutdown_done", False):
            return
        if self._fenix_bridge is None or self._pcb_manager is None:
            return
        self._status_update_pending = True
        if self._status_update_timer is None:
            from PySide6.QtCore import QTimer as _QTimer

            self._status_update_timer = _QTimer(self)
            self._status_update_timer.setSingleShot(True)
            self._status_update_timer.setInterval(400)
            self._status_update_timer.timeout.connect(self._flush_app_status)
        if not self._status_update_timer.isActive():
            self._status_update_timer.start()

    def _flush_app_status(self) -> None:
        if not self._status_update_pending:
            return
        self._status_update_pending = False
        if getattr(self, "_panels_shutdown_done", False):
            return
        if self._fenix_bridge is None or self._pcb_manager is None:
            return
        try:
            from app.services.wasm_interface_service import WasmInterfaceService

            wasm = WasmInterfaceService.instance()
            sim_ok = wasm.is_connected
            sim_msg = "Verbunden (Fenix A320)" if sim_ok else "Warte auf MSFS..."

            self._app_state.set_sim(sim_ok, sim_msg)
            self._app_state.set_fenix(
                self._fenix_bridge.is_running,
                self._fenix_bridge.state.message,
            )
            connected = len(self._pcb_manager.connected_boards())
            total = len(self._pcb_manager.boards)
            self._app_state.set_panels(connected, total)
            warnings = collect_duplicate_usb_warnings(self._pcb_manager.boards)
            self._app_state.set_warning_count(len(warnings))
            self._update_nav_badges()
            self._refresh_header_connection_status()
        except Exception:
            pass

    def _update_nav_badges(self) -> None:
        if self._navigation is None:
            return
        if self._pcb_manager is None:
            return
        warnings = collect_duplicate_usb_warnings(self._pcb_manager.boards)  # fast, in-memory
        if warnings:
            self._navigation.set_page_warning(
                PAGE_SERIAL_DIAG,
                tr("nav.badge.duplicate_usb", count=len(warnings)),
            )
            self._status.showMessage(warnings[0].message, 8000)
        else:
            self._navigation.set_page_warning(PAGE_SERIAL_DIAG, None)
            self._navigation.set_page_warning(8, None)

        remote = self._settings.distributed_remote_modules
        conflict = any(
            b.module_name in remote and b.usb_connected
            for b in self._pcb_manager.boards
        )
        if conflict:
            self._navigation.set_page_warning(8, tr("nav.badge.remote_conflict"))
        elif not warnings:
            self._navigation.set_page_warning(8, None)

    def _refresh_header_connection_status(self) -> None:
        label = getattr(self, "_header_connection_status", None)
        if label is None:
            return
        if self._integration_diag_mode:
            label.setText("Welcome To Fenix")
            label.setObjectName("statusOk")
            label.style().unpolish(label)
            label.style().polish(label)
            return
        bridge_active = bool(self._fenix_bridge is not None and self._fenix_bridge.is_running)
        devices_online = False
        if self._pcb_manager is not None:
            try:
                devices_online = len(self._pcb_manager.connected_boards()) > 0
            except Exception:
                devices_online = False
        wasm_connected = False
        try:
            from app.services.wasm_interface_service import WasmInterfaceService

            wasm_connected = bool(WasmInterfaceService.instance().is_connected)
        except Exception:
            wasm_connected = False
        text = (
            f"{tr('header.status.fenix_connect')} | "
            f"{tr('header.status.devices')}: "
            f"{tr('header.status.active') if devices_online else tr('header.status.inactive')} | "
            f"WASM: {tr('header.status.connected') if wasm_connected else tr('header.status.disconnected')} | "
            f"MSFS: {tr('header.status.active') if wasm_connected else tr('header.status.inactive')} | "
            f"{tr('header.status.bridge')}: "
            f"{tr('header.status.active') if bridge_active else tr('header.status.stopped')}"
        )
        label.setText(text)
        if bridge_active and wasm_connected:
            label.setObjectName("statusOk")
        elif bridge_active or wasm_connected:
            label.setObjectName("statusWarn")
        else:
            label.setObjectName("statusError")
        label.style().unpolish(label)
        label.style().polish(label)

    def _emergency_shutdown(self) -> None:
        self._panels_shutdown_done = False
        self._lifecycle.emergency_shutdown()
        self._panels_shutdown_done = self._lifecycle.panels_shutdown_done

    def _start_port_scan(self) -> None:
        debug_log("PORT_SCAN_START", "Starting port scan")
        if self._pcb_manager is None:
            debug_log("PORT_SCAN_ERROR", "PcbManager is None, skipping")
            return
        if self._pcb_manager.is_scanning:
            debug_log("PORT_SCAN_SKIP", "PcbManager is already scanning, skipping")
            return
            
        from app.services.serial_devices import clear_live_port_registry

        if not self._bridge_worker_running():
            debug_log("PORT_SCAN_CLEAR", "Clearing live port registry")
            clear_live_port_registry()
            
        self._status.showMessage(tr("status.scanning"))
        debug_log("PORT_SCAN_INVALIDATE", "Invalidating probe cache")
        self._pcb_manager.invalidate_probe_cache()
        
        debug_log("PORT_SCAN_REQUEST", "Requesting refresh")
        self._pcb_manager.request_refresh(
            auto_identify=True,
            phased=True,
            bridge_running=self._bridge_worker_running(),
        )
        debug_log("PORT_SCAN_COMPLETE", "Port scan requested")

    def _on_pcb_topology_changed(self) -> None:
        """USB-Topologie geändert — UI + schneller Auto-Reconnect im Live-Betrieb."""
        if self._pcbs is not None:
            self._pcbs._schedule_table_refresh()
            try:
                self._pcbs.connect_fenix_winwing(verbose=False)
            except Exception:
                pass
        if (
            self._autoconnect is not None
            and not self._panels_shutdown_done
            and self._sim_session_connected()
        ):
            try:
                # Hotplug sofort aufnehmen (ohne App-Neustart).
                self._autoconnect.request_connect()
                QTimer.singleShot(800, self._autoconnect.request_connect)
            except Exception:
                pass
        if self._pcb_manager is not None:
            try:
                self._pcb_manager.set_msfs_active(self._sim_session_connected())
            except Exception:
                pass
        self._schedule_connection_status_refresh()

    def _on_startup_scan_finished(self) -> None:
        if self._startup_scan_done:
            if self._pcbs is not None:
                self._pcbs._schedule_table_refresh()
            self._update_nav_badges()
            return
        self._startup_scan_done = True
        if getattr(self, "_autoconnect", None) is not None:
            self._autoconnect.mark_initial_scan_done()
        if self._pcb_manager is not None:
            self._pcb_manager.assign_missing_ports_from_last(emit=False)
            connected = len(self._pcb_manager.connected_boards())
        else:
            connected = 0
        if connected:
            self._status.showMessage(tr("status.panels_found", count=connected))
        else:
            self._refresh_idle_status(fallback=tr("status.no_panels"))
        if self._pcbs is not None:
            self._pcbs._schedule_table_refresh()
        self._log_usb_port_warnings()
        self._update_nav_badges()
    def shutdown_panels(self) -> None:
        #region debug-point D:shutdown-panels
        try:
            debug_event(
                "ui.window.shutdown_panels",
                current_index=int(self._pages.currentIndex()),
                visible=bool(self.isVisible()),
                minimized=bool(self.isMinimized()),
                stack="".join(traceback.format_stack(limit=10)),
            )
        except Exception:
            pass
        #endregion
        if self._panels_shutdown_done:
            return
        self._lifecycle.shutdown_panels()
        self._panels_shutdown_done = self._lifecycle.panels_shutdown_done
        #region debug-point D:shutdown-panels-exit
        try:
            debug_event(
                "ui.window.shutdown_panels.exit",
                panels_shutdown_done=bool(self._panels_shutdown_done),
            )
        except Exception:
            pass
        #endregion

    def closeEvent(self, event) -> None:
        if getattr(self, "_panels_shutdown_done", False):
            self._shutdown_thread_guards()
            self._ensure_hardware_powered_off()
            event.accept()
            return

        try:
            self._stop_status_timers()
            if getattr(self, "_lifecycle", None) is not None:
                self._goodbye_sequence(goodbye_secs=0)
            elif getattr(self, "_fenix_bridge", None) is not None:
                self._stop_all_bridges()
                if self._pcb_manager is not None:
                    self._pcb_manager.flush_pending_save()
                self._shutdown_tab_services()
                self._panels_shutdown_done = True
            else:
                self._panels_shutdown_done = True
        except Exception as exc:
            print(f"Shutdown-Fehler: {exc}")
            traceback.print_exc()
            self._panels_shutdown_done = True
        finally:
            try:
                if self._door_display_udp is not None:
                    self._door_display_udp.stop()
                    self._door_display_udp = None
            except Exception:
                pass
            self._shutdown_thread_guards()
            self._ensure_hardware_powered_off()
        event.accept()

    def _on_application_quit(self) -> None:
        """Fallback — MCDU/FCU aus wenn closeEvent zu früh endet."""
        try:
            if (
                not getattr(self, "_panels_shutdown_done", False)
                and getattr(self, "_fenix_bridge", None) is not None
            ):
                self._stop_all_bridges()
                self._panels_shutdown_done = True
        except Exception:
            pass
        try:
            self._shutdown_thread_guards()
        except Exception:
            pass
        self._ensure_hardware_powered_off()

    def _shutdown_thread_guards(self) -> None:
        """Stoppt verbleibende Background-Threads/Timer robust beim Exit."""
        try:
            if getattr(self, "_usb_hotplug", None) is not None:
                self._usb_hotplug.stop()
        except Exception:
            pass
        try:
            if getattr(self, "_autoconnect", None) is not None:
                self._autoconnect.stop()
        except Exception:
            pass
        try:
            if getattr(self, "_mcdu_autoconnect", None) is not None:
                self._mcdu_autoconnect.stop()
        except Exception:
            pass
        try:
            if getattr(self, "_fcu_autoconnect", None) is not None:
                self._fcu_autoconnect.stop()
        except Exception:
            pass
        try:
            if getattr(self, "_pcb_manager", None) is not None:
                self._pcb_manager.cancel_pending_refresh()
                self._pcb_manager.wait_until_idle(timeout=2.5)
        except Exception:
            pass
        try:
            QApplication.processEvents()
        except Exception:
            pass

    def _ensure_hardware_powered_off(self) -> None:
        if getattr(self, "_hardware_powered_off", False):
            return
        try:
            self._power_off_hardware()
        finally:
            self._hardware_powered_off = True

    def emergency_port_cleanup(self) -> None:
        """Notfall-Cleanup aller COM-Ports."""
        _log = logging.getLogger(__name__)
        try:
            from app.services.serial_devices import force_release_all_ports

            force_release_all_ports()
            if self._pcb_manager is not None:
                self._pcb_manager.clear_ports_cache()
                self._pcb_manager.invalidate_probe_cache()
                self._pcb_manager._ports_cache = None
            _log.info("Emergency port cleanup completed")
        except Exception as exc:
            _log.error("Emergency port cleanup failed: %s", exc)

    def _goodbye_sequence(self, goodbye_secs: int = 30) -> None:
        try:
            debug_event(
                "ui.window.goodbye_sequence.enter",
                goodbye_secs=int(goodbye_secs),
                panels_shutdown_done=bool(self._panels_shutdown_done),
                current_index=int(self._pages.currentIndex()),
                visible=bool(self.isVisible()),
                stack="".join(traceback.format_stack(limit=10)),
            )
        except Exception:
            pass
        
        if self._panels_shutdown_done:
            return
        
        # Null-Check für _lifecycle (Fix für Race Condition)
        if self._lifecycle is None:
            self._ensure_services_initialized()
            
            # Verifikation nach Initialisierung
            if self._lifecycle is None:
                return
        
        debug_event("ui.window.goodbye_sequence", goodbye_secs=int(goodbye_secs))
        self._lifecycle.goodbye_sequence(goodbye_secs)
        self._panels_shutdown_done = self._lifecycle.panels_shutdown_done
        try:
            debug_event(
                "ui.window.goodbye_sequence.exit",
                panels_shutdown_done=bool(self._panels_shutdown_done),
            )
        except Exception:
            pass

    def _sim_session_connected(self) -> bool:
        from app.services.wasm_interface_service import WasmInterfaceService
        return WasmInterfaceService.instance().is_connected

    def _enter_msfs_offline_mode(self) -> None:
        self._cancel_msfs_offline_mode_enter()
        if self._msfs_offline_mode:
            return
        self._msfs_offline_mode = True
        self._append_live_log(
            "MSFS/WASM offline — Fenix Connect wird pausiert.",
            "warn",
        )
        try:
            if self._autoconnect is not None:
                self._autoconnect.pause()
        except Exception:
            pass
        try:
            if self._mcdu_autoconnect is not None:
                self._mcdu_autoconnect.stop()
        except Exception:
            pass
        try:
            if self._fcu_autoconnect is not None:
                self._fcu_autoconnect.stop()
        except Exception:
            pass
        try:
            if self._fenix_bridge is not None and self._fenix_bridge.is_running:
                self._fenix_bridge.stop()
        except Exception:
            pass
        if self._pcb_manager is not None:
            try:
                self._pcb_manager.set_msfs_active(False)
            except Exception:
                pass

    def _leave_msfs_offline_mode(self) -> None:
        self._cancel_msfs_offline_mode_enter()
        if not self._msfs_offline_mode:
            return
        self._msfs_offline_mode = False
        self._append_live_log(
            "MSFS/WASM wieder online — Verbindungen werden neu gestartet.",
            "ok",
        )
        try:
            if self._mcdu_autoconnect is not None:
                self._mcdu_autoconnect.start()
        except Exception:
            pass
        try:
            if self._fcu_autoconnect is not None:
                self._fcu_autoconnect.start()
        except Exception:
            pass
        try:
            if self._autoconnect is not None:
                self._autoconnect.resume()
                self._autoconnect.request_connect()
        except Exception:
            pass

    def _schedule_msfs_offline_mode_enter(self) -> None:
        if self._msfs_offline_debounce_timer is None:
            self._msfs_offline_debounce_timer = QTimer(self)
            self._msfs_offline_debounce_timer.setSingleShot(True)
            self._msfs_offline_debounce_timer.setInterval(3000)
            self._msfs_offline_debounce_timer.timeout.connect(
                self._enter_msfs_offline_mode
            )
        self._msfs_offline_debounce_timer.start()

    def _cancel_msfs_offline_mode_enter(self) -> None:
        timer = self._msfs_offline_debounce_timer
        if timer is not None and timer.isActive():
            timer.stop()

    def _boards_for_panel_shutdown(self) -> list:
        manager = getattr(self, "_pcb_manager", None)
        if manager is None:
            return []
        boards = []
        for board in manager.boards:
            if board.usb_connected or board.serial_port or board.last_serial_port:
                boards.append(board)
        return boards

    def _stop_all_bridges(self) -> None:
        debug_log("STOP_ALL_BRIDGES_START", "Starting to stop all bridges")
        
        # Debug: Bridge-Status vor Stop (Hypothese 4)
        debug_log("BRIDGE_STATUS_BEFORE_STOP", "Bridge status before stopping", {
            "companion_timer_exists": hasattr(self, "_companion_timer"),
            "pcbs_exists": hasattr(self, "_pcbs"),
            "pcb_manager_exists": self._pcb_manager is not None,
            "mcdu_autoconnect_exists": self._mcdu_autoconnect is not None,
            "fcu_autoconnect_exists": self._fcu_autoconnect is not None,
            "mcdu_fenix_bridge_exists": self._mcdu_fenix_bridge is not None,
            "fcu_fenix_bridge_exists": self._fcu_fenix_bridge is not None,
            "fenix_bridge_exists": self._fenix_bridge is not None,
            "fenix_bridge_running": self._fenix_bridge.is_running if self._fenix_bridge is not None else False,
            "sim_session_exists": getattr(self, "_sim_session", None) is not None
        })
        
        if hasattr(self, "_companion_timer"):
            debug_log("COMPANION_TIMER_STOP", "Stopping companion timer")
            self._companion_timer.stop()
            debug_log("COMPANION_TIMER_STOPPED", "Companion timer stopped")
        
        if hasattr(self, "_pcbs"):
            debug_log("PCBS_TAB_HIDDEN", "Calling pcbs.on_tab_hidden()")
            self._pcbs.on_tab_hidden()
            debug_log("PCBS_TAB_HIDDEN_COMPLETE", "pcbs.on_tab_hidden() completed")
        
        if self._pcb_manager is not None:
            debug_log("PCB_MANAGER_FLUSH", "Flushing PCB manager pending save")
            self._pcb_manager.flush_pending_save()
            debug_log("PCB_MANAGER_FLUSHED", "PCB manager flushed")
        
        if self._usb_hotplug is not None:
            debug_log("USB_HOTPLUG_STOP", "Stopping USB Hotplug Coordinator")
            self._usb_hotplug.stop()
            debug_log("USB_HOTPLUG_STOPPED", "USB Hotplug Coordinator stopped")
        
        if self._mcdu_autoconnect is not None:
            debug_log("MCDU_AUTOCONNECT_STOP", "Stopping MCDU autoconnect")
            self._mcdu_autoconnect.stop()
            debug_log("MCDU_AUTOCONNECT_STOPPED", "MCDU autoconnect stopped")
        
        if self._fcu_autoconnect is not None:
            debug_log("FCU_AUTOCONNECT_STOP", "Stopping FCU autoconnect")
            self._fcu_autoconnect.stop()
            debug_log("FCU_AUTOCONNECT_STOPPED", "FCU autoconnect stopped")

        if self._autoconnect is not None:
            self._autoconnect.stop()

        if getattr(self, "_swr_service", None) is not None:
            try:
                self._swr_service.shutdown()
            except Exception:
                pass

        if self._mcdu_fenix_bridge is not None:
            debug_log("MCDU_FENIX_BRIDGE_STOP", "Stopping MCDU Fenix bridge")
            self._mcdu_fenix_bridge.stop()
            debug_log("MCDU_FENIX_BRIDGE_STOPPED", "MCDU Fenix bridge stopped")
        
        if self._fcu_fenix_bridge is not None:
            debug_log("FCU_FENIX_BRIDGE_STOP", "Stopping FCU Fenix bridge")
            self._fcu_fenix_bridge.stop()
            debug_log("FCU_FENIX_BRIDGE_STOPPED", "FCU Fenix bridge stopped")
        
        if self._fenix_bridge is not None and self._pcb_manager is not None:
            debug_log("FENIX_BRIDGE_STOP", "Stopping Fenix bridge (panels off)")
            # Power-Off läuft über offene Worker-COM in release_serial_ports.
            # Kein COM-Reopen danach — das war das USB-„Doing“ und ließ Panels tot.
            self._fenix_bridge.shutdown(
                blocking=True,
                skip_serial_shutdown=True,
            )
            debug_log("FENIX_BRIDGE_STOPPED", "Fenix bridge stopped")
        elif self._fenix_bridge is not None and self._bridge_worker_running():
            debug_log("FENIX_BRIDGE_STOP", "Stopping Fenix bridge (fast)")
            self._fenix_bridge.shutdown(
                blocking=True,
                skip_serial_shutdown=True,
            )
            debug_log("FENIX_BRIDGE_STOPPED", "Fenix bridge stopped")

        debug_log("BRIDGE_WAIT_START", "Waiting for bridges to become idle")
        deadline = time.monotonic() + 4.0
        wait_iterations = 0
        while time.monotonic() < deadline:
            QApplication.processEvents()
            
            # Debug: Bridge-Status während Wartezeit
            bridges_idle = True
            bridge_status = {}
            
            if self._mcdu_fenix_bridge is not None:
                mcdu_running = self._mcdu_fenix_bridge.is_running
                bridges_idle = bridges_idle and not mcdu_running
                bridge_status["mcdu_fenix_bridge_running"] = mcdu_running
            
            if self._fcu_fenix_bridge is not None:
                fcu_running = self._fcu_fenix_bridge.is_running
                bridges_idle = bridges_idle and not fcu_running
                bridge_status["fcu_fenix_bridge_running"] = fcu_running
            
            if self._fenix_bridge is not None:
                fenix_running = self._bridge_worker_running()
                bridges_idle = bridges_idle and not fenix_running
                bridge_status["fenix_bridge_running"] = fenix_running
            
            if wait_iterations % 20 == 0:  # Alle 1 Sekunde loggen
                debug_log("BRIDGE_WAIT_STATUS", f"Bridge wait status - iteration {wait_iterations}", bridge_status)
            
            if bridges_idle:
                debug_log("BRIDGES_IDLE", "All bridges are idle", {"wait_iterations": wait_iterations})
                break
            
            time.sleep(0.05)
            wait_iterations += 1
        
        if not bridges_idle:
            debug_log("BRIDGE_WAIT_TIMEOUT", "Timeout waiting for bridges to become idle", {
                "wait_iterations": wait_iterations,
                "time_elapsed": time.monotonic() - (deadline - 8.0)
            })

        debug_log("SIM_SESSION_CLEANUP", "Cleaning up sim session")
        try:
            session = getattr(self, "_sim_session", None)
            if session is not None:
                debug_log("SIM_SESSION_DISCONNECT", "Disconnecting sim session signals")
                session.state_changed.disconnect(self._on_sim_session_state)
                debug_log("SIM_SESSION_STOP", "Stopping sim session")
                session.stop()
                debug_log("SIM_SESSION_STOPPED", "Sim session stopped")
        except Exception as e:
            debug_log("SIM_SESSION_CLEANUP_ERROR", f"Error cleaning up sim session: {e}", {
                "error": str(e),
                "error_type": type(e).__name__
            })

        debug_log("WASM_INTERFACE_SHUTDOWN", "Shutting down WASM interface")
        try:
            from app.services.wasm_interface_service import shutdown_wasm_interface
            shutdown_wasm_interface()
            debug_log("WASM_INTERFACE_SHUTDOWN_COMPLETE", "WASM interface shutdown completed")
        except Exception as e:
            debug_log("WASM_INTERFACE_SHUTDOWN_ERROR", f"Error shutting down WASM interface: {e}", {
                "error": str(e),
                "error_type": type(e).__name__
            })

        # Letzter Schutz: COM-Owner/Caches freigeben, damit Re-Start sauber klappt.
        try:
            self.emergency_port_cleanup()
        except Exception:
            pass
        
        debug_log("STOP_ALL_BRIDGES_COMPLETE", "All bridges stopped successfully")

    def _power_off_hardware(self) -> None:
        """MCDU/FCU abschalten — Bridge stoppen, dann Backlight aus."""
        _log = logging.getLogger(__name__)

        if getattr(self, "_mcdu_autoconnect", None) is not None:
            try:
                self._mcdu_autoconnect.stop()
            except Exception:
                pass
        if getattr(self, "_fcu_autoconnect", None) is not None:
            try:
                self._fcu_autoconnect.stop()
            except Exception:
                pass

        mcdu_bridge = getattr(self, "_mcdu_fenix_bridge", None)
        if mcdu_bridge is not None:
            try:
                mcdu_bridge.stop()
            except Exception as exc:
                _log.warning("MCDU-Bridge Stop: %s", exc)

        fcu_bridge = getattr(self, "_fcu_fenix_bridge", None)
        if fcu_bridge is not None:
            try:
                fcu_bridge.stop()
            except Exception:
                pass

        QApplication.processEvents()

        mcdu = getattr(self, "_mcdu_device", None)
        if mcdu is not None and mcdu.has_live_session:
            try:
                mcdu.shutdown(force=True)
                _log.info("MCDU Hardware ausgeschaltet")
            except Exception as exc:
                _log.warning("MCDU power_off fehlgeschlagen: %s", exc)

        fcu = getattr(self, "_fcu_device", None)
        if fcu is not None and fcu.is_connected:
            try:
                fcu.shutdown()
            except Exception:
                pass

        QApplication.processEvents()
        time.sleep(0.2)

        # Native Crash Guard:
        # Kein _shutdown_boards_direct im Exit-Pfad (Serial open/write race).

    def _show_goodbye_hardware(self, secs: int) -> None:
        """GOODBYE auf MCDU/FCU anzeigen, optional warten, dann abschalten."""
        from app.models.mcdu import COLOR_CYAN
        from app.services.mcdu_splash import build_splash_frame

        mcdu_ctrl = getattr(self._mcdu_device, "controller", None)
        if mcdu_ctrl is not None:
            try:
                goodbye_frame = build_splash_frame(
                    ["", "   AUF WIEDERSEHEN", "", "     G O O D B Y E", "", "  FENIX A320 - SWISS"],
                    color=COLOR_CYAN,
                )
                mcdu_ctrl.update_screen(goodbye_frame, force=True)
            except Exception:
                pass

        fcu_ctrl = getattr(self._fcu_device, "controller", None)
        if fcu_ctrl is not None:
            try:
                fcu_ctrl.set_fcu_lcd("BYE", "BYE", " BYE ", " BYE ")
                if fcu_ctrl.profile.has_efis_l:
                    fcu_ctrl.set_efis_lcd("L", "BYE ")
                if fcu_ctrl.profile.has_efis_r:
                    fcu_ctrl.set_efis_lcd("R", "BYE ")
            except Exception:
                pass

        QApplication.processEvents()
        time.sleep(0.2)

        if secs <= 0:
            return

        loop = QEventLoop()
        remaining = [secs]
        timer = QTimer()

        def _tick() -> None:
            remaining[0] -= 1
            self._status.showMessage(f"GOODBYE — Hardware fährt herunter in {remaining[0]}s…")
            QApplication.processEvents()
            if remaining[0] <= 0:
                timer.stop()
                loop.quit()

        timer.timeout.connect(_tick)
        timer.start(1000)
        self._status.showMessage(f"GOODBYE — Hardware fährt herunter in {secs}s…")
        loop.exec()

    def _apply_loaded_config(self) -> None:
        debug_log("APPLY_CONFIG_START", "Applying loaded configuration")
        if self._pcb_manager is None:
            debug_log("APPLY_CONFIG_ERROR", "PcbManager is None, skipping")
            return
            
        hardware_count = len(self._loaded.hardware) if hasattr(self._loaded, 'hardware') else 0
        debug_log("APPLY_CONFIG_HARDWARE", f"Registering {hardware_count} hardware items")
        
        for hardware in self._loaded.hardware:
            self._pcb_manager.register_from_hardware(hardware)

        if self._loaded.mappings:
            mapping_count = len(self._loaded.mappings)
            debug_log("APPLY_CONFIG_MAPPINGS", f"Setting {mapping_count} mappings")
            if hasattr(self, '_pcbs') and self._pcbs is not None:
                self._pcbs.set_mappings(self._loaded.mappings)
            else:
                debug_log("APPLY_CONFIG_MAPPINGS", "PcbsTab is None, mappings will be set later")
            if getattr(self, "_autoconnect", None) is not None:
                self._autoconnect.set_mappings(self._loaded.mappings)
        else:
            debug_log("APPLY_CONFIG_MAPPINGS", "No mappings to set")
            
        debug_log("APPLY_CONFIG_COMPLETE", "Configuration applied successfully")

    def _default_mcdu_splash(self) -> tuple[list[str], int]:
        return self._settings.mcdu_splash_lines, self._settings.mcdu_splash_color

    def _on_mcdu_bridge_state(self, state) -> None:
        ok = state.display_connected or state.graphql_connected
        if self._mcdu is not None:
            self._mcdu.set_fenix_bridge_status(state.message, ok=ok)
        if self._pcbs is not None:
            self._pcbs.update_mcdu_state(state)
        if state.running and (self._fenix_bridge is None or not self._fenix_bridge.is_running):
            if state.display_connected and state.graphql_connected:
                self._status.showMessage(f"Fenix Connect MCDU aktiv — {state.message}")
            else:
                self._status.showMessage(f"Fenix Connect MCDU — {state.message}")

    def _on_fcu_bridge_state(self, state) -> None:
        if self._pcbs is not None:
            self._pcbs.update_fcu_state(state)
        if state.running and (self._fenix_bridge is None or not self._fenix_bridge.is_running):
            if state.display_connected or state.graphql_connected:
                self._status.showMessage(f"Fenix Connect FCU aktiv — {state.message}")
            else:
                self._status.showMessage(f"Fenix Connect FCU — {state.message}")

    def _on_bridge_state(self, state) -> None:
        #region debug-point B:main-bridge-state
        debug_event(
            "ui.main.bridge_state.enter",
            panels_shutdown_done=bool(self._panels_shutdown_done),
            running=bool(state.running),
            msfs_connected=bool(state.msfs_connected),
            message=str(state.message),
        )
        debug_log("BRIDGE_STATE_CALLED", f"Bridge state changed: running={state.running}, msfs_connected={state.msfs_connected}")

        # Auto-Close deaktiviert: bei kurzen WASM/MSFS-Flaps führte das zu
        # unerwartetem Schließen der Main direkt nach dem Start.
        prev_msfs = getattr(self, "_prev_msfs_connected", None)
        msg_lower = (getattr(state, "message", "") or "").lower()
        manual_stop = "gestoppt" in msg_lower
        if (
            prev_msfs is True
            and not state.msfs_connected
            and not state.running
            and not manual_stop
            and getattr(self._settings, "auto_close_on_msfs_exit", True)
            and False
        ):
            from PySide6.QtCore import QTimer
            QTimer.singleShot(3000, self.close)
        self._prev_msfs_connected = bool(state.msfs_connected)

        try:
            if self._panels_shutdown_done:
                debug_log("BRIDGE_STATE_SKIP", "Panels shutdown done, skipping")
                return
            
            # Null-Checks für kritische Services
            if self._fenix_bridge is None:
                debug_log("BRIDGE_STATE_ERROR", "FenixBridge is None, skipping")
                return
            
            if self._pcb_manager is None:
                debug_log("BRIDGE_STATE_ERROR", "PcbManager is None, skipping")
                return
            
            self._write_companion_status(state)
            self._update_app_status()  # debounced — max 1× / 400 ms
            level = "ok" if state.running else "warn"
            msg_lower = state.message.lower()
            if "fehl" in msg_lower or "error" in msg_lower or "krit" in msg_lower:
                level = "error"
            detail = f"Bridge: {state.message}"
            if state.running:
                detail += f" (MSFS={'ja' if state.msfs_connected else 'nein'})"
            self._append_live_log(detail, level)
            
            from app.services.wasm_interface_service import WasmInterfaceService
            wasm_ok = WasmInterfaceService.instance().is_connected
            
            if state.running or wasm_ok:
                debug_log("BRIDGE_STATE_ACTIVE", "Bridge active")
                if self._bridge_worker_running() and self._usb_hotplug is not None:
                    self._usb_hotplug.stop()

                if self._pcb_manager and (state.running or wasm_ok):
                    self._pcb_manager.set_msfs_active(True)
                    
                self._status.showMessage(tr("status.fenix_active", message=state.message))
            else:
                debug_log("BRIDGE_STATE_IDLE", "Bridge idle")
                if self._autoconnect_started and not self._panels_shutdown_done:
                    if self._usb_hotplug is not None:
                        self._usb_hotplug.start()
                self._refresh_idle_status()
                if self._startup_scan_done and self._pcb_manager is not None and not self._pcb_manager.is_scanning:
                    debug_log("BRIDGE_STATE_SCAN", "Scheduling port scan")
                    QTimer.singleShot(500, self._start_port_scan)
        except Exception as exc:
            # Vorher wurde die Exception hier komplett verschluckt (bare
            # "except ... pass") -- bei den in dieser Session untersuchten
            # Bridge-Haengern/Abstuerzen war _on_bridge_state() ein zentraler
            # Verdaechtiger; ohne Logging waere ein hier auftretender Fehler
            # nie sichtbar gewesen.
            debug_log("BRIDGE_STATE_EXCEPTION", f"_on_bridge_state Fehler: {exc!r}")
        #endregion

    def _refresh_idle_status(self, *, fallback: str | None = None) -> None:
        if self._fenix_bridge is not None and self._fenix_bridge.is_running:
            return
        session = self._sim_session
        if session is not None and session.is_connected:
            self._status.showMessage(
                tr("status.sim_connected", message=session.message)
            )
        elif self._startup_scan_done:
            self._status.showMessage(fallback or tr("status.fenix_waiting"))
        elif fallback:
            self._status.showMessage(fallback)

    def _build_header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("appHeader")

        self._logo_label = QLabel()
        self._logo_label.setObjectName("appLogo")
        self._logo_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        logo_path = Path(__file__).resolve().parent / "assets" / "logo.png"
        logo_height = 56
        if logo_path.exists():
            pixmap = QPixmap(str(logo_path))
            if not pixmap.isNull():
                scaled = pixmap.scaledToHeight(
                    logo_height,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._logo_label.setPixmap(scaled)
                self._logo_label.setFixedSize(scaled.size())

        self._header_title_label = QLabel()
        self._header_title_label.setObjectName("appTitle")
        self._header_subtitle_label = QLabel()
        self._header_subtitle_label.setObjectName("appSubtitle")
        self._header_connection_status = QLabel()
        self._header_connection_status.setObjectName("statusWarn")
        self._header_connection_status.setAlignment(
            Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
        )
        self._header_connection_status.setMinimumWidth(420)
        self._header_auto_start_msfs = QCheckBox()
        self._header_auto_start_msfs.setChecked(bool(self._settings.main_auto_start_on_msfs))
        self._header_auto_start_msfs.toggled.connect(self._on_header_auto_start_msfs_toggled)

        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(2)
        title_box.addWidget(self._header_title_label)
        title_box.addWidget(self._header_auto_start_msfs)

        layout = QHBoxLayout(header)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)
        layout.addWidget(self._logo_label, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addLayout(title_box)
        layout.addWidget(self._header_connection_status, stretch=1)
        layout.addStretch()
        return header

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(240)

        self._title_label = QLabel()
        self._title_label.setObjectName("appTitle")

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(16, 20, 16, 20)
        layout.setSpacing(8)
        layout.addWidget(self._title_label)
        layout.addSpacing(18)

        self._navigation = NavigationController(
            self._settings,
            layout,
            on_navigate=self._show_page,
            parent=self,
        )
        self._navigation.build(sidebar)
        allowed = self._allowed_nav_pages()
        if allowed is not None:
            buttons = getattr(self._navigation, "_buttons", {})
            badges = getattr(self._navigation, "_badges", {})
            for page_index, button in list(buttons.items()):
                visible = page_index in allowed
                row = button.parentWidget()
                if row is not None:
                    row.setVisible(visible)
                button.setEnabled(visible)
            for page_index, badge in list(badges.items()):
                badge.setVisible(page_index in allowed and badge.isVisible())
        self._nav_buttons = self._navigation.buttons

        layout.addStretch()
        
        return sidebar

    def _build_simple_navbar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("simpleNavBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        allowed = self._allowed_nav_pages()
        for entry in NAV_ENTRIES:
            if allowed is not None and entry.page_index not in allowed:
                continue
            button = QPushButton()
            button.setObjectName("navButton")
            button.setProperty(
                "active",
                entry.page_index == (PAGE_OHP_DIAG if self._integration_diag_mode else PAGE_VERBINDUNG),
            )
            button.setEnabled(False)
            button.clicked.connect(
                lambda _checked=False, idx=entry.page_index: self._on_simple_nav(idx)
            )
            self._simple_nav_buttons[entry.page_index] = button
            layout.addWidget(button)
        layout.addStretch()
        return bar

    def _build_welcome_placeholder(self) -> QWidget:
        placeholder = QWidget()
        layout = QVBoxLayout(placeholder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addStretch()
        label = QLabel("Welcome To Fenix A320")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet("font-size: 22px; font-weight: 700; color: #d7e7f5;")
        layout.addWidget(label)
        layout.addStretch()
        return placeholder

    def _unlock_simple_navigation(self) -> None:
        self._simple_nav_locked = False
        for button in self._simple_nav_buttons.values():
            button.setEnabled(True)
        debug_event("ui.navigation.unlocked", delay_ms=0)

    def _unlock_navigation_immediately(self) -> None:
        """Navigation sofort freischalten - kein Warten auf Bridge."""
        self._simple_nav_locked = False
        for button in self._simple_nav_buttons.values():
            button.setEnabled(True)
        if self._navigation is not None:
            self._navigation._set_navigation_enabled(True)
            self._navigation._nav_locked = False
        self._ui_ready = True
        debug_event("ui.navigation.unlocked_immediate", reason="ui_ready")

    def _apply_home_nav_active(self, active: bool) -> None:
        button = getattr(self, "_home_nav_button", None)
        if button is None:
            return
        button.setProperty("active", active)
        button.style().unpolish(button)
        button.style().polish(button)

    def _on_simple_nav(self, index: int) -> None:
        if self._simple_nav_locked:
            return
        self._show_page(index)

    def _apply_simple_nav_active(self, index: int) -> None:
        if not self._simple_nav_buttons:
            return
        if index in self._simple_nav_buttons:
            self._settings.set_last_nav_index(index)
        for page_index, button in self._simple_nav_buttons.items():
            is_active = page_index == index
            button.setProperty("active", is_active)
            button.style().unpolish(button)
            button.style().polish(button)


    def _build_menu_bar(self) -> None:
        menu_bar = self.menuBar()

        settings_menu = menu_bar.addMenu("")
        settings_action = QAction(self)
        settings_action.triggered.connect(self._open_settings)
        settings_menu.addAction(settings_action)
        self._menu_actions["menu.settings.open"] = settings_action
        self._menu_actions["menu.settings"] = settings_menu.menuAction()

        help_menu = menu_bar.addMenu("")
        check_updates_action = QAction(self)
        check_updates_action.triggered.connect(self._check_updates_now)
        help_menu.addAction(check_updates_action)
        self._menu_actions["menu.help.check_updates"] = check_updates_action
        about_action = QAction(self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)
        self._menu_actions["menu.help.about"] = about_action
        email_action = QAction(self)
        email_action.triggered.connect(self._open_support_email)
        help_menu.addAction(email_action)
        self._menu_actions["menu.help.email"] = email_action
        website_action = QAction(self)
        website_action.triggered.connect(self._open_support_website)
        help_menu.addAction(website_action)
        self._menu_actions["menu.help.website"] = website_action
        self._menu_actions["menu.help"] = help_menu.menuAction()

    def _open_support_email(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl("mailto:info@a320-shop.ch"))

    def _open_support_website(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl("https://a320-shop.ch"))

    def _open_settings(self) -> None:
        try:
            dialog = SettingsDialog(self._settings, parent=self)
            dialog.exec()
        except Exception as exc:
            QMessageBox.critical(
                self,
                tr("settings.title"),
                f"{tr('settings.title')}: {exc}",
            )

    def _show_about(self) -> None:
        from app.services.app_version import app_version

        QMessageBox.about(
            self,
            tr("about.title"),
            tr("about.text") + f"\n\n{tr('update.about.version', version=app_version())}",
        )

    def _maybe_auto_update_check(self) -> None:
        if self._flash_only_mode or self._integration_diag_mode:
            return
        from app.services.app_updater import check_for_updates, is_ignored, should_auto_check

        if not should_auto_check(self._settings):
            return

        def _worker() -> None:
            try:
                info = check_for_updates(self._settings)
            except Exception:
                return
            self._update_check_done.emit(info)

        threading.Thread(target=_worker, daemon=True, name="skypanel-update-check").start()

    def _on_update_check_result(self, info: object) -> None:
        from app.services.app_updater import UpdateInfo, is_ignored
        from app.ui.update_dialog import UpdateDialog

        if not isinstance(info, UpdateInfo):
            return
        if info.offline or not info.available or is_ignored(self._settings, info):
            return
        dlg = UpdateDialog(self._settings, info, self)
        dlg.exec()

    def _check_updates_now(self) -> None:
        from app.services.app_updater import UpdateInfo, check_for_updates

        self._status.showMessage(tr("update.status.checking"))
        try:
            info = check_for_updates(self._settings)
        except Exception as exc:
            QMessageBox.warning(
                self,
                tr("update.check.title"),
                tr("update.status.error", err=str(exc)),
            )
            return
        if info.offline:
            QMessageBox.information(
                self,
                tr("update.check.title"),
                tr("update.status.offline"),
            )
            return
        if not info.available:
            QMessageBox.information(
                self,
                tr("update.check.title"),
                tr("update.status.up_to_date", version=info.current_version or info.version),
            )
            return
        dlg = UpdateDialog(self._settings, info, self)
        dlg.exec()

    def retranslate_ui(self) -> None:
        debug_log("RETRANSLATE_START", "Starting UI retranslation")
        self.setWindowTitle(tr("app.name"))
        if self._title_label:
            self._title_label.setText(tr("app.name"))
        if self._subtitle_label:
            self._subtitle_label.setText("")
        if hasattr(self, "_header_title_label") and self._header_title_label:
            self._header_title_label.setText(tr("app.name"))
        if hasattr(self, "_header_subtitle_label") and self._header_subtitle_label:
            self._header_subtitle_label.setText("")
        if hasattr(self, "_header_auto_start_msfs") and self._header_auto_start_msfs:
            self._header_auto_start_msfs.setText("Auto-Start bei MSFS")
            if self._integration_diag_mode:
                self._header_auto_start_msfs.hide()
            else:
                self._header_auto_start_msfs.show()
        self._refresh_header_connection_status()
        if self._version_label:
            self._version_label.setText("")

        if self._navigation is not None:
            self._navigation.retranslate()
        for entry in NAV_ENTRIES:
            button = self._simple_nav_buttons.get(entry.page_index)
            if button is not None:
                button.setText(tr(entry.key))
        for key, action in self._menu_actions.items():
            action.setText(tr(key))

        if self._pcbs is not None:
            self._retranslate_widget(self._pcbs)
        if self._live_log is not None:
            self._retranslate_widget(self._live_log)
        if self._sound_tab is not None:
            self._retranslate_widget(self._sound_tab)
        if self._serial_diag_tab is not None:
            self._retranslate_widget(self._serial_diag_tab)
        if self._hardware_diag_tab is not None:
            self._retranslate_widget(self._hardware_diag_tab)
        if self._ohp_diag_tab is not None:
            self._retranslate_widget(self._ohp_diag_tab)
        if self._lvar_editor_tab is not None:
            self._retranslate_widget(self._lvar_editor_tab)
            
        for host in self._lazy_hosts.values():
            if host.is_loaded and host.widget is not None:
                self._retranslate_widget(host.widget)

        if not self._startup_scan_done and self._pcb_manager is not None and not self._pcb_manager.is_scanning:
            self._status.showMessage(tr("status.ready_autoconnect"))
            debug_log("RETRANSLATE_STATUS", "Status set to ready_autoconnect")
        else:
            debug_log("RETRANSLATE_STATUS", f"Startup scan done: {self._startup_scan_done}, PcbManager: {self._pcb_manager is not None}")
            
        debug_log("RETRANSLATE_COMPLETE", "UI retranslation completed")

    def _retranslate_widget(self, widget) -> None:
        retranslate = getattr(widget, "retranslate_ui", None)
        if callable(retranslate):
            retranslate()

    def _retranslate_lazy_page(self, index: int) -> None:
        host = self._lazy_hosts.get(index)
        if host is None or not host.is_loaded or host.widget is None:
            return
        self._retranslate_widget(host.widget)

    def _show_page(self, index: int) -> None:
        allowed = self._allowed_nav_pages()
        if allowed is not None and index not in allowed:
            index = PAGE_OHP_DIAG if self._integration_diag_mode else PAGE_VERBINDUNG
        if index == PAGE_VERBINDUNG:
            self._show_verbindung()
            return
        # Seite SOFORT wechseln (blockiert nicht).
        self._pages.setCurrentIndex(index)
        self._settings.set_last_nav_index(index)

        nav_highlight = index if index in self._simple_nav_buttons else -1
        if self._navigation is not None:
            self._navigation.set_active(nav_highlight)
        else:
            self._apply_simple_nav_active(nav_highlight)
            self._apply_home_nav_active(index == PAGE_VERBINDUNG)

        # Tab-spezifische Aktionen NACH dem Seitenwechsel (verzögert).
        from PySide6.QtCore import QTimer

        QTimer.singleShot(10, lambda idx=index: self._post_navigation_actions(idx))

    def _post_navigation_actions(self, index: int) -> None:
        """Navigation-Nachbereitung im Hintergrund."""
        if index in self._lazy_hosts:
            self._ensure_lazy_page(index)
        if index == PAGE_SOUND and self._sound_tab is not None:
            self._sound_tab.on_tab_shown()
        if index == PAGE_SERIAL_DIAG and self._serial_diag_tab is not None:
            self._serial_diag_tab.on_tab_shown()
        if index == PAGE_HARDWARE_DIAG and self._hardware_diag_tab is not None:
            self._hardware_diag_tab.on_tab_shown()
        if index == PAGE_OHP_DIAG and self._ohp_diag_tab is not None:
            self._ohp_diag_tab.on_tab_shown()
        if index == PAGE_LVAR_EDITOR and self._lvar_editor_tab is not None:
            self._lvar_editor_tab.on_tab_shown()
        if index in self._lazy_hosts:
            self._retranslate_lazy_page(index)
        self._schedule_connection_status_refresh()
        self._show_autosave_hint()

    def _show_autosave_hint(self) -> None:
        if not self.isVisible():
            return
        pos = self.mapToGlobal(self.rect().bottomRight())
        pos.setX(pos.x() - 200)
        pos.setY(pos.y() - 40)
        QToolTip.showText(
            pos,
            tr("status.auto_saved"),
            self,
            self.rect(),
            1200,
        )

    def _restore_last_navigation_page(self) -> None:
        allowed = self._allowed_nav_pages()
        if allowed is not None:
            valid_pages = set(allowed)
        else:
            valid_pages = {entry.page_index for entry in NAV_ENTRIES}
        target = self._settings.last_nav_index
        if target not in valid_pages:
            target = PAGE_OHP_DIAG if self._integration_diag_mode else PAGE_VERBINDUNG
        if target == PAGE_VERBINDUNG and not self._integration_diag_mode:
            self._show_verbindung()
            return
        self._show_page(target)

    def _persist_session_state_via_lifecycle(self) -> None:
        if getattr(self, "_lifecycle", None) is not None:
            self._lifecycle.persist_session_state()

    def _write_companion_status(self, state) -> None:
        if self._panels_shutdown_done:
            return
        
        # Null-Check für state
        if state is None:
            debug_log("COMPANION_STATUS_ERROR", "State is None, skipping")
            return
        
        msfs = bool(getattr(state, "msfs_connected", False)) or self._sim_session_connected()
        write_control_status(
            fenix_connect=bool(state.running),
            msfs_connected=msfs,
        )

    def _on_wasm_state_changed(self, connected: bool) -> None:
        pass
        
    def _on_wasm_data_received(self, name: str, value: float) -> None:
        if name == "WASM_CONNECTED":
            if self._panels_shutdown_done:
                return
            
            # Null-Checks für kritische Services
            if self._fenix_bridge is None:
                debug_log("WASM_STATE_ERROR", "FenixBridge is None, skipping")
                return
            
            self._write_companion_status(self._fenix_bridge.state)
            
            sim_ok = (value == 1.0)
            sim_transitioned_online = sim_ok and not bool(self._last_wasm_connected)
            self._last_wasm_connected = sim_ok
            sim_msg = "Verbunden (Fenix A320)" if sim_ok else "Warte auf MSFS..."
            
            self._app_state.set_sim(sim_ok, sim_msg)
            self._app_state.set_fenix(
                self._fenix_bridge.is_running,
                self._fenix_bridge.state.message,
            )

            if sim_ok:
                # Sicherstellen, dass Sim-Dienste nach Offline-Start jetzt wirklich hochfahren.
                self._start_sim_services_if_needed()
                try:
                    self._start_port_scan()
                except Exception:
                    pass
                self._cancel_msfs_offline_mode_enter()
                self._leave_msfs_offline_mode()
                self._status.showMessage(tr("status.sim_connected", message="MSFS verbunden (WASM)"))

                if sim_transitioned_online and bool(self._settings.main_auto_start_on_msfs):
                    # Wunsch: Unter dem Header aktivierbarer Auto-Start bei MSFS.
                    self.start_background_services()

                if self._pcb_manager:
                    self._pcb_manager.set_msfs_active(True)

                if hasattr(self, "_pcbs"):
                    from PySide6.QtCore import QTimer

                    self._pcbs.connect_fenix_winwing(verbose=False)
                    if (
                        self._startup_scan_done
                        and getattr(self, "_autoconnect", None) is not None
                    ):
                        try:
                            # Bei einigen Starts sind Panels zwar online, aber noch nicht
                            # im Sim-Datenpfad aktiv. Mehrere Connect-Wellen stabilisieren
                            # die Weiterleitung Panel -> Bridge -> WASM -> MSFS.
                            self._autoconnect.set_wait_for_sim(False)
                        except Exception:
                            pass
                        self._autoconnect.request_connect()
                        QTimer.singleShot(900, self._autoconnect.request_connect)
                    elif self._startup_scan_done and hasattr(self, "_pcbs"):
                        self._pcbs.start_serial_bridge(verbose=False)
                    self._pcbs._schedule_table_refresh()
                if (
                    self._fenix_bridge is not None
                    and self._fenix_bridge.is_running
                    and hasattr(self._fenix_bridge, "resync_rmp_displays")
                ):
                    self._fenix_bridge.resync_rmp_displays()
                # Wunsch: Wenn MSFS läuft, automatisch Fenix Connect anzeigen.
                if sim_transitioned_online and bool(self._settings.main_auto_start_on_msfs):
                    try:
                        from PySide6.QtCore import QTimer

                        QTimer.singleShot(0, self._show_verbindung)
                    except Exception:
                        pass
            else:
                # Kurze WASM-Flaps nicht sofort als echten Disconnect behandeln.
                self._schedule_msfs_offline_mode_enter()
                if self._pcb_manager:
                    self._pcb_manager.set_msfs_active(False)
                self._refresh_idle_status(fallback=tr("status.sim_waiting"))
            self._schedule_connection_status_refresh()

    def _on_header_auto_start_msfs_toggled(self, checked: bool) -> None:
        self._settings.set_main_auto_start_on_msfs(bool(checked))
        if checked:
            self.start_background_services()

    def _heartbeat_companion_status(self) -> None:
        #region debug-point B:companion-timer
        debug_event(
            "ui.timer.companion.enter",
            panels_shutdown_done=bool(self._panels_shutdown_done),
            bridge_running=bool(self._fenix_bridge.is_running) if self._fenix_bridge is not None else False,
        )
        try:
            if self._panels_shutdown_done:
                return
            
            # Null-Check für FenixBridge
            if self._fenix_bridge is None:
                debug_log("HEARTBEAT_ERROR", "FenixBridge is None, skipping")
                return
            
            self._write_companion_status(self._fenix_bridge.state)
        finally:
            debug_event(
                "ui.timer.companion.exit",
                panels_shutdown_done=bool(self._panels_shutdown_done),
                bridge_running=bool(self._fenix_bridge.is_running) if self._fenix_bridge is not None else False,
            )
        #endregion

    def _initialize_services(self) -> None:
        if getattr(self, '_services_initializing', False):
            return

        self._services_initializing = True

        if self._integration_diag_mode:
            from app.services.pcb_manager import PcbManager

            self._pcb_manager = PcbManager()
            self._pcb_manager.scan_finished.connect(
                self._schedule_connection_status_refresh,
                Qt.ConnectionType.QueuedConnection,
            )
            self._services_initialized = True
            self._apply_loaded_config()
            self._services_initializing = False
            self._unlock_navigation_immediately()
            return

        from app.services.pcb_manager import PcbManager
        self._pcb_manager = PcbManager()

        from app.services.fenix_bridge import FenixBridge
        self._fenix_bridge = FenixBridge(self._settings)

        # ACP-Encoder (z. B. ENC7) sind fest auf das "swr"-Lautstaerke-Ziel
        # gemappt (siehe acp_volume_router.resolve_encoder_target_id). Ohne
        # eine registrierte SwrSoundService-Instanz liefert has_swr_service()
        # dauerhaft False -> jede dieser Encoder-Bewegungen schlaegt fehl und
        # spammt "[ACP] Volume ... fehlgeschlagen" ins Live-Log. Instanz hier
        # frueh erzeugen und registrieren, damit die Lautstaerke-Route nutzbar
        # ist, auch ohne dass die volle Ansagen-UI (SwrTab) eingebunden ist.
        from app.services.swr_sound_service import SwrSoundService
        from app.services.swr_volume_router import register_swr_service
        self._swr_service = SwrSoundService(self._settings, parent=self)
        register_swr_service(self._swr_service)

        from app.ui.tabs.pcbs_tab import PcbsTab
        self._pcbs = PcbsTab(
            self._pcb_manager,
            self._fenix_bridge,
            settings=self._settings,
            on_open_network=lambda: None,
            on_open_hw_diag=self._open_hardware_diag,
            parent=self
        )
        old_slot = self._pages.widget(PAGE_VERBINDUNG)
        if old_slot is not None:
            self._pages.removeWidget(old_slot)
            old_slot.deleteLater()
        self._pages.insertWidget(PAGE_VERBINDUNG, self._pcbs)
        self._show_verbindung()

        self._live_log = LiveLogTab(settings=self._settings, parent=self)
        old_live_slot = self._pages.widget(PAGE_LIVE_LOG)
        if old_live_slot is not None:
            self._pages.removeWidget(old_live_slot)
            old_live_slot.deleteLater()
        self._lazy_hosts.pop(PAGE_LIVE_LOG, None)
        self._pages.insertWidget(PAGE_LIVE_LOG, self._live_log)
        self._pcbs.set_live_log_sink(self._append_live_log)

        self._autoconnect = BridgeAutoConnect(
            self._pcb_manager,
            self._fenix_bridge,
            sim_connected=self._sim_session_connected,
            wait_for_sim=self._settings.bridge_wait_for_sim,
            parent=self,
        )
        try:
            if getattr(self, "_loaded", None) is not None and self._loaded.mappings:
                self._autoconnect.set_mappings(self._loaded.mappings)
        except Exception:
            pass
        self._pcbs.set_bridge_autoconnect(self._autoconnect)

        from app.services.mcdu_autoconnect import McduAutoConnect
        from app.services.fcu_autoconnect import FcuAutoConnect
        self._mcdu_autoconnect = McduAutoConnect(self._mcdu_device, parent=self)
        self._fcu_autoconnect = FcuAutoConnect(self._fcu_device, parent=self)

        from app.ui.controllers.usb_hotplug_coordinator import UsbHotplugCoordinator
        self._usb_hotplug = UsbHotplugCoordinator(
            self._pcb_manager,
            self._fenix_bridge,
            parent=self
        )
        self._usb_hotplug.topology_changed.connect(
            self._update_app_status,
            Qt.ConnectionType.QueuedConnection
        )
        self._usb_hotplug.topology_changed.connect(
            self._on_pcb_topology_changed,
            Qt.ConnectionType.QueuedConnection
        )

        from app.ui.controllers.app_lifecycle_controller import AppLifecycleController
        self._lifecycle = AppLifecycleController(
            window=self,
            session_state=self._session_state,
            pages=self._pages,
            status_bar=self._status,
            fenix_bridge=self._fenix_bridge,
            pcb_manager=self._pcb_manager,
            pcbs_tab=self._pcbs,
            on_stop_all_bridges=self._stop_all_bridges,
            on_power_off_hardware=self._power_off_hardware,
            on_show_goodbye_hardware=self._show_goodbye_hardware,
            on_shutdown_tabs=self._shutdown_tab_services,
            on_start_bridge=lambda: self._pcbs.start_serial_bridge(verbose=True),
        )
        self._lifecycle.set_stop_hooks(
            stop_usb_hotplug=self._usb_hotplug.stop,
            stop_timers=self._stop_status_timers,
        )

        from app.services.mcdu_fenix_bridge import McduFenixBridge
        from app.services.fcu_fenix_bridge import FcuFenixBridge
        self._mcdu_fenix_bridge = McduFenixBridge(self._mcdu_device, self._settings, parent=self)
        self._fcu_fenix_bridge = FcuFenixBridge(self._fcu_device, self._settings, parent=self)

        self._pcbs.set_winwing(
            self._mcdu_device,
            self._mcdu_fenix_bridge,
            self._fcu_device,
            self._fcu_fenix_bridge,
            mcdu_autoconnect=self._mcdu_autoconnect,
            fcu_autoconnect=self._fcu_autoconnect,
        )

        self._mcdu_fenix_bridge.state_changed.connect(self._on_mcdu_bridge_state, Qt.ConnectionType.QueuedConnection)
        self._fcu_fenix_bridge.state_changed.connect(self._on_fcu_bridge_state, Qt.ConnectionType.QueuedConnection)
        self._mcdu_fenix_bridge.log_message.connect(self._append_live_log, Qt.ConnectionType.QueuedConnection)
        self._fcu_fenix_bridge.log_message.connect(self._append_live_log, Qt.ConnectionType.QueuedConnection)
        self._fenix_bridge.state_changed.connect(self._on_bridge_state, Qt.ConnectionType.QueuedConnection)
        self._fenix_bridge.log_message.connect(self._append_live_log, Qt.ConnectionType.QueuedConnection)

        from app.services.wasm_interface_service import WasmInterfaceService
        WasmInterfaceService.instance().data_received.connect(self._on_wasm_data_received, Qt.ConnectionType.QueuedConnection)

        self._pcb_manager.scan_finished.connect(self._on_startup_scan_finished, Qt.ConnectionType.QueuedConnection)
        self._pcb_manager.scan_finished.connect(
            self._schedule_connection_status_refresh,
            Qt.ConnectionType.QueuedConnection,
        )
        self._fenix_bridge.state_changed.connect(
            self._schedule_connection_status_refresh,
            Qt.ConnectionType.QueuedConnection,
        )

        self._services_initialized = True
        self._apply_loaded_config()

        if getattr(self, "_autoconnect", None) is not None:
            self._autoconnect.mark_initial_scan_done()
            self._autoconnect_started = True
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self._autoconnect.start)
        # Navigation sofort freischalten (kein Warten auf Services).
        self._unlock_navigation_immediately()

    def _ensure_services_initialized(self) -> None:
        """Stellt sicher, dass alle Services initialisiert sind"""
        if self._integration_diag_mode:
            if self._pcb_manager is None:
                self._initialize_services()
            return
        # Prüfe, ob alle kritischen Services initialisiert sind
        services_missing = []
        if self._usb_hotplug is None:
            services_missing.append("_usb_hotplug")
        if self._lifecycle is None:
            services_missing.append("_lifecycle")
        if self._pcb_manager is None:
            services_missing.append("_pcb_manager")
        if self._fenix_bridge is None:
            services_missing.append("_fenix_bridge")
        if self._pcbs is None:
            services_missing.append("_pcbs")
        
        if services_missing:
            self._initialize_services()

    def start_background_services(self) -> None:
        """Startet Background-Services in Etappen — UI-Thread nicht blockieren."""
        if getattr(self, "_background_services_started_once", False):
            return
        if self._simple_nav_mode:
            self._unlock_simple_navigation()

        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._start_background_services_safe)

    def _start_services_in_background(self) -> None:
        """Kompatibilitäts-Helfer für asynchronen Startup aus main.py."""
        self.start_background_services()

    def _start_background_services_safe(self) -> None:
        """Hard-Guard: Startup-Fehler dürfen die Main nicht sofort beenden."""
        try:
            self._start_background_services_impl()
        except Exception as exc:
            self._background_services_started_once = False
            try:
                self._append_live_log(
                    f"Startup-Guard aktiv: Dienste fehlerhaft gestartet ({exc}).",
                    "error",
                )
                self._refresh_idle_status(fallback=tr("status.sim_waiting"))
            except Exception:
                pass

    def _start_door_display_udp(self) -> None:
        """Home-Cockpit / Tuer-Display: DOME Kippschalter -> UDP :5005."""
        if self._door_display_udp is not None:
            return
        try:
            from app.services.door_display_udp import DoorDisplayUdpDispatcher

            host = os.environ.get("DOOR_DISPLAY_HOST", "127.0.0.1")
            port = int(os.environ.get("DOOR_DISPLAY_PORT", "5005"))
            self._door_display_udp = DoorDisplayUdpDispatcher(
                host=host, port=port, enabled=True, parent=self
            )
            self._door_display_udp.start()
            print(
                f"[UDP DISPATCH] Fenix Control Panel -> Tuer-Display "
                f"{host}:{port} (DOME)",
                flush=True,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[UDP DISPATCH] Startfehler im Control Panel: {exc}", flush=True)
            self._door_display_udp = None

    def _start_background_services_impl(self) -> None:
        if getattr(self, "_background_services_started_once", False):
            return
        self._background_services_started_once = True
        self._ensure_services_initialized()

        from app.services.sim_backend.wasm_push import _init_signals
        _init_signals()

        self._start_sim_services_if_needed()

        # Tuer-Display UDP frueh starten (wartet intern auf WASM live)
        QTimer.singleShot(1500, self._start_door_display_udp)

        # USB-/Panel-Erkennung immer starten (auch wenn MSFS noch lädt/offline ist),
        # damit Fenix Connect nicht im "Kein USB-Panel"-Leerlauf hängen bleibt.
        if getattr(self, "_pcb_manager", None) is not None:
            try:
                # WICHTIG: assign_missing_ports_from_last() öffnet pro Board testweise
                # den COM-Port (is_com_port_openable → serial.Serial().open()). Diese
                # native pyserial/Windows-Anfrage hat KEIN Timeout und kann bei einem
                # blockierten/kontendierten Port (z.B. fremder Prozess hält COM offen)
                # für immer hängen bleiben — auf dem UI-Thread ausgeführt friert dann
                # die komplette App ein (Windows "Application Hang"/AppHangB1).
                # Deshalb im Hintergrund-Thread ausführen, analog zu request_refresh().
                import threading

                pcb_manager = self._pcb_manager

                def _assign_missing_ports_bg() -> None:
                    try:
                        pcb_manager.assign_missing_ports_from_last(emit=False)
                    except Exception:
                        pass

                threading.Thread(target=_assign_missing_ports_bg, daemon=True).start()
                self._pcb_manager.request_refresh(
                    auto_identify=True,
                    bridge_running=self._fenix_bridge.is_running if self._fenix_bridge else False,
                )
            except Exception:
                pass
        if getattr(self, "_autoconnect", None) is not None:
            try:
                self._autoconnect.set_wait_for_sim(False)
                from PySide6.QtCore import QTimer
                # Startup-Stabilität: nur ein sanfter Connect-Trigger nach UI-Init.
                QTimer.singleShot(1200, self._autoconnect.request_connect)
            except Exception:
                pass

        # Beim Start ohne aktives MSFS/WASM nicht sofort alles stoppen:
        # Panels/Ports sollen sichtbar bleiben, bis WASM online kommt.
        if not self._sim_session_connected():
            self._refresh_idle_status(fallback=tr("status.sim_waiting"))
            return
        self._leave_msfs_offline_mode()

        if self._lifecycle is not None:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(3000, self._lifecycle.offer_crash_recovery)

        self._restore_last_navigation_page()
        QTimer.singleShot(20000, self._maybe_auto_update_check)
