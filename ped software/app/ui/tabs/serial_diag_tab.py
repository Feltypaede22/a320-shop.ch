"""Tab: Serial-Diagnose im kompakten Screenshot-Layout."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.services.serial_diag import SerialDiagEntry, SerialPanelState, ensure_serial_diag_hub


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3]


class _DiagLog(QPlainTextEdit):
    def __init__(self, *, color: str, min_height: int = 64, parent=None) -> None:
        super().__init__(parent)
        self._color = color
        self.setReadOnly(True)
        self.setMaximumBlockCount(1200)
        self.setMinimumHeight(min_height)
        self.setStyleSheet(
            "QPlainTextEdit {"
            "  background: #0d1721;"
            f"  color: {color};"
            "  font-family: 'Consolas', 'Courier New', monospace;"
            "  font-size: 10px;"
            "  border: 1px solid #1e3a52;"
            "  border-radius: 4px;"
            "}"
        )

    def append_entry(self, entry: SerialDiagEntry) -> None:
        line = f"{_fmt_time(entry.ts)} {entry.panel}"
        if entry.port:
            line += f"@{entry.port}"
        line += f"  {entry.text}"
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(self._color))
        cursor.insertText(line + "\n", fmt)
        if self.parent() and getattr(self.parent(), "_auto_scroll", True):
            self.ensureCursorVisible()


class SerialDiagTab(QWidget):
    def __init__(self, pcb_manager=None, bridge=None, parent=None) -> None:
        super().__init__(parent)
        self._auto_scroll = True
        self._paused = False
        self._pcb_manager = pcb_manager
        self._bridge = bridge
        self._hub = ensure_serial_diag_hub()
        self._panel_filters: dict[str, QCheckBox] = {}
        self._last_panel_names: tuple[str, ...] = ()

        self._title = QLabel()
        self._title.setObjectName("cardTitle")
        self._title.setStyleSheet(
            "font-size: 14px; font-weight: 600; color: #e0e8f0; padding: 2px 0;"
        )

        self._enable = QCheckBox()
        self._enable.toggled.connect(self._on_enable_toggled)

        self._panel_table = QTableWidget(0, 4)
        self._panel_table.setHorizontalHeaderLabels(["Panel", "COM", "Status", "RX/TX"])
        self._panel_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._panel_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._panel_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self._panel_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._panel_table.setMinimumHeight(70)
        self._panel_table.setMaximumHeight(112)
        self._panel_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._panel_table.setAlternatingRowColors(True)
        self._panel_table.verticalHeader().setVisible(False)
        self._panel_table.verticalHeader().setDefaultSectionSize(15)
        self._panel_table.setStyleSheet(
            "QTableWidget {"
            "  background: #0d1721;"
            "  color: #c9d1d9;"
            "  gridline-color: #1e3a52;"
            "  border: 1px solid #1e3a52;"
            "  border-radius: 4px;"
            "  alternate-background-color: #0f1c29;"
            "}"
            "QHeaderView::section {"
            "  background: #102235;"
            "  color: #8fb3d9;"
            "  border: 0;"
            "  padding: 2px 5px;"
            "}"
        )

        self._panel_filter_wrap = QWidget()
        self._panel_filter_row = QHBoxLayout(self._panel_filter_wrap)
        self._panel_filter_row.setContentsMargins(0, 0, 0, 0)
        self._panel_filter_row.setSpacing(6)

        self._trace_log = _DiagLog(color="#c9d1d9", min_height=84)
        self._rx_log = _DiagLog(color="#79c0ff", min_height=134)
        self._tx_log = _DiagLog(color="#3fb950", min_height=134)

        self._lbl_trace = QLabel("Verbindungs-Trace")
        self._lbl_rx = QLabel("RX (PC -> Panel)")
        self._lbl_tx = QLabel("TX (Panel -> PC)")
        for label in (self._lbl_trace, self._lbl_rx, self._lbl_tx):
            label.setStyleSheet("color: #9ab6cf; font-size: 11px; padding-top: 2px;")

        self._btn_clear_rx = QPushButton("RX löschen")
        self._btn_clear_rx.clicked.connect(lambda: self._clear_category("rx", self._rx_log))
        self._btn_clear_tx = QPushButton("TX löschen")
        self._btn_clear_tx.clicked.connect(lambda: self._clear_category("tx", self._tx_log))
        self._btn_clear_all = QPushButton("Alles löschen")
        self._btn_clear_all.clicked.connect(self._clear_all)

        self._btn_scroll = QPushButton("Auto Scroll: AN")
        self._btn_scroll.setCheckable(True)
        self._btn_scroll.setChecked(True)
        self._btn_scroll.toggled.connect(self._on_scroll_toggle)

        self._btn_pause = QPushButton("Anzeige pausieren")
        self._btn_pause.setCheckable(True)
        self._btn_pause.toggled.connect(self._on_pause_toggle)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self._enable)
        top.addWidget(self._title)
        top.addStretch()

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        bottom.addWidget(self._btn_clear_rx)
        bottom.addWidget(self._btn_clear_tx)
        bottom.addWidget(self._btn_clear_all)
        bottom.addStretch()
        bottom.addWidget(self._btn_scroll)
        bottom.addWidget(self._btn_pause)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        layout.addLayout(top)
        layout.addWidget(self._panel_table)
        layout.addWidget(self._panel_filter_wrap)
        layout.addWidget(self._lbl_trace)
        layout.addWidget(self._trace_log, stretch=2)
        layout.addWidget(self._lbl_rx)
        layout.addWidget(self._rx_log, stretch=2)
        layout.addWidget(self._lbl_tx)
        layout.addWidget(self._tx_log, stretch=2)
        layout.addLayout(bottom)

        self._hub.entry_added.connect(self._on_entry, Qt.ConnectionType.QueuedConnection)
        self._hub.panels_changed.connect(self._refresh_panels, Qt.ConnectionType.QueuedConnection)

        self.retranslate_ui()
        self._refresh_panels()
        if self._bridge is not None:
            self.bind_bridge(self._bridge)
        if self._pcb_manager is not None:
            self._pcb_manager.boards_changed.connect(
                self._refresh_panels,
                Qt.ConnectionType.QueuedConnection,
            )

    def on_tab_shown(self) -> None:
        self._refresh_panels()

    def retranslate_ui(self) -> None:
        self._title.setText(tr("serial_diag.title"))
        self._enable.setText(tr("serial_diag.enable"))
        self._btn_scroll.setText("Auto Scroll: AN" if self._auto_scroll else "Auto Scroll: AUS")
        self._btn_pause.setText("Anzeige fortsetzen" if self._paused else "Anzeige pausieren")
        headers = tr("serial_diag.panel_headers").split("|")
        if len(headers) == 4:
            self._panel_table.setHorizontalHeaderLabels(headers)

    def bind_bridge(self, bridge) -> None:
        if bridge is None:
            return
        self._bridge = bridge
        bridge.pcb_active_changed.connect(self._on_pcb_active, Qt.ConnectionType.QueuedConnection)
        bridge.state_changed.connect(self._refresh_panels, Qt.ConnectionType.QueuedConnection)

    def _bridge_running(self) -> bool:
        return bool(self._bridge is not None and self._bridge.is_running)

    def _hardware_online(self) -> dict[str, str]:
        online: dict[str, str] = {}
        if self._pcb_manager is None:
            return online
        for board in self._pcb_manager.boards:
            panel = (board.module_name or "").strip()
            port = (board.serial_port or "").strip().upper()
            if panel and board.usb_connected and port:
                online[panel] = port
        return online

    @Slot(bool)
    def _on_enable_toggled(self, checked: bool) -> None:
        self._hub.set_enabled(checked)
        if checked:
            self._reload_from_hub()

    @Slot(bool)
    def _on_scroll_toggle(self, checked: bool) -> None:
        self._auto_scroll = checked
        self._btn_scroll.setText("Auto Scroll: AN" if checked else "Auto Scroll: AUS")

    @Slot(bool)
    def _on_pause_toggle(self, checked: bool) -> None:
        self._paused = bool(checked)
        self._btn_pause.setText("Anzeige fortsetzen" if checked else "Anzeige pausieren")

    def _is_panel_visible(self, panel: str) -> bool:
        if not panel or not self._panel_filters:
            return True
        box = self._panel_filters.get(panel)
        if box is None:
            return True
        return box.isChecked()

    def _append_entry(self, entry: SerialDiagEntry) -> None:
        if self._paused or not self._is_panel_visible(entry.panel):
            return
        if entry.category == "rx":
            self._rx_log.append_entry(entry)
        elif entry.category == "tx":
            self._tx_log.append_entry(entry)
        else:
            self._trace_log.append_entry(entry)

    def _reload_from_hub(self) -> None:
        self._trace_log.clear()
        self._rx_log.clear()
        self._tx_log.clear()
        for category in ("connect", "ident", "rx", "tx", "wasm", "error"):
            for entry in self._hub.snapshot_buffer(category):
                self._append_entry(entry)
        self._refresh_panels()

    @Slot(object)
    def _on_entry(self, entry: SerialDiagEntry) -> None:
        self._append_entry(entry)

    @Slot(str, bool)
    def _on_pcb_active(self, board_id: str, active: bool) -> None:
        del board_id, active
        self._refresh_panels()

    def _rebuild_panel_filters(self, panel_names: tuple[str, ...]) -> None:
        while self._panel_filter_row.count():
            item = self._panel_filter_row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._panel_filters.clear()
        for panel in panel_names:
            box = QCheckBox(panel)
            box.setChecked(True)
            box.setStyleSheet("QCheckBox { color: #9ab6cf; font-size: 11px; }")
            box.toggled.connect(lambda _checked, _panel=panel: self._reload_from_hub())
            self._panel_filters[panel] = box
            self._panel_filter_row.addWidget(box)
        self._panel_filter_row.addStretch()

    @Slot()
    def _refresh_panels(self) -> None:
        hardware = self._hardware_online()
        bridge_live = self._bridge_running()
        snapshot = {state.panel: state for state in self._hub.snapshot_panels()}
        panel_names = set(snapshot.keys()) | set(hardware.keys())
        if self._pcb_manager is not None:
            panel_names |= {
                board.module_name
                for board in self._pcb_manager.boards
                if board.module_name
            }

        sorted_panels = tuple(sorted(panel_names))
        if sorted_panels != self._last_panel_names:
            self._last_panel_names = sorted_panels
            self._rebuild_panel_filters(sorted_panels)

        rows: list[tuple[str, str, bool, int, int]] = []
        for panel in sorted_panels:
            state = snapshot.get(panel, SerialPanelState(panel=panel))
            port = hardware.get(panel) or state.port
            online = panel in hardware or (state.online and bridge_live)
            rows.append((panel, port, online, state.rx_count, state.tx_count))

        self._panel_table.setRowCount(len(rows))
        for idx, (panel, port, online, rx_count, tx_count) in enumerate(rows):
            self._panel_table.setItem(idx, 0, QTableWidgetItem(panel))
            self._panel_table.setItem(idx, 1, QTableWidgetItem(port))
            status = "Verbunden" if online else "Offline"
            status_item = QTableWidgetItem(status)
            status_item.setForeground(QColor("#3fb950") if online else QColor("#8b949e"))
            self._panel_table.setItem(idx, 2, status_item)
            self._panel_table.setItem(idx, 3, QTableWidgetItem(f"RX {rx_count} | TX {tx_count}"))

    def _clear_category(self, category: str, log: _DiagLog) -> None:
        self._hub.clear(category)
        log.clear()

    def _clear_all(self) -> None:
        self._hub.clear()
        self._trace_log.clear()
        self._rx_log.clear()
        self._tx_log.clear()

    def notify_panel(
        self,
        panel: str,
        port: str,
        *,
        online: bool,
    ) -> None:
        self._hub.set_panel_online(panel, port=port, online=online)
