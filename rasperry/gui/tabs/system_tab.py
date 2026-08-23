"""Tab 6: SYSTEM / HEALTH – kompakt für 7″ / voll für Desktop."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import config
from gui.widgets.status import LedIndicator
from modules.discovery import DiscoveryResult
from modules.system_info import SystemStats


def _bar_color(kind: str) -> str:
    return {
        "ok": "#10B981",
        "warn": "#EAB308",
        "crit": "#EF4444",
    }.get(kind, "#64748B")


class SystemTab(QWidget):
    scan_clicked = Signal()
    kill_requested = Signal(int)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        compact: bool = False,
    ) -> None:
        super().__init__(parent)
        self._compact = compact
        self._blink_on = False
        self._crit_active = False
        self._blink = QTimer(self)
        self._blink.setInterval(500)
        self._blink.timeout.connect(self._toggle_blink)
        self._build()

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        root = QVBoxLayout(body)
        m = 6 if self._compact else 10
        root.setContentsMargins(m, m, m, m)
        root.setSpacing(4 if self._compact else 6)

        head = QHBoxLayout()
        title = QLabel("SYSTEM" if self._compact else "SYSTEM / HEALTH")
        title.setObjectName("Brand")
        if self._compact:
            title.setStyleSheet("font-size: 14px;")
        head.addWidget(title, 1)
        self.night_badge = QLabel("")
        self.night_badge.setObjectName("StatusHint")
        head.addWidget(self.night_badge, 0)
        root.addLayout(head)

        # Link-Status klar für 7″
        links = QFrame()
        links.setObjectName("ControlPanel")
        ll = QHBoxLayout(links)
        ll.setContentsMargins(6, 4, 6, 4)
        ll.setSpacing(4)
        self.msfs_card = self._mini("MSFS", "—")
        self.pc_card = self._mini("PC", "—")
        self.shelly_card = self._mini("SHELLY", "—")
        self.wifi_card = self._mini("WLAN", "—")
        for c in (self.msfs_card, self.pc_card, self.shelly_card, self.wifi_card):
            ll.addWidget(c[0], 1)
        root.addWidget(links)

        # Hardware
        mon = QFrame()
        mon.setObjectName("ControlPanel")
        ml = QVBoxLayout(mon)
        ml.setContentsMargins(6, 4, 6, 4)
        mt = QLabel("PI HARDWARE" if self._compact else "RASPBERRY PI HARDWARE-MONITOR")
        mt.setObjectName("PanelTitle")
        ml.addWidget(mt)

        cards = QHBoxLayout()
        cards.setSpacing(4)
        self.cpu_panel = self._gauge_card("CPU")
        self.ram_panel = self._gauge_card("RAM")
        self.temp_panel = self._value_card("TEMP")
        self.disk_panel = self._value_card("SD")
        for p in (self.cpu_panel, self.ram_panel, self.temp_panel, self.disk_panel):
            cards.addWidget(p["frame"], 1)
        ml.addLayout(cards)
        root.addWidget(mon)

        # Fenix kompakt als eine Zeile
        self.fenix_card = self._mini("FENIX", "—")
        if self._compact:
            fenix_row = QHBoxLayout()
            fenix_row.addWidget(self.fenix_card[0], 1)
            root.addLayout(fenix_row)
        else:
            extra = QHBoxLayout()
            # Platzhalter-Kompatibilität: fenix war früher in link-row
            dummy_w = self._mini("—", "—")
            extra.addWidget(self.fenix_card[0], 1)
            extra.addWidget(dummy_w[0], 1)
            root.addLayout(extra)

        # Discovery
        disc = QFrame()
        disc.setObjectName("ControlPanel")
        dl = QVBoxLayout(disc)
        dl.setContentsMargins(6, 4, 6, 4)
        dh = QHBoxLayout()
        dt = QLabel("NETZWERK" if self._compact else "NETZWERK-DIAGNOSE & AUTO-DISCOVERY")
        dt.setObjectName("PanelTitle")
        self.btn_scan = QPushButton("SCAN" if self._compact else "NETZWERK SCANNEN")
        self.btn_scan.setObjectName("BtnToggle")
        self.btn_scan.setMinimumHeight(32 if self._compact else 36)
        self.btn_scan.setToolTip("mDNS / Zeroconf + HTTP /shelly Subnetz-Scan")
        self.btn_scan.clicked.connect(self.scan_clicked.emit)
        dh.addWidget(dt, 1)
        dh.addWidget(self.btn_scan, 0)
        dl.addLayout(dh)

        self.shelly_row = self._device_row("Shelly")
        self.pi_row = self._device_row("Dieses Display" if self._compact else "Raspberry Pi Door Display")
        dl.addWidget(self.shelly_row["frame"])
        dl.addWidget(self.pi_row["frame"])

        self.scan_status = QLabel("Tippe SCAN")
        self.scan_status.setObjectName("StatusHint")
        self.scan_status.setWordWrap(True)
        dl.addWidget(self.scan_status)
        root.addWidget(disc)

        log_box = QFrame()
        log_box.setObjectName("InfoCard")
        llg = QVBoxLayout(log_box)
        llg.setContentsMargins(6, 4, 6, 4)
        lt = QLabel("LOG")
        lt.setObjectName("PanelTitle")
        llg.addWidget(lt)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setObjectName("NotesField")
        self.log.setMinimumHeight(48 if self._compact else 60)
        self.log.setMaximumHeight(90 if self._compact else 16777215)
        self.log.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        llg.addWidget(self.log, 1)
        root.addWidget(log_box, 1)

        self.status_label = QLabel("Bereit")
        self.status_label.setObjectName("Footer")
        root.addWidget(self.status_label)

        self.set_device_status(
            self.shelly_row, False, f"{config.SHELLY_IP}"
        )
        self.set_device_status(
            self.pi_row,
            True if self._compact else False,
            f"{getattr(config, 'PI_DASHBOARD_IP', '—')}",
        )

        scroll.setWidget(body)
        outer.addWidget(scroll)

    def _gauge_card(self, title: str) -> dict:
        frame = QFrame()
        frame.setObjectName("InfoCard")
        v = QVBoxLayout(frame)
        v.setContentsMargins(4, 4, 4, 4)
        t = QLabel(title)
        t.setObjectName("InfoTitle")
        val = QLabel("—")
        val.setObjectName("StatusValue")
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(0)
        bar.setTextVisible(False)
        bar.setMinimumHeight(8)
        bar.setMaximumHeight(10)
        v.addWidget(t)
        v.addWidget(val)
        v.addWidget(bar)
        return {"frame": frame, "title": t, "value": val, "bar": bar}

    def _value_card(self, title: str) -> dict:
        frame = QFrame()
        frame.setObjectName("InfoCard")
        v = QVBoxLayout(frame)
        v.setContentsMargins(4, 4, 4, 4)
        t = QLabel(title)
        t.setObjectName("InfoTitle")
        val = QLabel("—")
        val.setObjectName("StatusValue")
        hint = QLabel("")
        hint.setObjectName("StatusHint")
        v.addWidget(t)
        v.addWidget(val)
        v.addWidget(hint)
        return {"frame": frame, "title": t, "value": val, "hint": hint}

    def _mini(self, title: str, value: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setObjectName("InfoCard")
        v = QVBoxLayout(card)
        v.setContentsMargins(4, 4, 4, 4)
        t = QLabel(title)
        t.setObjectName("InfoTitle")
        val = QLabel(value)
        val.setObjectName("MetricMuted")
        val.setStyleSheet("font-size: 11px;" if self._compact else "font-size: 12px;")
        val.setWordWrap(True)
        v.addWidget(t)
        v.addWidget(val)
        return card, val

    def _device_row(self, title: str) -> dict:
        frame = QFrame()
        frame.setObjectName("InfoCard")
        hl = QHBoxLayout(frame)
        hl.setContentsMargins(6, 4, 6, 4)
        led = LedIndicator(size=12 if self._compact else 14)
        led.set_kind("unknown")
        name = QLabel(title)
        name.setObjectName("StatusValue")
        status = QLabel("—")
        status.setObjectName("StatusHint")
        status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        status.setWordWrap(True)
        hl.addWidget(led)
        hl.addWidget(name, 1)
        hl.addWidget(status, 1)
        return {"frame": frame, "led": led, "name": name, "status": status}

    def set_device_status(self, row: dict, online: bool, detail: str) -> None:
        row["led"].set_kind("on" if online else "off")
        prefix = "OK" if online else "NEIN"
        if self._compact:
            row["status"].setText(f"{prefix} {detail}")
        else:
            row["status"].setText(
                f"{'ONLINE' if online else 'OFFLINE'}  {detail}"
            )

    def set_scanning(self, active: bool) -> None:
        self.btn_scan.setEnabled(not active)
        self.scan_status.setText("Scan…" if active else "Tippe SCAN")

    def apply_discovery(self, result: DiscoveryResult) -> None:
        if result.shelly:
            d = result.shelly[0]
            self.set_device_status(self.shelly_row, True, d.ip)
        else:
            self.set_device_status(self.shelly_row, False, config.SHELLY_IP)

        if result.raspberry:
            d = result.raspberry[0]
            self.set_device_status(self.pi_row, True, d.ip)
        else:
            self.set_device_status(
                self.pi_row,
                True,
                getattr(config, "PI_DASHBOARD_IP", "—"),
            )

        for line in result.log[-8:]:
            self.append_log(line)
        self.scan_status.setText(
            f"Fertig: {len(result.shelly)} Shelly · {len(result.raspberry)} Pi"
        )

    def append_log(self, message: str) -> None:
        self.log.append(message)

    def update_stats(self, stats: SystemStats) -> None:
        cpu_kind = "ok"
        if stats.cpu_percent >= 90:
            cpu_kind = "crit"
        elif stats.cpu_percent >= 70:
            cpu_kind = "warn"

        temp = stats.temp_c
        if temp is None:
            temp_kind = "ok"
            temp_txt = "n/a"
        elif temp > 70:
            temp_kind = "crit"
            temp_txt = f"{temp:.0f}°"
        elif temp >= 60:
            temp_kind = "warn"
            temp_txt = f"{temp:.0f}°"
        else:
            temp_kind = "ok"
            temp_txt = f"{temp:.0f}°"

        bar_kind = temp_kind if temp_kind != "ok" else cpu_kind
        self._paint_gauge(
            self.cpu_panel,
            int(stats.cpu_percent),
            f"{stats.cpu_percent:.0f}%",
            bar_kind,
        )

        ram_kind = "ok"
        if stats.ram_percent > 90:
            ram_kind = "crit"
        elif stats.ram_percent >= 70:
            ram_kind = "warn"
        self._paint_gauge(
            self.ram_panel,
            int(stats.ram_percent),
            f"{stats.ram_percent:.0f}%",
            ram_kind,
        )

        color = _bar_color(temp_kind)
        self.temp_panel["value"].setText(temp_txt)
        self.temp_panel["value"].setStyleSheet(
            f"color: {color}; font-size: 13px; font-weight: 700;"
        )
        self.temp_panel["hint"].setText(
            "OK" if temp_kind == "ok" else ("WARM" if temp_kind == "warn" else "HOT")
        )

        if stats.disk_free_gb is None:
            self.disk_panel["value"].setText("n/a")
            self.disk_panel["hint"].setText("")
        else:
            self.disk_panel["value"].setText(f"{stats.disk_free_gb:.0f}G")
            self.disk_panel["hint"].setText("frei")
            self.disk_panel["value"].setStyleSheet(
                "color: #F1F5F9; font-size: 13px; font-weight: 600;"
            )

        if stats.wifi_rssi_dbm is None:
            self.wifi_card[1].setText("—")
        else:
            self.wifi_card[1].setText(f"{stats.wifi_rssi_dbm}")

        crit = bar_kind == "crit" or ram_kind == "crit" or temp_kind == "crit"
        self._set_crit_blink(crit)

    def _paint_gauge(self, panel: dict, value: int, text: str, kind: str) -> None:
        color = _bar_color(kind)
        panel["value"].setText(text)
        panel["value"].setStyleSheet(
            f"color: {color}; font-size: 12px; font-weight: 700;"
        )
        panel["bar"].setValue(max(0, min(100, value)))
        panel["bar"].setStyleSheet(
            f"""
            QProgressBar {{
                background: #0F172A;
                border: 1px solid #334155;
                border-radius: 3px;
            }}
            QProgressBar::chunk {{
                background-color: {color};
                border-radius: 2px;
            }}
            """
        )

    def _set_crit_blink(self, active: bool) -> None:
        if active and not self._crit_active:
            self._crit_active = True
            self._blink.start()
        elif not active and self._crit_active:
            self._crit_active = False
            self._blink.stop()
            self.temp_panel["value"].setVisible(True)
            self.ram_panel["value"].setVisible(True)

    def _toggle_blink(self) -> None:
        self._blink_on = not self._blink_on
        self.temp_panel["value"].setVisible(self._blink_on)
        self.ram_panel["value"].setVisible(True)

    def set_pc_status(self, online: bool, detail: str = "") -> None:
        short = detail.split(".")[-1] if detail else ""
        if self._compact:
            self.pc_card[1].setText("OK" if online else "NEIN")
        else:
            self.pc_card[1].setText(
                ("ONLINE" if online else "OFFLINE") + (f" {detail}" if detail else "")
            )
        if short and self._compact and online:
            self.pc_card[1].setText(f"OK .{short}")

    def set_msfs_status(self, live: bool, detail: str = "") -> None:
        if live:
            self.msfs_card[1].setText(detail or "LIVE")
        else:
            self.msfs_card[1].setText(detail or ("STANDBY" if self._compact else "OFFLINE"))

    def set_fenix_control_status(self, running: bool, detail: str = "") -> None:
        self.fenix_card[1].setText("OFFEN" if running else "ZU")

    def set_shelly_latency(self, ms: float | None) -> None:
        if ms is None:
            self.shelly_card[1].setText("—")
        else:
            self.shelly_card[1].setText(f"{ms:.0f}ms")

    def set_night_badge(self, active: bool) -> None:
        self.night_badge.setText("NACHT" if active else "")

    def set_status(self, message: str) -> None:
        self.status_label.setText(message)
