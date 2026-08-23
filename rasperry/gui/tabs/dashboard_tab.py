"""Dashboard-Tab: Tür-Banner, Master-Power, Status, Licht, METAR."""

from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import config
from gui.widgets.status import LedIndicator, StatusCard
from modules.network import is_localhost
from modules.system_info import SystemStats


class DoorBanner(QFrame):
    """Prominentes Tür-Status-Banner mit LED-Glow."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DoorBannerStandby")
        self.setFixedHeight(58)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 6, 14, 6)
        layout.setSpacing(12)

        self.led = LedIndicator(size=22)
        self.led.set_kind("on")

        text_col = QVBoxLayout()
        text_col.setSpacing(0)
        self.title = QLabel("COCKPIT STANDBY / READY")
        self.title.setObjectName("DoorBannerTitle")
        self.title.setAlignment(Qt.AlignCenter)
        self.sub = QLabel("DOOR DISPLAY  ·  SYSTEMS IDLE")
        self.sub.setObjectName("DoorBannerSub")
        self.sub.setAlignment(Qt.AlignCenter)
        text_col.addWidget(self.title)
        text_col.addWidget(self.sub)

        self.led_right = LedIndicator(size=22)
        self.led_right.set_kind("on")

        layout.addWidget(self.led, 0, Qt.AlignVCenter)
        layout.addLayout(text_col, 1)
        layout.addWidget(self.led_right, 0, Qt.AlignVCenter)

    def set_flight_active(self, active: bool) -> None:
        if active:
            self.setObjectName("DoorBannerFlight")
            self.title.setText("FLIGHT IN PROGRESS — DO NOT DISTURB")
            self.sub.setText("PC / MSFS ACTIVE  ·  PLEASE DO NOT ENTER")
            self.led.set_kind("off")       # rot
            self.led_right.set_kind("off")
        else:
            self.setObjectName("DoorBannerStandby")
            self.title.setText("COCKPIT STANDBY / READY")
            self.sub.setText("DOOR DISPLAY  ·  SYSTEMS IDLE")
            self.led.set_kind("on")        # grün
            self.led_right.set_kind("on")
        self.style().unpolish(self)
        self.style().polish(self)


class DashboardTab(QWidget):
    """Reiner View-Layer; Logik steckt in MainWindow/Workern."""

    light_on_clicked = Signal()
    light_off_clicked = Signal()
    light_toggle_clicked = Signal()
    wol_clicked = Signal()
    master_power_on_clicked = Signal()
    master_shutdown_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controls_visible = True
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 4)
        layout.setSpacing(4)

        self.door_banner = DoorBanner()
        layout.addWidget(self.door_banner)

        head = QHBoxLayout()
        brand = QLabel("HOME COCKPIT")
        brand.setObjectName("Brand")
        brand.setStyleSheet("font-size: 16px;")
        self.clock_local = QLabel("— LOCAL")
        self.clock_local.setObjectName("ClockLocal")
        self.clock_local.setAlignment(Qt.AlignRight)
        self.clock_utc = QLabel("— Z")
        self.clock_utc.setObjectName("ClockUtc")
        self.clock_utc.setAlignment(Qt.AlignRight)
        clocks = QVBoxLayout()
        clocks.setSpacing(0)
        clocks.addWidget(self.clock_local)
        clocks.addWidget(self.clock_utc)
        head.addWidget(brand, 1)
        head.addLayout(clocks, 0)
        layout.addLayout(head)

        # Master controls (große Touch-Targets)
        self.master_panel = QFrame()
        self.master_panel.setObjectName("ControlPanel")
        mp = QVBoxLayout(self.master_panel)
        mp.setContentsMargins(8, 6, 8, 6)
        mp.setSpacing(6)
        mt = QLabel("MASTER CONTROL")
        mt.setObjectName("PanelTitle")
        mp.addWidget(mt)
        mrow = QHBoxLayout()
        mrow.setSpacing(8)
        self.btn_master_on = QPushButton("MASTER POWER ON")
        self.btn_master_on.setObjectName("BtnMasterOn")
        self.btn_master_on.setMinimumHeight(52)
        self.btn_master_on.clicked.connect(self.master_power_on_clicked.emit)

        self.btn_master_off = QPushButton("COCKPIT OFF")
        self.btn_master_off.setObjectName("BtnMasterOff")
        self.btn_master_off.setMinimumHeight(52)
        self.btn_master_off.clicked.connect(self.master_shutdown_clicked.emit)

        if config.HIDE_CURSOR:
            self.btn_master_on.setCursor(Qt.BlankCursor)
            self.btn_master_off.setCursor(Qt.BlankCursor)

        mrow.addWidget(self.btn_master_on, 1)
        mrow.addWidget(self.btn_master_off, 1)
        mp.addLayout(mrow)
        layout.addWidget(self.master_panel)

        # Status cards
        self.status_section = QWidget()
        status_l = QVBoxLayout(self.status_section)
        status_l.setContentsMargins(0, 0, 0, 0)
        status_l.setSpacing(3)
        st = QLabel("SYSTEM STATUS")
        st.setObjectName("SectionTitle")
        status_l.addWidget(st)
        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        self.light_status = StatusCard("Beleuchtung")
        self.light_status.setFixedHeight(72)
        self.pc_status = StatusCard("Haupt-PC")
        self.pc_status.setFixedHeight(72)
        self.panel_status = StatusCard("Overhead Panel")
        self.panel_status.setFixedHeight(72)
        status_row.addWidget(self.light_status, 1)
        status_row.addWidget(self.pc_status, 1)
        status_row.addWidget(self.panel_status, 1)
        status_l.addLayout(status_row)
        layout.addWidget(self.status_section)

        # Detail controls (werden im Saver ausgeblendet über MainWindow)
        self.detail_controls = QWidget()
        detail = QVBoxLayout(self.detail_controls)
        detail.setContentsMargins(0, 0, 0, 0)
        detail.setSpacing(3)

        telem = QLabel("TELEMETRIE")
        telem.setObjectName("SectionTitle")
        detail.addWidget(telem)
        detail.addLayout(self._build_telemetry())

        ctrl = QLabel("STEUERUNG")
        ctrl.setObjectName("SectionTitle")
        detail.addWidget(ctrl)
        controls = QHBoxLayout()
        controls.setSpacing(6)
        controls.addWidget(self._build_light_panel(), 3)
        controls.addWidget(self._build_power_panel(), 2)
        detail.addLayout(controls)
        layout.addWidget(self.detail_controls)

        layout.addWidget(self._build_metar_bar())
        layout.addWidget(self._build_statusbar())

        self.light_status.set_state("—", "unknown", "Warte auf Shelly…")
        hint = "Localhost-Test" if is_localhost(config.PC_IP) else "Ping läuft…"
        self.pc_status.set_state(config.PC_IP, "unknown", hint)
        self.panel_status.set_state("Suche…", "unknown", config.USB_SERIAL_PORT)
        self.set_footer("Bereit")
        self.set_sim_standby()
        self.door_banner.set_flight_active(False)

    def _build_telemetry(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)

        sys_card = QFrame()
        sys_card.setObjectName("InfoCard")
        sys_card.setFixedHeight(52)
        sys_l = QVBoxLayout(sys_card)
        sys_l.setContentsMargins(8, 4, 8, 4)
        sys_l.setSpacing(1)
        t1 = QLabel("RPI / SYSTEM")
        t1.setObjectName("InfoTitle")
        self.sys_metrics = QLabel("CPU —%   TEMP —°C   RAM —%")
        self.sys_metrics.setObjectName("MetricMuted")
        sys_l.addWidget(t1)
        sys_l.addWidget(self.sys_metrics)

        net_card = QFrame()
        net_card.setObjectName("InfoCard")
        net_card.setFixedHeight(52)
        net_l = QVBoxLayout(net_card)
        net_l.setContentsMargins(8, 4, 8, 4)
        net_l.setSpacing(1)
        top = QHBoxLayout()
        t2 = QLabel("NETZWERK / SIM")
        t2.setObjectName("InfoTitle")
        self.sim_led = LedIndicator(size=12)
        top.addWidget(t2, 1)
        top.addWidget(self.sim_led, 0, Qt.AlignRight)
        self.net_ip_label = QLabel("Pi-IP: —")
        self.net_ip_label.setObjectName("StatusValue")
        self.net_ip_label.setStyleSheet("font-size: 12px;")
        self.sim_label = QLabel("Flight Sim: STANDBY")
        self.sim_label.setObjectName("InfoHint")
        net_l.addLayout(top)
        net_l.addWidget(self.net_ip_label)
        net_l.addWidget(self.sim_label)

        row.addWidget(sys_card, 3)
        row.addWidget(net_card, 2)
        return row

    def _build_light_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("ControlPanel")
        panel.setFixedHeight(86)
        v = QVBoxLayout(panel)
        v.setContentsMargins(8, 6, 8, 6)
        v.setSpacing(4)
        title = QLabel("LICHT")
        title.setObjectName("PanelTitle")
        v.addWidget(title)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_light_on = QPushButton("AN")
        self.btn_light_on.setObjectName("BtnOn")
        self.btn_light_on.setMinimumHeight(48)
        self.btn_light_on.clicked.connect(self.light_on_clicked.emit)
        self.btn_light_off = QPushButton("AUS")
        self.btn_light_off.setObjectName("BtnOff")
        self.btn_light_off.setMinimumHeight(48)
        self.btn_light_off.clicked.connect(self.light_off_clicked.emit)
        self.btn_light = QPushButton("TOGGLE")
        self.btn_light.setObjectName("BtnToggle")
        self.btn_light.setMinimumHeight(48)
        self.btn_light.clicked.connect(self.light_toggle_clicked.emit)
        if config.HIDE_CURSOR:
            for btn in (self.btn_light_on, self.btn_light_off, self.btn_light):
                btn.setCursor(Qt.BlankCursor)
        row.addWidget(self.btn_light_on, 1)
        row.addWidget(self.btn_light_off, 1)
        row.addWidget(self.btn_light, 1)
        v.addLayout(row)
        return panel

    def _build_power_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("ControlPanel")
        panel.setFixedHeight(86)
        v = QVBoxLayout(panel)
        v.setContentsMargins(8, 6, 8, 6)
        v.setSpacing(4)
        title = QLabel("SYSTEM-POWER")
        title.setObjectName("PanelTitle")
        v.addWidget(title)
        self.btn_wol = QPushButton("PC WoL")
        self.btn_wol.setObjectName("BtnWol")
        self.btn_wol.setMinimumHeight(48)
        if config.HIDE_CURSOR:
            self.btn_wol.setCursor(Qt.BlankCursor)
        self.btn_wol.clicked.connect(self.wol_clicked.emit)
        v.addWidget(self.btn_wol)
        return panel

    def _build_metar_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("MetarBar")
        bar.setFixedHeight(24)
        h = QHBoxLayout(bar)
        h.setContentsMargins(8, 0, 8, 0)
        self.metar_label = QLabel(f"METAR {config.METAR_ICAO}: —")
        self.metar_label.setObjectName("MetarText")
        h.addWidget(self.metar_label)
        return bar

    def _build_statusbar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("StatusBar")
        bar.setFixedHeight(22)
        h = QHBoxLayout(bar)
        h.setContentsMargins(8, 0, 8, 0)
        self.footer_left = QLabel("")
        self.footer_left.setObjectName("Footer")
        self.footer_right = QLabel("Status: Bereit")
        self.footer_right.setObjectName("FooterAccent")
        self.footer_right.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(self.footer_left, 1)
        h.addWidget(self.footer_right, 0)
        return bar

    def set_controls_visible(self, visible: bool) -> None:
        """Für Idle: Detailsteuerung ausblenden (Banner bleibt)."""
        self._controls_visible = visible
        self.master_panel.setVisible(visible)
        self.detail_controls.setVisible(visible)

    def update_clock(self) -> None:
        local = datetime.now().astimezone()
        utc = datetime.now(timezone.utc)
        self.clock_local.setText(f"{local.strftime('%H:%M:%S')}  LOCAL")
        self.clock_utc.setText(f"{utc.strftime('%H:%M:%S')}  Z")

    def set_footer(self, message: str) -> None:
        self.footer_left.setText(
            f"Shelly: {config.SHELLY_IP}  |  PC: {config.PC_IP}"
        )
        self.footer_right.setText(f"Status: {message}")

    def set_light_buttons_enabled(self, enabled: bool) -> None:
        self.btn_light.setEnabled(enabled)
        self.btn_light_on.setEnabled(enabled)
        self.btn_light_off.setEnabled(enabled)

    def set_system_stats(self, stats: SystemStats) -> None:
        temp = stats.temp_c
        if temp is None:
            temp_txt = "n/a"
            obj = "MetricMuted"
        else:
            temp_txt = f"{temp:.0f}°C"
            if temp >= config.CPU_TEMP_CRIT_C:
                obj = "MetricCrit"
            elif temp >= config.CPU_TEMP_WARN_C:
                obj = "MetricWarn"
            else:
                obj = "MetricOk"
        self.sys_metrics.setText(
            f"CPU {stats.cpu_percent:4.0f}%   TEMP {temp_txt:>5}   RAM {stats.ram_percent:4.0f}%"
        )
        self.sys_metrics.setObjectName(obj)
        self.sys_metrics.style().unpolish(self.sys_metrics)
        self.sys_metrics.style().polish(self.sys_metrics)

    def set_local_ip(self, ip: str) -> None:
        self.net_ip_label.setText(f"Pi-IP: {ip}")

    def set_sim_status(self, kind: str, detail: str) -> None:
        mapping = {
            "on": ("ONLINE", "on"),
            "off": ("OFFLINE", "off"),
            "standby": ("STANDBY", "standby"),
        }
        label, led = mapping.get(kind, ("—", "unknown"))
        self.sim_led.set_kind(led)
        self.sim_label.setText(f"MSFS: {label}  ({detail})")

    def set_sim_standby(self) -> None:
        self.set_sim_status("standby", "deaktiviert")

    def set_metar(self, text: str) -> None:
        self.metar_label.setText(text)

    def set_door_flight_active(self, active: bool) -> None:
        self.door_banner.set_flight_active(active)
