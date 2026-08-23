"""Hauptfenster: 6 Tabs, Tür-Saver, Worker-Orchestrierung."""

from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import QEvent, QMetaObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import config
from gui.styles import resolve_app_style
from gui.tabs.addons_tab import AddonsTab
from gui.tabs.camera_tab import CameraTab
from gui.tabs.door_tab import DoorTab
from gui.tabs.flight_tab import FlightTab
from gui.tabs.radio_tab import RadioTab
from gui.tabs.simbrief_tab import SimBriefTab
from gui.tabs.system_tab import SystemTab
from gui.widgets.door_screensaver import DoorScreensaver
from gui.workers import (
    FlightDataThread,
    MetarWorker,
    NetworkDiscoveryWorker,
    PingWorker,
    RouteMetarWorker,
    ShellyPingWorker,
    ShellyWorker,
    SimBriefWorker,
    StatusSyncHub,
    SystemStatsWorker,
    TtsWorker,
    VatsimWorker,
    WolWorker,
    start_worker,
    stop_worker,
)
from modules.discovery import DiscoveryResult
from modules.camera_lock_cmd import request_camera_lock
from modules.msfs_radio import einfunk_com1
from modules.fenix_control_link import probe_fenix_control
from modules.fenix_udp import FenixUDPListener, derive_door_status
from modules.freq_match import collect_ofp_frequency_list, normalize_freq
from modules.shelly_fan import control_fan
from modules.lvar_bridge_launcher import start_lvar_bridge, stop_lvar_bridge
from modules.msfs_passenger_window import setup_passenger_window
from modules.flight_data import FlightData
from modules.metar import MetarInfo
from modules.network import is_localhost
from modules.night_mode import NightModeManager
from modules.pc_commands import send_pc_command
from modules.shelly import ShellyController, control_shelly as shelly_http_fire_forget
from modules.simbrief import SimBriefOfp
from modules.sound_fx import CockpitSound
from modules.system_info import SystemStats
from modules.usb_panel import UsbPanelListener
from modules.user_settings import (
    get_pi_dashboard_ip,
    get_shelly_ip,
    get_simbrief_username,
    set_pi_dashboard_ip,
    set_shelly_ip,
    set_simbrief_username,
)
from modules.vatsim import VatsimSnapshot

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    usb_light_signal = Signal(bool)
    usb_connection_signal = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(config.WINDOW_TITLE)
        self._compact = bool(getattr(config, "COMPACT_UI", False))
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            # Kleiner Touch (z. B. 800×480) immer compact, auch ohne Config-Flag
            if geo.width() <= 900 or geo.height() <= 520:
                self._compact = True
            if self._compact:
                # 800×400 / 800×480 Touch — volle Fläche nutzen
                self.setMinimumSize(min(800, geo.width()), min(400, geo.height()))
                self.resize(geo.width(), geo.height())
            else:
                self.setMinimumSize(config.WINDOW_WIDTH, config.WINDOW_HEIGHT)
                self.resize(config.WINDOW_WIDTH, config.WINDOW_HEIGHT)
        else:
            self.setMinimumSize(config.WINDOW_WIDTH, config.WINDOW_HEIGHT)
            self.resize(config.WINDOW_WIDTH, config.WINDOW_HEIGHT)
        fullscreen = bool(
            getattr(config, "FULLSCREEN_MODE", getattr(config, "FULLSCREEN", False))
        )
        self.setWindowFlag(Qt.FramelessWindowHint, fullscreen)
        if fullscreen and getattr(config, "HIDE_CURSOR", False):
            self.setCursor(Qt.BlankCursor)

        self._light_on: Optional[bool] = None
        self._busy = False
        self._pc_was_online: Optional[bool] = None
        self._pc_online = False
        self._msfs_live = False
        self._saver_active = False
        self._last_ofp: Optional[SimBriefOfp] = None
        self._in_flight = False
        self._fenix_mode: Optional[str] = None  # dnd|flight|open überschreibt Banner
        self.usb_listener: Optional[UsbPanelListener] = None
        self.status_sync: Optional[StatusSyncHub] = None
        self.tts_worker: Optional[TtsWorker] = None
        self.tts_thread = None
        self.fenix_udp: Optional[FenixUDPListener] = None
        self.night_mode: Optional[NightModeManager] = None
        self.sound = CockpitSound(enabled=getattr(config, "SOUND_ENABLED", True))
        self._passenger_timer: Optional[QTimer] = None
        self._passenger_attempts = 0
        self._passenger_window_ok = False
        self._camera_locked = False

        self._apply_offline_test_mode()
        self._apply_persisted_device_ips()
        self._known_shelly_ip = config.SHELLY_IP
        self._known_pi_ip = getattr(config, "PI_DASHBOARD_IP", "")

        self._build_ui()
        self.setStyleSheet(resolve_app_style(compact=self._compact))
        self._install_shortcuts()
        self._init_idle_watch()
        self._init_night_mode()

        self.shelly = ShellyController(ip=config.SHELLY_IP)
        self._init_workers()
        self._init_tts()
        self._init_usb()
        self._init_status_sync()
        self._init_fenix_udp()
        self._init_timers()
        self._fenix_control_was_running: Optional[bool] = None
        self._init_fenix_control_monitor()
        if not getattr(config, "OFFLINE_TEST_MODE", False):
            QTimer.singleShot(300, self._safe_shelly_refresh)
        if getattr(config, "DISCOVERY_ENABLED", True) and getattr(
            config, "DISCOVERY_ON_STARTUP", True
        ):
            QTimer.singleShot(900, self._start_network_scan)

    def _apply_offline_test_mode(self) -> None:
        if not getattr(config, "OFFLINE_TEST_MODE", False):
            return
        config.DISCOVERY_ENABLED = False
        config.DISCOVERY_ON_STARTUP = False
        config.DISCOVERY_HTTP_SCAN = False
        config.FENIX_INT_LT_CONTROLS_SHELLY = False
        import modules.fenix_udp as fenix_udp_mod

        fenix_udp_mod.SHELLY_ENABLED = False
        print(
            "[TEST MODE] Shelly-Requests deaktiviert. "
            "Bereit für lokale UDP-Pakete auf :5005",
            flush=True,
        )

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack)

        self.control_page = QWidget()
        control_l = QVBoxLayout(self.control_page)
        control_l.setContentsMargins(4, 4, 4, 4)
        control_l.setSpacing(2)

        # Pi/Touch: Tastatur + Desktop + Beenden (keine physische Tastatur)
        if self._compact or getattr(config, "IS_RASPBERRY_PI", False):
            bar = QHBoxLayout()
            bar.setContentsMargins(2, 0, 2, 2)
            bar.setSpacing(6)
            self.btn_osk = QPushButton("Tastatur")
            self.btn_osk.setObjectName("PiBarBtn")
            self.btn_osk.setMinimumHeight(34)
            self.btn_osk.clicked.connect(self._on_open_keyboard)
            self.btn_desktop = QPushButton("Desktop")
            self.btn_desktop.setObjectName("PiBarBtn")
            self.btn_desktop.setMinimumHeight(34)
            self.btn_desktop.clicked.connect(self._show_desktop)
            self.btn_quit = QPushButton("Beenden")
            self.btn_quit.setObjectName("PiBarQuit")
            self.btn_quit.setMinimumHeight(34)
            self.btn_quit.clicked.connect(self._on_quit_app)
            bar.addWidget(self.btn_osk, 1)
            bar.addWidget(self.btn_desktop, 1)
            bar.addWidget(self.btn_quit, 1)
            control_l.addLayout(bar)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("MainTabs")
        self.tabs.setDocumentMode(True)
        # 800×480: Scroll-Buttons an, Tabs nicht zwingen zu expandieren
        self.tabs.setUsesScrollButtons(bool(self._compact))
        self.tabs.setElideMode(Qt.ElideRight if self._compact else Qt.ElideNone)
        self.tabs.tabBar().setExpanding(not self._compact)

        self.door = DoorTab(compact=self._compact)
        self.flight = FlightTab()
        self.camera = CameraTab()
        self.simbrief = SimBriefTab()
        self.radio = RadioTab(compact=self._compact)
        self.system = SystemTab(compact=self._compact)
        self.addons = AddonsTab()

        if self._compact:
            labels = ("DOOR", "FLIGHT", "CAM", "ROUTE", "FUNK", "SYS", "ADDON")
        else:
            labels = (
                "1 DOOR",
                "2 FLIGHT",
                "3 CAMERA",
                "4 ROUTE",
                "5 FUNK",
                "6 SYSTEM",
                "7 ADDON",
            )
        for widget, label in zip(
            (
                self.door,
                self.flight,
                self.camera,
                self.simbrief,
                self.radio,
                self.system,
                self.addons,
            ),
            labels,
        ):
            self.tabs.addTab(widget, label)
        control_l.addWidget(self.tabs)

        self.door_saver = DoorScreensaver()
        self.door_saver.wake_requested.connect(self.wake_from_saver)

        self.stack.addWidget(self.control_page)
        self.stack.addWidget(self.door_saver)
        self.stack.setCurrentWidget(self.control_page)

        self.door.master_power_on_clicked.connect(
            lambda: self._click_then(self.on_master_power_on)
        )
        self.door.master_shutdown_clicked.connect(
            lambda: self._click_then(self.on_master_shutdown)
        )
        self.door.passenger_view_reset_clicked.connect(
            lambda: self._click_then(self.on_passenger_view_reset)
        )

        self.simbrief.load_clicked.connect(self.on_simbrief_load)
        self.simbrief.refresh_clicked.connect(
            lambda: self._click_then(self._request_simbrief)
        )
        self.simbrief.metar_refresh_clicked.connect(
            lambda: self._click_then(self._request_route_metar)
        )
        self.radio.vatsim_refresh_clicked.connect(
            lambda: self._click_then(self._request_vatsim)
        )
        self.radio.squawk_set.connect(lambda c: self.door.set_footer(f"Squawk {c}"))
        self.radio.einfunk_clicked.connect(self.on_einfunk_com1)  # freq, target
        self.camera.reconnect_clicked.connect(lambda: self.sound.play_click())
        self.system.scan_clicked.connect(
            lambda: self._click_then(self._start_network_scan)
        )

        self.tabs.currentChanged.connect(self._on_tab_changed)

    def _apply_persisted_device_ips(self) -> None:
        shelly = get_shelly_ip(config.SHELLY_IP)
        if shelly:
            config.SHELLY_IP = shelly
        pi = get_pi_dashboard_ip(getattr(config, "PI_DASHBOARD_IP", ""))
        if pi:
            config.PI_DASHBOARD_IP = pi

    def _on_tab_changed(self, index: int) -> None:
        self.sound.play_click()
        widget = self.tabs.widget(index)
        if widget is self.camera:
            self.camera.start_camera()
        else:
            self.camera.stop_camera()

    def _install_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+Q"), self).activated.connect(self.close)
        QShortcut(QKeySequence(Qt.Key_Escape), self).activated.connect(
            self._leave_fullscreen_or_quit
        )

    def _init_idle_watch(self) -> None:
        idle_ms = int(getattr(config, "DOOR_IDLE_TIMEOUT_MS", 3 * 60 * 1000))
        self.idle_timer = QTimer(self)
        self.idle_timer.setInterval(idle_ms)
        self.idle_timer.setSingleShot(True)
        self.idle_timer.timeout.connect(self.enter_door_saver)
        if getattr(config, "DOOR_SAVER_ENABLED", True):
            self.idle_timer.start()
            app = QApplication.instance()
            if app is not None:
                app.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.TouchBegin,
            QEvent.Type.KeyPress,
        ):
            self._note_user_activity()
        if (
            getattr(config, "OFFLINE_TEST_MODE", False)
            and event.type() == QEvent.Type.KeyPress
        ):
            key = event.key()  # type: ignore[attr-defined]
            if key in (Qt.Key_0, Qt.Key_1, Qt.Key_2):
                val = {Qt.Key_0: 0, Qt.Key_1: 1, Qt.Key_2: 2}[key]
                self._inject_dome_test(val)
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if getattr(config, "OFFLINE_TEST_MODE", False):
            key = event.key()
            if key in (Qt.Key_0, Qt.Key_1, Qt.Key_2):
                val = {Qt.Key_0: 0, Qt.Key_1: 1, Qt.Key_2: 2}[key]
                self._inject_dome_test(val)
                return
        super().keyPressEvent(event)

    def _inject_dome_test(self, value: int) -> None:
        """Lautloses Tastatur-Fallback 0/1/2 (nur wenn Offline-Test)."""
        payload = {
            "dome_lt": int(value),
            "int_lt": int(value),
            "lvar": "A:LIGHT CABIN",
            "value": int(value),
            "source": "KEYBOARD",
        }
        self.update_fenix_status(payload)

    # Alias
    _inject_int_lt_test = _inject_dome_test

    def _note_user_activity(self) -> None:
        if self.night_mode is not None:
            self.night_mode.note_activity()
        if self._saver_active:
            self.wake_from_saver()
            return
        if getattr(config, "DOOR_SAVER_ENABLED", True):
            self.idle_timer.start()

    def _init_night_mode(self) -> None:
        if not getattr(config, "NIGHT_MODE_ENABLED", True):
            return
        self.night_mode = NightModeManager(
            window=self,
            is_flight_active=lambda: bool(
                self._fenix_mode in ("dnd", "flight", "board")
                or self._in_flight
                or self._msfs_live
            ),
            night_start_hour=int(getattr(config, "NIGHT_MODE_START_HOUR", 23)),
            night_end_hour=int(getattr(config, "NIGHT_MODE_END_HOUR", 6)),
            wake_seconds=int(getattr(config, "NIGHT_MODE_WAKE_SECONDS", 30)),
            check_interval_ms=int(getattr(config, "NIGHT_MODE_CHECK_MS", 60_000)),
            parent=self,
        )
        self.night_mode.night_changed.connect(self.on_night_mode_changed)
        self.night_mode.start()

    @Slot(bool)
    def on_night_mode_changed(self, active: bool) -> None:
        self.system.set_night_badge(active)
        if active:
            self.system.append_log("Nachtmodus aktiv")
        else:
            self.system.append_log("Nachtmodus aus / Display wach")

    def start_passenger_window_watch(self) -> None:
        """Retry-Timer: MSFS Pop-out suchen / positionieren (beim App-Start)."""
        if not getattr(config, "PASSENGER_WINDOW_ENABLED", False):
            return
        self._passenger_attempts = 0
        self._passenger_window_ok = False
        self.door.set_passenger_view_status(
            "SUCHE… Warte auf MSFS Pop-out (Window 2 / Custom Camera)",
            searching=True,
        )
        if self._passenger_timer is None:
            self._passenger_timer = QTimer(self)
            self._passenger_timer.timeout.connect(self._passenger_window_tick)
        interval = int(getattr(config, "PASSENGER_WINDOW_RETRY_MS", 2000))
        self._passenger_timer.start(max(500, interval))
        # Sofort erster Versuch (kurz verzögert, damit UI steht)
        QTimer.singleShot(800, self._passenger_window_tick)

    def _passenger_window_tick(self) -> None:
        if not getattr(config, "PASSENGER_WINDOW_ENABLED", False):
            return
        max_a = int(getattr(config, "PASSENGER_WINDOW_MAX_ATTEMPTS", 90))
        self._passenger_attempts += 1
        result = setup_passenger_window(
            target_x=int(getattr(config, "PASSENGER_WINDOW_TARGET_X", 1920)),
            target_y=int(getattr(config, "PASSENGER_WINDOW_TARGET_Y", 0)),
            width=int(getattr(config, "PASSENGER_WINDOW_WIDTH", 1920)),
            height=int(getattr(config, "PASSENGER_WINDOW_HEIGHT", 1080)),
            borderless=bool(getattr(config, "PASSENGER_WINDOW_BORDERLESS", True)),
        )
        if result.ok:
            self._passenger_window_ok = True
            if self._passenger_timer is not None:
                self._passenger_timer.stop()
            locked = self._camera_locked
            self.door.set_passenger_view_status(
                result.message
                + (" · Kamera GELOCKED" if locked else " · Kamera-Lock via Bridge…"),
                locked=locked or None,
                searching=not locked,
            )
            self._request_camera_lock()
            self.system.append_log(f"[PASSENGER VIEW] {result.message}")
            return

        self.door.set_passenger_view_status(
            f"{result.message} (Versuch {self._passenger_attempts}/{max_a})",
            searching=True,
        )
        if self._passenger_attempts >= max_a and self._passenger_timer is not None:
            self._passenger_timer.stop()
            self.door.set_passenger_view_status(
                "Timeout — Pop-out manuell öffnen, dann „Sichtfenster zentrieren“",
                searching=True,
            )

    def _request_camera_lock(self) -> None:
        if not getattr(config, "CAMERA_LOCK_ENABLED", False):
            return
        ok = request_camera_lock(
            host=str(getattr(config, "CAMERA_LOCK_CMD_HOST", "127.0.0.1")),
            port=int(getattr(config, "CAMERA_LOCK_CMD_PORT", 5006)),
            camera_id=int(getattr(config, "CAMERA_LOCK_ID", 0)),
            cmd="lock_camera",
        )
        if ok:
            self.system.append_log("[CAMERA] Lock-Befehl an Bridge gesendet")
        else:
            self.system.append_log("[CAMERA] Lock-Befehl fehlgeschlagen (UDP)")

    @Slot(str, str)
    def on_einfunk_com1(self, freq: str, target: str = "active") -> None:
        """FUNK antippen → COM1 Active oder STBY in MSFS."""
        self.sound.play_click()
        tgt = "stby" if str(target).lower() in {"stby", "standby", "s"} else "active"
        host = str(
            getattr(
                config,
                "BRIDGE_CMD_HOST",
                getattr(config, "CAMERA_LOCK_CMD_HOST", "127.0.0.1"),
            )
        )
        port = int(
            getattr(
                config,
                "BRIDGE_CMD_PORT",
                getattr(config, "CAMERA_LOCK_CMD_PORT", 5006),
            )
        )
        allow_local = not bool(getattr(config, "IS_RASPBERRY_PI", False))
        ok = einfunk_com1(
            freq,
            bridge_host=host,
            bridge_port=port,
            allow_local=allow_local,
            target=tgt,  # type: ignore[arg-type]
        )
        if ok:
            if tgt == "stby":
                self.radio.set_com_radios(stby=freq)
            else:
                self.radio.set_com_radios(active=freq)
            self.door.set_footer(f"COM1 {tgt.upper()} {freq} → MSFS")
            self.system.append_log(
                f"[EINFUNK] COM1 {tgt.upper()} -> {freq} ({host}:{port})"
            )
        else:
            self.door.set_footer(f"COM1 {tgt.upper()} {freq} fehlgeschlagen")
            self.system.append_log(f"[EINFUNK] FAIL {tgt} {freq}")

    @Slot()
    def on_passenger_view_reset(self) -> None:
        """Manuell: Fenster neu ausrichten + SimConnect Kamera-Lock."""
        self.sound.play_click()
        self._passenger_attempts = 0
        self._passenger_window_ok = False
        self.door.set_passenger_view_status("Reset…", searching=True)
        if getattr(config, "PASSENGER_WINDOW_ENABLED", False):
            if self._passenger_timer is None:
                self.start_passenger_window_watch()
            else:
                interval = int(getattr(config, "PASSENGER_WINDOW_RETRY_MS", 2000))
                self._passenger_timer.start(max(500, interval))
            self._passenger_window_tick()
        self._request_camera_lock()
        self.door.set_footer("Passagier-Sicht Reset ausgelöst")

    def _init_fenix_udp(self) -> None:
        if not getattr(config, "FENIX_UDP_ENABLED", True):
            return
        try:
            import modules.fenix_udp as fenix_udp_mod

            shelly_target = str(getattr(config, "SHELLY_IP", "") or "").strip()
            if shelly_target:
                fenix_udp_mod.SHELLY_IP = shelly_target
            self.fenix_udp = FenixUDPListener(
                bind_host=str(getattr(config, "FENIX_UDP_BIND", "0.0.0.0")),
                port=int(getattr(config, "FENIX_UDP_PORT", 5005)),
                shelly_ip=shelly_target or None,
            )
            self.fenix_udp.fenix_status_changed.connect(self.update_fenix_status)
            self.fenix_udp.status_text.connect(self.system.append_log)
            self.fenix_udp.start()
            self.system.append_log(
                "[FENIX UDP] Lauscht auf Dome Light UDP :5005"
            )
            self.system.append_log(
                "Kopplung: Fenix Control Panel OFFEN = UDP vom Panel | "
                "ZU = Standalone-Bridge (Fallback)"
            )
        except Exception as exc:  # noqa: BLE001
            self.fenix_udp = None
            self.system.append_log(f"Fenix-UDP Startfehler: {exc}")

    @Slot(dict)
    def update_fenix_status(self, data: dict) -> None:
        """UDP-Status: DOME Banner, Packs->Fan, AIR COND, COM1->Radio Match."""
        if not isinstance(data, dict):
            return

        if "camera_locked" in data:
            self._camera_locked = bool(data.get("camera_locked"))
            cid = data.get("camera_id", "")
            if self._camera_locked:
                self.door.set_passenger_view_status(
                    f"SimConnect Kamera-Lock OK (id={cid})",
                    locked=True,
                )
            else:
                self.door.set_passenger_view_status(
                    "Kamera-Lock verloren — Reset versuchen",
                    locked=False,
                    searching=True,
                )

        # --- Packs / Wind -> Shelly Fan Plug + GUI ---
        if (
            "packs_on" in data
            or "pack1_on" in data
            or "pack2_on" in data
        ):
            if "pack1_on" in data or "pack2_on" in data:
                p1 = bool(data.get("pack1_on", False))
                p2 = bool(data.get("pack2_on", False))
            else:
                p1 = p2 = bool(data.get("packs_on"))
            packs_on = p1 or p2
            self.door.set_packs_status(p1, p2)
            self.system.append_log(
                f"[WIND] PACK1={'ON' if p1 else 'OFF'} "
                f"PACK2={'ON' if p2 else 'OFF'} -> Shelly Fan"
            )
            control_fan(
                packs_on,
                ip=str(getattr(config, "SHELLY_FAN_IP", "") or ""),
            )

        # --- Pack Flow Drehschalter LO / NORM / HI ---
        if "pack_flow" in data or "pack_flow_label" in data:
            label = data.get("pack_flow_label")
            flow = data.get("pack_flow")
            self.door.set_pack_flow(label if label else flow)
            shown = (
                str(label).upper()
                if label
                else {0: "LO", 1: "NORM", 2: "HI"}.get(
                    int(flow) if flow is not None else -1, str(flow)
                )
            )
            msg = f"[PACK FLOW] Drehschalter: {shown}"
            print(msg, flush=True)
            self.system.append_log(msg)

        # --- X-Bleed SHUT / AUTO / OPEN ---
        if "xbleed" in data or "xbleed_label" in data:
            xb = data.get("xbleed_label") or data.get("xbleed")
            msg = f"[XBLEED] Drehschalter: {xb}"
            print(msg, flush=True)
            self.system.append_log(msg)

        # --- AIR COND Temperature Selectors (0..1 -> %) ---
        air_keys = (
            ("air_cond_ckpt", "Cockpit"),
            ("air_cond_fwd", "FWD Cabin"),
            ("air_cond_aft", "AFT Cabin"),
        )
        if any(k in data for k, _ in air_keys):
            vals: dict[str, float | None] = {
                "air_cond_ckpt": None,
                "air_cond_fwd": None,
                "air_cond_aft": None,
            }
            for key, label in air_keys:
                if key not in data or data.get(key) is None:
                    continue
                try:
                    raw = max(0.0, min(1.0, float(data[key])))
                except (TypeError, ValueError):
                    continue
                vals[key] = raw
                pct = int(round(raw * 100))
                msg = f"[AIR COND] {label} Temp Regler auf {pct}%"
                print(msg, flush=True)
                self.system.append_log(msg)
            self.door.set_air_cond_status(
                vals["air_cond_ckpt"],
                vals["air_cond_fwd"],
                vals["air_cond_aft"],
            )

        # --- Komplettes AIR COND Panel (Switches + Annun) ---
        if data.get("air_cond_panel"):
            sw = data.get("switches") or {}
            if sw:
                on_list = [k for k, v in sw.items() if v]
                msg = (
                    f"[AIR COND PANEL] Switches ON: "
                    f"{', '.join(on_list) if on_list else '—'}"
                )
                print(msg, flush=True)
                self.system.append_log(msg)
            if "annun_sr" in data:
                self.system.append_log(
                    f"[AIR COND PANEL] Annun SR mask={data.get('annun_sr')}"
                )

        # --- COM1 Active / STBY (Grün=exakt, Rot=nah) ---
        if (
            "com1" in data
            or "com1_active" in data
            or "com1_stby" in data
        ):
            act = normalize_freq(
                data.get("com1_active", data.get("com1"))
            )
            stby = normalize_freq(data.get("com1_stby"))
            if act or stby:
                self.radio.set_com_radios(active=act, stby=stby)

        # Nur Dome/Status-Pakete Banner updaten
        if "dome_lt" not in data and "int_lt" not in data and "status" not in data:
            if (
                "packs_on" in data
                or "pack1_on" in data
                or "pack2_on" in data
                or "pack_flow" in data
                or "pack_flow_label" in data
                or "xbleed" in data
                or "xbleed_label" in data
                or "air_cond_panel" in data
                or "com1" in data
                or "air_cond_ckpt" in data
                or "air_cond_fwd" in data
                or "air_cond_aft" in data
            ):
                return

        mode, title, sub, dome_lt = derive_door_status(data)
        self._fenix_mode = mode
        self.door.banner.apply_mode(mode, title, sub)
        self.door_saver.set_door_mode(mode in ("dnd", "flight", "board"))
        if dome_lt is not None:
            log_map = {
                0: "Fenix-UDP: 0 -> DOME OFF (Standby / Licht aus)",
                1: "Fenix-UDP: 1 -> DOME DIM (Cockpit Dimmed / Flight)",
                2: "Fenix-UDP: 2 -> DOME BRT (Boarding / Preparation)",
            }
            self.system.append_log(log_map.get(dome_lt, f"Fenix-UDP: dome_lt={dome_lt}"))
        else:
            self.system.append_log(f"Fenix-UDP: {mode} · {title}")
        self.door.set_footer(f"Fenix: {title}")

        if dome_lt is not None and getattr(
            config,
            "FENIX_DOME_CONTROLS_SHELLY",
            getattr(config, "FENIX_INT_LT_CONTROLS_SHELLY", True),
        ):
            lamps_on = dome_lt >= 1
            self.control_shelly(config.SHELLY_IP, turn_on=lamps_on)

        if self.night_mode is not None and mode in ("dnd", "flight", "board"):
            self.night_mode.wake_temporarily()

    def control_shelly(self, ip: str, turn_on: bool) -> None:
        """
        Non-blocking Shelly Gen2/Gen3 Switch.Set (1s Timeout, Daemon-Thread).
        Zusätzlich ShellyWorker für UI-State-Sync.
        """
        if getattr(config, "OFFLINE_TEST_MODE", False):
            return
        try:
            host = ip or config.SHELLY_IP
            if host and host != self.shelly.ip:
                self.shelly.ip = host
            shelly_http_fire_forget(host, bool(turn_on), timeout_s=1.0)
            self.shelly_worker.set_light_requested.emit(bool(turn_on))
            self.system.append_log(
                f"Shelly {host}: Lampen {'AN' if turn_on else 'AUS'} (DOME)"
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("control_shelly: %s", exc)

    # Alias für ältere Hooks
    @Slot(object)
    def on_fenix_udp(self, payload: object) -> None:
        if isinstance(payload, dict):
            self.update_fenix_status(payload)

    @Slot()
    def enter_door_saver(self) -> None:
        if self._saver_active:
            return
        self._saver_active = True
        self.camera.stop_camera()
        self._refresh_door_mode()
        self.door_saver.update_clock()
        self.stack.setCurrentWidget(self.door_saver)
        try:
            if config.camera_url_ready():
                self.door_saver.start_camera()
        except Exception:  # noqa: BLE001
            pass

    @Slot()
    def wake_from_saver(self) -> None:
        if not self._saver_active:
            if getattr(config, "DOOR_SAVER_ENABLED", True):
                self.idle_timer.start()
            return
        self._saver_active = False
        try:
            self.door_saver.stop_camera()
        except Exception:  # noqa: BLE001
            pass
        self.stack.setCurrentWidget(self.control_page)
        if self.tabs.currentWidget() is self.camera:
            self.camera.start_camera()
        self.sound.play_click()
        if getattr(config, "DOOR_SAVER_ENABLED", True):
            self.idle_timer.start()
        self.door.set_footer("Control Panel aktiv")

    def _refresh_door_mode(self) -> None:
        # Fenix-UDP hat Vorrang vor lokalem PC/MSFS-Heuristik
        if self._fenix_mode is not None:
            return
        if is_localhost(config.PC_IP):
            active = bool(self._msfs_live)
        else:
            active = bool(self._pc_online or self._msfs_live)
        self.door.set_flight_active(active)
        self.door_saver.set_door_mode(active)

    def _show_desktop(self) -> None:
        """Vollbild verlassen → Desktop/Taskleiste erreichbar (ohne App zu beenden)."""
        try:
            QApplication.restoreOverrideCursor()
        except Exception:  # noqa: BLE001
            pass
        self.setCursor(Qt.ArrowCursor)
        if self.isFullScreen():
            self.showNormal()
        self.setWindowFlag(Qt.FramelessWindowHint, False)
        self.show()
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            if self._compact:
                self.resize(geo.width(), max(320, geo.height() - 40))
                self.move(geo.left(), geo.top())
            else:
                self.resize(config.WINDOW_WIDTH, config.WINDOW_HEIGHT)
                frame = self.frameGeometry()
                frame.moveCenter(geo.center())
                self.move(frame.topLeft())
        self.door.set_footer("Desktop-Modus — App mit „Beenden“ schließen")

    def _leave_fullscreen_or_quit(self) -> None:
        if self.isFullScreen():
            self._show_desktop()
        else:
            self.close()

    def _init_workers(self) -> None:
        self.ping_worker = PingWorker(config.PC_IP)
        self.ping_thread = start_worker(self.ping_worker)
        self.ping_worker.result.connect(self.on_ping_result)

        self.shelly_worker = ShellyWorker(self.shelly)
        self.shelly_thread = start_worker(self.shelly_worker)
        self.shelly_worker.state_changed.connect(self.on_light_state)
        self.shelly_worker.error.connect(self.on_shelly_error)

        self.wol_worker = WolWorker(config.PC_MAC, config.PC_IP)
        self.wol_thread = start_worker(self.wol_worker)
        self.wol_worker.sent.connect(self.on_wol_sent)

        self.metar_worker = MetarWorker(config.METAR_ICAO)
        self.metar_thread = start_worker(self.metar_worker)
        self.metar_worker.result.connect(self.on_metar_text)
        self.metar_worker.error.connect(self.on_metar_text)

        self.flight_worker = FlightDataThread()
        self.flight_thread = start_worker(self.flight_worker)
        self.flight_worker.updated.connect(self.on_flight_data)

        user = get_simbrief_username(config.SIMBRIEF_USERNAME)
        self.simbrief_worker = SimBriefWorker(user)
        self.simbrief_thread = start_worker(self.simbrief_worker)
        self.simbrief_worker.result.connect(self.on_simbrief)
        self.simbrief_worker.error.connect(
            lambda m: self.simbrief.footer.setText(str(m))
        )

        self.route_metar_worker = RouteMetarWorker()
        self.route_metar_thread = start_worker(self.route_metar_worker)
        self.route_metar_worker.result.connect(self.on_route_metar)

        self.vatsim_worker = VatsimWorker(getattr(config, "VATSIM_CALLSIGN", ""))
        self.vatsim_thread = start_worker(self.vatsim_worker)
        self.vatsim_worker.result.connect(self.on_vatsim)

        self.stats_worker = SystemStatsWorker()
        self.stats_thread = start_worker(self.stats_worker)
        self.stats_worker.result.connect(self.on_system_stats)

        self.shelly_ping_worker = ShellyPingWorker(config.SHELLY_IP)
        self.shelly_ping_thread = start_worker(self.shelly_ping_worker)
        self.shelly_ping_worker.result.connect(self.on_shelly_latency)

        self.discovery_worker = NetworkDiscoveryWorker()
        self.discovery_thread = start_worker(self.discovery_worker)
        self.discovery_worker.progress.connect(self.on_discovery_progress)
        self.discovery_worker.finished_result.connect(self.on_discovery_result)
        self.discovery_worker.error.connect(self.on_discovery_error)

        self.usb_light_signal.connect(self.request_light)
        self.usb_connection_signal.connect(self.on_panel_connection)

    def _init_tts(self) -> None:
        if not getattr(config, "TTS_ENABLED", False):
            return
        self.tts_worker = TtsWorker(language=getattr(config, "TTS_VOICE_LANGUAGE", "en"))
        self.tts_thread = start_worker(self.tts_worker)
        # COM/SAPI5 im Worker-Thread initialisieren + Beep-Test
        QMetaObject.invokeMethod(
            self.tts_worker, "prepare", Qt.ConnectionType.QueuedConnection
        )

    def _speak(self, text: str) -> None:
        if self.tts_worker is None or not text:
            return
        self.tts_worker.speak_requested.emit(text)

    def _announce(self, play_sound, text: str, delay_ms: int = 400) -> None:
        """Chime/Powerdown zuerst, danach TTS (nicht blockierend)."""
        try:
            play_sound()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Sound Fehler: %s", exc)
        QTimer.singleShot(delay_ms, lambda: self._speak(text))

    def _init_usb(self) -> None:
        local_usb = config.USB_LOCAL_ENABLED and not config.USB_ON_MAIN_PC
        if not local_usb:
            self.usb_listener = None
            return
        try:
            self.usb_listener = UsbPanelListener(
                on_light_change=lambda on: self.usb_light_signal.emit(on),
                on_connection_change=lambda ok: self.usb_connection_signal.emit(ok),
            )
            self.usb_listener.start()
        except Exception:  # noqa: BLE001
            self.usb_listener = None

    def _init_status_sync(self) -> None:
        if not config.STATUS_SYNC_LISTEN:
            return
        try:
            self.status_sync = StatusSyncHub(self)
            self.status_sync.light_received.connect(self.on_remote_light)
            self.status_sync.panel_received.connect(self.on_panel_connection)
            self.status_sync.start()
            self.door.set_footer(f"UDP-Sync :{config.STATUS_SYNC_PORT}")
        except Exception as exc:  # noqa: BLE001
            self.status_sync = None
            self.door.set_footer(f"UDP-Sync Fehler: {exc}")

    def _init_fenix_control_monitor(self) -> None:
        """Zeigt Fenix Control offen/zu und koppelt die Standalone-Bridge."""
        self.fenix_ctrl_timer = QTimer(self)
        self.fenix_ctrl_timer.setInterval(
            int(getattr(config, "FENIX_CONTROL_POLL_MS", 2000))
        )
        self.fenix_ctrl_timer.timeout.connect(self._poll_fenix_control)
        self.fenix_ctrl_timer.start()
        QTimer.singleShot(200, self._poll_fenix_control)

    def _poll_fenix_control(self) -> None:
        st = probe_fenix_control()
        self.door.set_fenix_control_status(st.running, st.detail)
        self.system.set_fenix_control_status(st.running, st.detail)

        prefer_panel_only = bool(getattr(config, "PREFER_FENIX_CONTROL_UDP", False))
        changed = self._fenix_control_was_running is not st.running
        self._fenix_control_was_running = st.running

        # Bridge nur anstossen wenn noetig (kein Spam alle 2s)
        if not prefer_panel_only and getattr(config, "AUTO_START_LVAR_BRIDGE", True):
            from modules.lvar_bridge_launcher import is_bridge_running

            if not is_bridge_running():
                start_lvar_bridge()

        if not changed:
            return

        if st.running:
            if prefer_panel_only:
                stop_lvar_bridge()
            msg = (
                f"[FENIX CONTROL] OFFEN ({st.detail}) — "
                + (
                    "UDP vom Panel"
                    if prefer_panel_only
                    else "Status OK, DOME via Bridge+Panel"
                )
            )
            print(msg, flush=True)
            self.system.append_log(msg)
            self.door.set_footer(
                "Fenix Control OFFEN"
                + (" — Panel-UDP" if prefer_panel_only else " — Bridge aktiv")
            )
        else:
            if prefer_panel_only and getattr(config, "AUTO_START_LVAR_BRIDGE", True):
                start_lvar_bridge()
            msg = (
                "[FENIX CONTROL] GESCHLOSSEN — DOME ueber Standalone-Bridge"
            )
            print(msg, flush=True)
            self.system.append_log(msg)
            self.door.set_footer("Fenix Control ZU — Bridge Fallback")

    def _init_timers(self) -> None:
        self.clock_timer = QTimer(self)
        self.clock_timer.setInterval(1000)
        self.clock_timer.timeout.connect(self._tick_clocks)
        self.clock_timer.start()
        self._tick_clocks()

        self.ping_timer = QTimer(self)
        self.ping_timer.setInterval(config.PING_INTERVAL_MS)
        self.ping_timer.timeout.connect(lambda: self._invoke(self.ping_worker, "check_once"))
        self.ping_timer.start()
        QTimer.singleShot(150, lambda: self._invoke(self.ping_worker, "check_once"))

        self.shelly_poll_timer = QTimer(self)
        self.shelly_poll_timer.setInterval(config.SHELLY_POLL_INTERVAL_MS)
        self.shelly_poll_timer.timeout.connect(self._safe_shelly_refresh)
        if not getattr(config, "OFFLINE_TEST_MODE", False):
            self.shelly_poll_timer.start()

        self.flight_timer = QTimer(self)
        self.flight_timer.setInterval(config.FLIGHT_DATA_INTERVAL_MS)
        self.flight_timer.timeout.connect(lambda: self._invoke(self.flight_worker, "sample"))
        self.flight_timer.start()

        if config.METAR_ENABLED:
            self.metar_timer = QTimer(self)
            self.metar_timer.setInterval(config.METAR_INTERVAL_MS)
            self.metar_timer.timeout.connect(lambda: self._invoke(self.metar_worker, "fetch_once"))
            self.metar_timer.start()
            QTimer.singleShot(800, lambda: self._invoke(self.metar_worker, "fetch_once"))
        else:
            self.metar_timer = None

        if getattr(config, "SIMBRIEF_ENABLED", True):
            self.simbrief_timer = QTimer(self)
            self.simbrief_timer.setInterval(config.SIMBRIEF_INTERVAL_MS)
            self.simbrief_timer.timeout.connect(self._request_simbrief)
            self.simbrief_timer.start()
            QTimer.singleShot(1200, self._request_simbrief)
        else:
            self.simbrief_timer = None

        metar_min = int(getattr(config, "METAR_AUTO_REFRESH_MINUTES", 10))
        self.route_metar_timer = QTimer(self)
        self.route_metar_timer.setInterval(max(1, metar_min) * 60 * 1000)
        self.route_metar_timer.timeout.connect(self._request_route_metar)
        self.route_metar_timer.start()

        if getattr(config, "VATSIM_ENABLED", True):
            self.vatsim_timer = QTimer(self)
            self.vatsim_timer.setInterval(int(getattr(config, "VATSIM_INTERVAL_MS", 60000)))
            self.vatsim_timer.timeout.connect(self._request_vatsim)
            self.vatsim_timer.start()
            QTimer.singleShot(2000, self._request_vatsim)
        else:
            self.vatsim_timer = None

        self.stats_timer = QTimer(self)
        self.stats_timer.setInterval(int(getattr(config, "SYSTEM_STATS_INTERVAL_MS", 2000)))
        self.stats_timer.timeout.connect(
            lambda: self._invoke(self.stats_worker, "sample")
        )
        self.stats_timer.start()
        QTimer.singleShot(400, lambda: self._invoke(self.stats_worker, "sample"))

        self.shelly_ping_timer = QTimer(self)
        self.shelly_ping_timer.setInterval(
            int(getattr(config, "SHELLY_PING_INTERVAL_MS", 10000))
        )
        self.shelly_ping_timer.timeout.connect(
            lambda: self._invoke(self.shelly_ping_worker, "check_once")
        )
        if not getattr(config, "OFFLINE_TEST_MODE", False):
            self.shelly_ping_timer.start()

    def _start_network_scan(self) -> None:
        if not getattr(config, "DISCOVERY_ENABLED", True):
            self.system.set_status("Discovery deaktiviert")
            return
        self.system.set_scanning(True)
        self.system.append_log("Netzwerk-Scan gestartet…")
        self.system.set_status("Scan läuft…")
        self.discovery_worker.scan_requested.emit()

    @Slot(str)
    def on_discovery_progress(self, message: str) -> None:
        self.system.scan_status.setText(message)

    @Slot(str)
    def on_discovery_error(self, message: str) -> None:
        self.system.set_scanning(False)
        self.system.append_log(f"Discovery-Fehler: {message}")
        self.system.set_status(message)

    @Slot(object)
    def on_discovery_result(self, result: object) -> None:
        try:
            self.system.set_scanning(False)
            if not isinstance(result, DiscoveryResult):
                return
            self.system.apply_discovery(result)

            shelly_ip = result.primary_shelly_ip
            if shelly_ip:
                is_new = shelly_ip != self._known_shelly_ip
                self._apply_discovered_shelly(shelly_ip)
                if is_new:
                    msg = f"Neues Shelly erkannt: {shelly_ip}"
                    self.system.append_log(msg)
                    self.door.set_footer(msg)
                    if getattr(config, "DISCOVERY_TTS_ANNOUNCE", True):
                        self._speak("New Shelly device detected on network")

            pi_ip = result.primary_pi_ip
            if pi_ip:
                is_new_pi = pi_ip != self._known_pi_ip
                self._apply_discovered_pi(pi_ip)
                if is_new_pi:
                    self.system.append_log(f"Raspberry Pi erkannt: {pi_ip}")

            self.system.set_status(
                f"Scan fertig · Shelly {config.SHELLY_IP} · Pi {config.PI_DASHBOARD_IP}"
            )
        except Exception as exc:
            logging.getLogger(__name__).exception("Discovery-Result: %s", exc)

    def _apply_discovered_shelly(self, ip: str) -> None:
        config.SHELLY_IP = ip
        self.shelly.ip = ip
        self.shelly_ping_worker.host = ip
        self._known_shelly_ip = ip
        set_shelly_ip(ip)
        self._safe_shelly_refresh()

    def _apply_discovered_pi(self, ip: str) -> None:
        config.PI_DASHBOARD_IP = ip
        self._known_pi_ip = ip
        set_pi_dashboard_ip(ip)

    @Slot(object)
    def on_system_stats(self, stats: object) -> None:
        if isinstance(stats, SystemStats):
            self.system.update_stats(stats)

    @Slot(object)
    def on_shelly_latency(self, ms: object) -> None:
        latency = ms if isinstance(ms, (int, float)) else None
        self.system.set_shelly_latency(float(latency) if latency is not None else None)

    def _tick_clocks(self) -> None:
        self.door.update_clock()
        self.door_saver.update_clock()
        if self._last_ofp is not None:
            self.simbrief.tick_times(self._last_ofp, in_flight=self._in_flight)

    def _invoke(self, worker: object, method: str) -> None:
        QMetaObject.invokeMethod(worker, method, Qt.ConnectionType.QueuedConnection)

    def _click_then(self, action) -> None:
        self.sound.play_click()
        self._note_user_activity()
        action()

    def _safe_shelly_refresh(self) -> None:
        if getattr(config, "OFFLINE_TEST_MODE", False):
            return
        try:
            self.shelly_worker.refresh_requested.emit()
        except Exception as exc:  # noqa: BLE001
            self.door.set_footer(f"Shelly: {exc}")

    def _request_simbrief(self) -> None:
        user = self.simbrief.current_username()
        if not user:
            self.simbrief.footer.setText("Bitte SimBrief Username eingeben")
            return
        self.simbrief.footer.setText("OFP wird geladen…")
        self.simbrief_worker.set_username(user)
        self._invoke(self.simbrief_worker, "fetch_once")

    @Slot(str)
    def on_simbrief_load(self, username: str) -> None:
        self.sound.play_click()
        self._note_user_activity()
        user = (username or "").strip()
        if not user:
            self.simbrief.footer.setText("Bitte SimBrief Username eingeben")
            return
        set_simbrief_username(user)
        config.SIMBRIEF_USERNAME = user
        self.simbrief.footer.setText(f"Lade OFP für {user}…")
        self.simbrief_worker.set_username(user)
        self._invoke(self.simbrief_worker, "fetch_once")

    @Slot(str)
    def on_metar_text(self, text: str) -> None:
        self.door_saver.set_metar(text)

    @Slot(bool)
    def on_ping_result(self, online: bool) -> None:
        self._pc_online = online
        if online and self._pc_was_online is False:
            self.sound.play_chime()
        self._pc_was_online = online
        self.system.set_pc_status(online, config.PC_IP)
        self.flight.set_pc_online(online)
        if not self._msfs_live:
            self.system.set_msfs_status(
                False,
                "WARTE" if online else "STANDBY",
            )
        self._refresh_door_mode()

    def _on_open_keyboard(self) -> None:
        from modules.pi_osk import launch_on_screen_keyboard

        screen = QGuiApplication.primaryScreen()
        w = 800
        h_kb = 220
        if screen is not None:
            w = max(640, screen.size().width())
            h_kb = max(180, min(240, screen.size().height() // 2))

        ok, msg = launch_on_screen_keyboard(width=w, height=h_kb)
        self.door.set_footer(msg)
        if not ok:
            QMessageBox.information(self, "Bildschirmtastatur", msg)
            return

        # Platz für Tastatur unten: App in obere Hälfte, Vollbild zurück bei AUS
        if "EIN" in msg:
            try:
                QApplication.restoreOverrideCursor()
            except Exception:  # noqa: BLE001
                pass
            self.setCursor(Qt.ArrowCursor)
            if self.isFullScreen():
                self.showNormal()
            self.setWindowFlag(Qt.FramelessWindowHint, False)
            self.show()
            if screen is not None:
                geo = screen.geometry()
                self.setGeometry(geo.x(), geo.y(), geo.width(), max(200, geo.height() - h_kb))
            self.btn_osk.setText("Tastatur AUS")
        else:
            self.btn_osk.setText("Tastatur")
            # wieder Kiosk-Vollbild
            if bool(getattr(config, "FULLSCREEN_MODE", False)):
                self.setWindowFlag(Qt.FramelessWindowHint, True)
                self.show()
                self.showFullScreen()
                if getattr(config, "HIDE_CURSOR", False):
                    self.setCursor(Qt.BlankCursor)
                    QApplication.setOverrideCursor(Qt.BlankCursor)

    def _on_quit_app(self) -> None:
        reply = QMessageBox.question(
            self,
            "Home Cockpit beenden",
            "App wirklich schließen?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            QApplication.quit()

    @Slot(object)
    def on_flight_data(self, data: object) -> None:
        if isinstance(data, FlightData):
            self.flight.update_data(data)
            self._msfs_live = bool(data.connected)
            # Live-Countdown nur in der Luft (MSFS connected & not on ground)
            self._in_flight = bool(data.connected and not data.on_ground)
            if data.connected:
                self.system.set_msfs_status(True, f"LIVE {data.source.upper()}")
            else:
                self.system.set_msfs_status(
                    False,
                    "WARTE" if self._pc_online else "STANDBY",
                )
            self._refresh_door_mode()

    @Slot(object)
    def on_simbrief(self, ofp: object) -> None:
        if isinstance(ofp, SimBriefOfp):
            self._last_ofp = ofp
            self.simbrief.apply_ofp(ofp)
            self.simbrief.tick_times(ofp, in_flight=self._in_flight)
            # COM1 <-> OFP Frequenz-Match (Tab FUNK blinkt bei Treffer)
            freqs = collect_ofp_frequency_list(ofp) if ofp.raw_ok else []
            self.radio.set_ofp_frequencies(freqs)
            if ofp.raw_ok:
                self.system.append_log(
                    f"SimBrief OFP: {len(freqs)} Frequenzen fuer COM1-Match"
                )
                self.radio.prepare_route(ofp)
                self.route_metar_worker.set_airports(ofp.origin, ofp.destination)
                self._invoke(self.route_metar_worker, "fetch_once")
                if getattr(config, "VATSIM_ENABLED", True):
                    self._request_vatsim()

    def _request_route_metar(self) -> None:
        if self._last_ofp is None or not self._last_ofp.raw_ok:
            self.simbrief.footer.setText("Zuerst Flugplan laden")
            return
        self.simbrief.footer.setText("METAR wird geladen…")
        self.route_metar_worker.set_airports(
            self._last_ofp.origin, self._last_ofp.destination
        )
        self._invoke(self.route_metar_worker, "fetch_once")

    def _request_vatsim(self) -> None:
        if not getattr(config, "VATSIM_ENABLED", True):
            return
        if self._last_ofp is not None and self._last_ofp.raw_ok:
            self.vatsim_worker.set_airports(
                [self._last_ofp.origin, self._last_ofp.destination]
            )
            self.vatsim_worker.set_firs(self._last_ofp.fir_codes)
        else:
            self.vatsim_worker.set_airports([])
            self.vatsim_worker.set_firs([])
        self.vatsim_worker.set_callsign(getattr(config, "VATSIM_CALLSIGN", ""))
        self.radio.vatsim_status.setText("VATSIM Refresh…")
        self._invoke(self.vatsim_worker, "fetch_once")

    @Slot(object, object)
    def on_route_metar(self, dep: object, arr: object) -> None:
        d = dep if isinstance(dep, MetarInfo) else None
        a = arr if isinstance(arr, MetarInfo) else None
        self.simbrief.apply_metars(d, a)
        bits = []
        if d is not None:
            bits.append(f"{d.icao}:{d.category}")
        if a is not None:
            bits.append(f"{a.icao}:{a.category}")
        self.simbrief.footer.setText("METAR " + " · ".join(bits) if bits else "METAR —")
        # Screensaver: Departure-METAR
        if d is not None and d.raw:
            self.door_saver.set_metar(d.raw)

    @Slot(object)
    def on_vatsim(self, snap: object) -> None:
        if isinstance(snap, VatsimSnapshot):
            self.radio.apply_vatsim(snap)

    @Slot(bool)
    def on_panel_connection(self, connected: bool) -> None:
        self.door.set_footer(
            "Panel verbunden" if connected else "Panel getrennt"
        )

    @Slot(bool, str)
    def on_remote_light(self, on: bool, source: str) -> None:
        self._apply_light_ui(on, hint=f"Sync ({source})")
        self.door.set_footer(f"Licht von {source}")

    @Slot(bool)
    def on_light_state(self, on: bool) -> None:
        self._busy = False
        self._light_on = on
        self.door.set_footer(f"Licht {'AN' if on else 'AUS'} · Shelly {config.SHELLY_IP}")

    @Slot(str)
    def on_shelly_error(self, message: str) -> None:
        self._busy = False
        self.door.set_footer(message)

    @Slot(bool)
    def request_light(self, on: bool) -> None:
        if self._busy:
            return
        self._busy = True
        self.door.set_footer("Licht AN…" if on else "Licht AUS…")
        self.shelly_worker.set_light_requested.emit(on)

    @Slot()
    def on_master_power_on(self) -> None:
        # Chime + sofort TTS (PowerShell System.Speech im Worker-Thread)
        self._announce(self.sound.play_chime, config.TTS_MASTER_ON, delay_ms=200)
        self.door.set_footer("MASTER POWER: WoL + Licht AN…")
        self.wol_worker.wake_requested.emit()
        QTimer.singleShot(200, lambda: self.request_light(True))

    @Slot()
    def on_master_shutdown(self) -> None:
        confirm = QMessageBox.question(
            self,
            "COCKPIT OFF",
            "Cockpit ausschalten?\n\n• Shelly-Licht AUS\n"
            + (
                "• Shutdown an den PC senden\n"
                if config.PC_SHUTDOWN_ENABLED
                else ""
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return
        self._announce(self.sound.play_powerdown, config.TTS_MASTER_OFF, delay_ms=200)
        self.door.set_footer("COCKPIT OFF…")
        self.request_light(False)
        if config.PC_SHUTDOWN_ENABLED:
            ok = send_pc_command(config.PC_IP, config.PC_COMMAND_PORT, "shutdown")
            self.door.set_footer(
                "Shutdown gesendet" if ok else "Shutdown UDP fehlgeschlagen"
            )

    @Slot(bool)
    def on_wol_sent(self, ok: bool) -> None:
        self.door.set_footer(
            f"WoL → {config.PC_MAC}" if ok else "Wake-on-LAN fehlgeschlagen"
        )

    def closeEvent(self, event) -> None:  # noqa: N802
        for name in (
            "clock_timer",
            "ping_timer",
            "shelly_poll_timer",
            "flight_timer",
            "metar_timer",
            "idle_timer",
            "simbrief_timer",
            "route_metar_timer",
            "vatsim_timer",
            "stats_timer",
            "shelly_ping_timer",
        ):
            timer = getattr(self, name, None)
            if timer is not None:
                timer.stop()

        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

        if self.usb_listener is not None:
            try:
                self.usb_listener.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.status_sync is not None:
            try:
                self.status_sync.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.night_mode is not None:
            try:
                self.night_mode.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.fenix_udp is not None:
            try:
                self.fenix_udp.stop()
                self.fenix_udp.wait(1500)
            except Exception:  # noqa: BLE001
                pass
        try:
            self.camera.stop_camera()
            self.door_saver.stop_camera()
        except Exception:  # noqa: BLE001
            pass

        pairs = [
            (self.ping_worker, self.ping_thread),
            (self.shelly_worker, self.shelly_thread),
            (self.wol_worker, self.wol_thread),
            (self.metar_worker, self.metar_thread),
            (self.flight_worker, self.flight_thread),
            (self.simbrief_worker, self.simbrief_thread),
            (self.route_metar_worker, self.route_metar_thread),
            (self.vatsim_worker, self.vatsim_thread),
            (self.stats_worker, self.stats_thread),
            (self.shelly_ping_worker, self.shelly_ping_thread),
            (self.discovery_worker, self.discovery_thread),
        ]
        if self.tts_worker is not None and self.tts_thread is not None:
            pairs.append((self.tts_worker, self.tts_thread))
        for worker, thread in pairs:
            stop_worker(worker, thread, timeout_ms=3000)
        event.accept()
