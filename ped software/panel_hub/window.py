"""Panel Hub — Dark Mode, Zonen-Tabs (Pedestal / MIP / OHP)."""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.ui.tabs.sound_settings_tab import SoundSettingsTab
from panel_hub.speed_brake_cal_tab import SpeedBrakeCalTab
from panel_hub.throttle_live_test_tab import ThrottleLiveTestTab
from panel_hub.hub import HubStatus, PanelHub, PanelRow

# Dark theme
_BG = "#121212"
_BG_ELEV = "#1a1a1a"
_BG_CARD = "#222222"
_TEXT = "#e8e8e8"
_MUTED = "#9aa0a6"
_LINE = "#333333"
_ACCENT = "#4a9eff"
_OK = "#5bd075"
_WARN = "#f07178"

_STYLE = f"""
QMainWindow, QWidget#root {{
    background: {_BG};
    color: {_TEXT};
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}}
QLabel#title {{
    font-size: 24px;
    font-weight: 700;
    color: {_TEXT};
}}
QLabel#subtitle, QLabel#summary, QLabel#statusline {{
    font-size: 13px;
    color: {_MUTED};
}}
QLabel#summary {{
    font-size: 14px;
    font-weight: 600;
    color: {_TEXT};
}}
QPushButton {{
    background: {_BG_CARD};
    color: {_TEXT};
    border: 1px solid #444444;
    padding: 8px 16px;
    border-radius: 4px;
    font-weight: 600;
}}
QPushButton:hover {{ background: #2a2a2a; border-color: #555555; }}
QPushButton:pressed {{ background: #333333; }}
QTabWidget::pane {{
    border: 1px solid {_LINE};
    background: {_BG_ELEV};
    top: -1px;
    border-radius: 0 0 4px 4px;
}}
QTabBar::tab {{
    background: {_BG_CARD};
    color: {_MUTED};
    border: 1px solid {_LINE};
    padding: 9px 20px;
    margin-right: 3px;
    font-weight: 600;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
}}
QTabBar::tab:selected {{
    background: {_BG_ELEV};
    color: {_TEXT};
    border-bottom-color: {_BG_ELEV};
}}
QTabBar::tab:hover:!selected {{
    color: {_TEXT};
    background: #252525;
}}
QTableWidget {{
    background: {_BG_ELEV};
    color: {_TEXT};
    border: 1px solid {_LINE};
    gridline-color: {_LINE};
    selection-background-color: #2d3a4a;
    selection-color: {_TEXT};
    font-size: 13px;
    alternate-background-color: #1e1e1e;
}}
QHeaderView::section {{
    background: {_BG_CARD};
    color: {_MUTED};
    padding: 8px;
    border: none;
    border-bottom: 1px solid {_LINE};
    border-right: 1px solid {_LINE};
    font-weight: 700;
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 0.4px;
}}
QPlainTextEdit {{
    background: #0d0d0d;
    color: #c8d0d8;
    border: 1px solid {_LINE};
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 12px;
    selection-background-color: #2d3a4a;
}}
"""


class PanelHubWindow(QMainWindow):
    def __init__(self, hub: PanelHub, parent=None) -> None:
        super().__init__(parent)
        self._hub = hub
        self.setWindowTitle("Panel Hub")
        self.resize(1020, 780)
        self.setMinimumSize(800, 560)
        self.setStyleSheet(_STYLE)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)

        title_row = QHBoxLayout()
        title = QLabel("Panel Hub")
        title.setObjectName("title")
        title.setFont(QFont("Segoe UI", 22, QFont.Weight.Bold))
        title_row.addWidget(title)
        title_row.addStretch(1)
        self._active_panels = QLabel("0 Panels aktiv")
        self._active_panels.setObjectName("summary")
        title_row.addWidget(self._active_panels)
        layout.addLayout(title_row)

        self._status_msfs = QLabel("MSFS: …")
        self._status_bridge = QLabel("Bridge: …")
        self._status_mcdu = QLabel("MCDU: …")
        status_row = QHBoxLayout()
        for lab in (self._status_msfs, self._status_bridge, self._status_mcdu):
            lab.setObjectName("statusline")
            lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            status_row.addWidget(lab)
            status_row.addSpacing(28)
        status_row.addStretch(1)
        layout.addLayout(status_row)

        self._tabs = QTabWidget()
        layout.addWidget(self._tabs, 1)

        self._pedestal_tab, self._ped_table, self._ped_empty = self._build_zone_tab("pedestal")
        self._mip_tab, self._mip_table, self._mip_empty = self._build_zone_tab("mip")
        self._ohp_tab, self._ohp_table, self._ohp_empty = self._build_zone_tab("ohp")
        self._live_log_tab = self._build_live_log_tab()
        self._throttle_tab = ThrottleLiveTestTab(parent=self._tabs)
        self._speed_brake_tab = SpeedBrakeCalTab(hub=self._hub, base_dir=self._hub._base, parent=self._tabs)
        self._acp_tab = SoundSettingsTab(self._hub.settings, parent=self._tabs)

        self._tabs.addTab(self._pedestal_tab, "Pedestal")
        self._tabs.addTab(self._mip_tab, "MIP")
        self._tabs.addTab(self._ohp_tab, "OHP")
        self._tabs.addTab(self._live_log_tab, "Live-Log")
        self._tabs.addTab(self._throttle_tab, "Throttle Live Test")
        self._tabs.addTab(self._speed_brake_tab, "Speed Brake Kal.")
        self._tabs.addTab(self._acp_tab, tr("nav.sound"))
        self._tabs.currentChanged.connect(self._on_tab_changed)

        self._zone_tables: dict[str, tuple[QTableWidget, QLabel]] = {
            "pedestal": (self._ped_table, self._ped_empty),
            "mip": (self._mip_table, self._mip_empty),
            "ohp": (self._ohp_table, self._ohp_empty),
        }

        self._hub.rows_changed.connect(self._reload_tables)
        self._hub.status_changed.connect(self._on_status)
        self._hub.log_line.connect(self._append_log)

        self._on_status(self._hub.hub_status())
        self._reload_tables()
        QTimer.singleShot(0, self._on_tab_changed)

    def _build_zone_tab(self, zone: str) -> tuple[QWidget, QTableWidget, QLabel]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(8)

        hints = {
            "pedestal": "MCDU · RMP · ACP · TCAS · Door · WXR · Engine · ECAM · Speed",
            "mip": "Chrono · Autobrake · Flood Light (via CPT Door)",
            "ohp": "Hyd Fuel · AIR COND · LIGHT",
        }
        hint = QLabel(hints.get(zone, ""))
        hint.setObjectName("subtitle")
        layout.addWidget(hint)

        table = self._make_panel_table()
        empty = QLabel("Keine Panels in dieser Zone.")
        empty.setStyleSheet(f"color: {_MUTED}; font-size: 13px;")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout.addWidget(table, 1)
        layout.addWidget(empty)
        return page, table, empty

    def _make_panel_table(self) -> QTableWidget:
        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(
            ["Port", "Panel", "Status", "Hardware-SN", "Controller"]
        )
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.setShowGrid(True)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        return table

    def _build_live_log_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(8)

        hint = QLabel("Bridge- und Hardware-Ereignisse in Echtzeit")
        hint.setObjectName("subtitle")
        layout.addWidget(hint)

        actions = QHBoxLayout()
        btn_clear = QPushButton("Log leeren")
        btn_clear.clicked.connect(self._clear_log)
        actions.addWidget(btn_clear)
        actions.addStretch(1)
        layout.addLayout(actions)

        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(500)
        self._log.setPlaceholderText("Log…")
        self._log_pending: list[str] = []
        self._log_rate: dict[str, float] = {}
        self._log_flush = QTimer(self)
        self._log_flush.setInterval(120)
        self._log_flush.timeout.connect(self._flush_log)
        self._log_flush.start()
        layout.addWidget(self._log, 1)

        return page

    def _clear_log(self) -> None:
        self._log_pending.clear()
        self._log_rate.clear()
        self._log.clear()

    def _on_tab_changed(self, index: int = -1) -> None:
        if index < 0:
            index = self._tabs.currentIndex()
        sound_idx = self._tabs.indexOf(self._acp_tab)
        throttle_idx = self._tabs.indexOf(self._throttle_tab)
        spd_idx = self._tabs.indexOf(self._speed_brake_tab)
        if index == sound_idx:
            self._acp_tab.on_tab_shown()
        elif sound_idx >= 0:
            self._acp_tab.on_tab_hidden()
        if index == spd_idx:
            self._speed_brake_tab.on_tab_shown()
        elif spd_idx >= 0:
            self._speed_brake_tab.on_tab_hidden()
        if index != throttle_idx and throttle_idx >= 0:
            self._throttle_tab.on_tab_hidden()

    def _set_status_text(self, label: QLabel, text: str, *, ok: bool | None) -> None:
        label.setText(text)
        if ok is True:
            color = _OK
        elif ok is False:
            color = _WARN
        else:
            color = _MUTED
        label.setStyleSheet(f"color: {color}; font-size: 14px; font-weight: 700;")

    def _on_status(self, status: HubStatus) -> None:
        self._set_status_text(self._status_msfs, status.msfs_label, ok=status.msfs)
        self._set_status_text(
            self._status_bridge, status.bridge_label, ok=status.bridge if status.bridge else None
        )
        self._set_status_text(self._status_mcdu, status.mcdu_label, ok=status.mcdu)
        self._active_panels.setText(f"{status.active_count} Panels aktiv")
        self.setWindowTitle(
            f"Panel Hub — {status.active_count} Panel(s) aktiv"
        )

    def _reload_tables(self) -> None:
        all_rows = self._hub.panel_rows()
        for zone, (table, empty) in self._zone_tables.items():
            rows = [r for r in all_rows if r.zone == zone]
            table.setRowCount(len(rows))
            empty.setVisible(len(rows) == 0)
            for i, row in enumerate(rows):
                self._fill_row(table, i, row)

    def _fill_row(self, table: QTableWidget, index: int, row: PanelRow) -> None:
        items = [
            row.port or "—",
            row.panel or "—",
            row.status or "—",
            row.hardware_sn or "—",
            row.controller or "—",
        ]
        for col, text in enumerate(items):
            cell = QTableWidgetItem(str(text))
            cell.setForeground(QColor(_TEXT))
            if col in (0, 1):
                font = cell.font()
                font.setBold(True)
                cell.setFont(font)
            if col == 2:
                if row.active:
                    cell.setForeground(QColor(_OK))
                elif "Offline" in row.status or "Kein" in row.status:
                    cell.setForeground(QColor(_WARN))
                else:
                    cell.setForeground(QColor(_MUTED))
            table.setItem(index, col, cell)

    def _append_log(self, message: str, level: str = "info") -> None:
        prefix = {"ok": "OK", "warn": "WARN", "error": "ERR"}.get(level, "INFO")
        # Hochfrequenz-Spam (WXR-TILT / CAB / TCAS-DISP) im UI drosseln
        rate_key = message
        min_gap = 0.0
        if "PED-WXR/PED-WX-TILT" in message or "A_WR_TILT" in message:
            rate_key = "wxr-tilt"
            min_gap = 2.5
        elif message.startswith("CAB-Volume "):
            rate_key = "cab-vol"
            min_gap = 3.0
        elif "DISP >>> ATC-TCAS" in message or "Squawk-Sync → Panel" in message:
            rate_key = f"tcas-disp:{message[-12:]}"
            min_gap = 4.0
        elif "Sim >>> PED-WXR/" in message:
            rate_key = message.split("(", 1)[0].strip()
            min_gap = 1.2
        if min_gap > 0.0:
            now = time.monotonic()
            last = self._log_rate.get(rate_key, 0.0)
            if now - last < min_gap:
                return
            self._log_rate[rate_key] = now
        self._log_pending.append(f"[{prefix}] {message}")
        if len(self._log_pending) > 80:
            self._flush_log()

    def _flush_log(self) -> None:
        if not self._log_pending:
            return
        chunk = "\n".join(self._log_pending)
        self._log_pending.clear()
        self._log.appendPlainText(chunk)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._acp_tab.on_tab_hidden()
        self._throttle_tab.shutdown()
        self._speed_brake_tab.shutdown()
        self._hub.stop()
        super().closeEvent(event)
