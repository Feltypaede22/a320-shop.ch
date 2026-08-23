"""Tab: Hardware-Diagnose — Scan, Connect, Backlight-Walk, LED-Sim."""
from __future__ import annotations

import json
import re

from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.models.mapping import ProjectConfig
from app.services.feltypaede_ecam_protocol import parse_input_mask
from app.services.hardware_diag import HardwareDiagService
from app.services.maq_rmp_protocol import parse_rmp_input_mask
from app.services.pcb_manager import PcbManager, SerialScanRow
from app.ui.dialogs.serial_scan_dialog import SerialScanDialog
from app.ui.widgets.log_panel import LogPanel


_IN_FIELD_RE = re.compile(r"IN([1-4])\s*:\s*([01]{8})", re.IGNORECASE)
_JSON_DEVICE_STATE_RE = re.compile(
    r'"device"\s*:\s*"([^"]+)"[^{}]*?"state"\s*:\s*("?true"?|"?false"?|[-+]?\d+)',
    re.IGNORECASE,
)
_IGNORED_JSON_INPUT_DEVICES = {
    "Backlight Brt",
    "Annunciator Brt",
}


class _ScanWorker(QThread):
    finished_scan = Signal(list)

    def __init__(self, manager: PcbManager, *, bridge_running: bool, parent=None) -> None:
        super().__init__(parent)
        self._manager = manager
        self._bridge_running = bridge_running

    def run(self) -> None:
        rows = self._manager.discover_serial_ports(
            probe=True,
            bridge_running=self._bridge_running,
        )
        self.finished_scan.emit(rows)


class HardwareDiagTab(QWidget):
    def __init__(
        self,
        pcb_manager: PcbManager,
        *,
        mappings: dict[str, ProjectConfig] | None = None,
        bridge_running_cb=None,
        bridge_stop_cb=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._pcb_manager = pcb_manager
        self._mappings = mappings or {}
        self._bridge_running_cb = bridge_running_cb or (lambda: False)
        self._bridge_stop_cb = bridge_stop_cb
        self._service = HardwareDiagService(
            parent=self,
            bridge_running_cb=self._bridge_running,
        )
        self._scan_rows: list[SerialScanRow] = []
        self._scan_worker: _ScanWorker | None = None
        self._led_bits: list[QCheckBox] = []
        self._last_input_mask_by_port: dict[str, int] = {}
        self._last_json_button_state: dict[tuple[str, str], int] = {}

        self._title = QLabel()
        self._title.setObjectName("cardTitle")
        self._hint = QLabel()
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet("color: #8aa0b5;")

        self._lbl_port = QLabel()
        self._lbl_panel = QLabel()
        self._lbl_walk = QLabel()
        self._lbl_led = QLabel()

        self._port_combo = QComboBox()
        self._panel_combo = QComboBox()

        self._btn_scan = QPushButton()
        self._btn_scan.clicked.connect(self._scan_ports)
        self._btn_scan_save = QPushButton()
        self._btn_scan_save.clicked.connect(self._open_serial_scan)
        self._btn_connect_all = QPushButton()
        self._btn_connect_all.clicked.connect(self._connect_all)
        self._btn_connect = QPushButton()
        self._btn_connect.clicked.connect(self._connect_selected)
        self._btn_disconnect = QPushButton()
        self._btn_disconnect.clicked.connect(self._disconnect_selected)
        self._btn_disconnect_all = QPushButton()
        self._btn_disconnect_all.clicked.connect(self._service.disconnect_all)

        self._btn_bl_on = QPushButton()
        self._btn_bl_on.clicked.connect(self._backlight_on)
        self._btn_bl_off = QPushButton()
        self._btn_bl_off.clicked.connect(self._backlight_off)
        self._btn_all_on = QPushButton()
        self._btn_all_on.clicked.connect(self._all_on)
        self._btn_all_off = QPushButton()
        self._btn_all_off.clicked.connect(self._service.all_backlight_off)

        self._bl_slider = QSlider(Qt.Orientation.Horizontal)
        self._bl_slider.setRange(0, 255)
        self._bl_slider.setValue(255)
        self._bl_value = QLabel("255")

        self._walk_ms = QSpinBox()
        self._walk_ms.setRange(0, 100)
        self._walk_ms.setSuffix(" ms")
        self._walk_ms.setValue(50)
        self._btn_walk_start = QPushButton()
        self._btn_walk_start.clicked.connect(self._start_walk)
        self._btn_walk_stop = QPushButton()
        self._btn_walk_stop.clicked.connect(self._service.stop_walk)

        self._btn_send_led = QPushButton()
        self._btn_send_led.clicked.connect(self._send_led_bits)
        self._btn_input_test = QPushButton()
        self._btn_input_test.clicked.connect(
            lambda: self._log.append("Input-Test aktiv — Tasten/Encoder jetzt prüfen.", "info")
        )

        self._assign_label = QLabel("Zuweisung (aktiv):")
        self._brightness_label = QLabel("Helligkeit (Firmware gesteuert)")
        self._diag_label = QLabel("Diagnose-Log:")
        for label in (self._lbl_walk,):
            label.setStyleSheet("background: transparent; color: #e8edf2;")

        for bit in range(32):
            box = QCheckBox(f"Bit {bit}")
            self._led_bits.append(box)

        self._status = QLabel()
        self._status.setObjectName("hwDiagStatus")
        self._status.setStyleSheet("background: transparent; color: #e8edf2;")
        self._log = LogPanel()

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 18, 20, 18)
        card_layout.setSpacing(10)
        self._title.hide()
        self._hint.hide()

        walk_row = QHBoxLayout()
        walk_row.setSpacing(8)
        walk_row.addWidget(self._lbl_walk)
        walk_row.addWidget(self._walk_ms)
        walk_row.addWidget(self._bl_slider, stretch=1)
        walk_row.addWidget(self._bl_value)
        card_layout.addLayout(walk_row)

        assign_combo_row = QHBoxLayout()
        assign_combo_row.setSpacing(8)
        assign_combo_row.addWidget(self._lbl_port)
        assign_combo_row.addWidget(self._port_combo, stretch=1)
        assign_combo_row.addWidget(self._lbl_panel)
        assign_combo_row.addWidget(self._panel_combo, stretch=1)
        assign_combo_row.addWidget(self._btn_scan)
        card_layout.addLayout(assign_combo_row)

        action_tabs = QHBoxLayout()
        action_tabs.setSpacing(6)
        action_tabs.addWidget(self._btn_connect)
        action_tabs.addWidget(self._btn_bl_on)
        action_tabs.addWidget(self._btn_walk_start)
        action_tabs.addWidget(self._btn_send_led)
        action_tabs.addWidget(self._btn_input_test)
        action_tabs.addStretch()
        card_layout.addLayout(action_tabs)

        control_row = QHBoxLayout()
        control_row.setSpacing(8)
        control_row.addWidget(self._btn_disconnect)
        control_row.addWidget(self._btn_bl_off)
        control_row.addWidget(self._btn_all_on)
        control_row.addWidget(self._btn_all_off)
        control_row.addWidget(self._btn_walk_stop)
        control_row.addStretch()
        card_layout.addLayout(control_row)

        card_layout.addWidget(self._status)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addWidget(card)
        layout.addWidget(self._log, stretch=1)

        controls = [
            self._port_combo,
            self._panel_combo,
            self._walk_ms,
            self._btn_scan,
            self._btn_scan_save,
            self._btn_connect_all,
            self._btn_connect,
            self._btn_disconnect,
            self._btn_disconnect_all,
            self._btn_bl_on,
            self._btn_bl_off,
            self._btn_all_on,
            self._btn_all_off,
            self._btn_walk_start,
            self._btn_walk_stop,
            self._btn_send_led,
            self._btn_input_test,
        ]
        for widget in controls:
            widget.setMinimumHeight(30)

        for box in self._led_bits:
            box.hide()

        self._btn_scan_save.hide()
        self._btn_connect_all.hide()
        self._btn_disconnect_all.hide()
        self._status.setStyleSheet("")

        self._bl_slider.valueChanged.connect(self._on_bl_changed)
        self._service.log.connect(self._on_log, Qt.ConnectionType.QueuedConnection)
        self._service.session_changed.connect(self._update_status, Qt.ConnectionType.QueuedConnection)
        self._service.rx_line.connect(self._on_rx, Qt.ConnectionType.QueuedConnection)

        self.retranslate_ui()
        self._refresh_port_combo()
        self._refresh_panel_combo()

    def retranslate_ui(self) -> None:
        self._title.setText(tr("hw_diag.title"))
        self._hint.setText(tr("hw_diag.hint"))
        self._lbl_port.setText(tr("panel_live.port"))
        self._lbl_panel.setText(tr("panel_live.panel"))
        self._btn_scan.setText(tr("hw_diag.scan"))
        self._btn_connect.setText("Verbinden")
        self._btn_disconnect.setText("Trennen")
        self._btn_bl_on.setText("LED Test")
        self._btn_bl_off.setText("LED AUS")
        self._btn_all_on.setText("Display Test")
        self._btn_all_off.setText("Display AUS")
        self._lbl_walk.setText("LED Walk-Geschwindigkeit:")
        self._btn_walk_start.setText("LED Walk (ALLE)")
        self._btn_walk_stop.setText("Walk Stop")
        self._btn_send_led.setText("Input Test")
        self._btn_input_test.setText("Input Test")
        self._log.set_title(tr("hw_diag.log"))
        self._update_status()

    def on_tab_shown(self) -> None:
        if not self._bridge_running():
            from app.services.serial_devices import clear_live_port_registry

            clear_live_port_registry()
        self._refresh_panel_combo()
        if not self._scan_rows:
            self._scan_ports()

    def set_mappings(self, mappings: dict[str, ProjectConfig]) -> None:
        self._mappings = mappings
        self._refresh_panel_combo()

    @Slot(str, str)
    def _on_log(self, message: str, level: str) -> None:
        self._log.append(message, level)

    @Slot(str, str)
    def _on_rx(self, port: str, line: str) -> None:
        if line.startswith("MUX") or line.startswith("STATE:"):
            return
        self._detect_button_input(port, line)
        self._log.append(f"RX {port}: {line}", "info")

    @Slot()
    def _update_status(self) -> None:
        sessions = self._service.sessions
        active_ports = {s.port for s in sessions}
        self._last_input_mask_by_port = {
            port: mask
            for port, mask in self._last_input_mask_by_port.items()
            if port in active_ports
        }
        self._last_json_button_state = {
            (port, name): state
            for (port, name), state in self._last_json_button_state.items()
            if port in active_ports
        }
        if sessions:
            names = ", ".join(f"{s.port}({s.panel})" for s in sessions)
            self._status.setText(tr("hw_diag.connected", ports=names))
        else:
            self._status.setText(tr("panel_live.disconnected"))

    def _on_bl_changed(self, value: int) -> None:
        self._bl_value.setText(str(value))

    def _bridge_running(self) -> bool:
        try:
            return bool(self._bridge_running_cb())
        except Exception:
            return False

    def _refresh_port_combo(self) -> None:
        current = self._port_combo.currentData()
        self._port_combo.clear()
        self._port_combo.addItem(tr("panel_live.choose_port"), "")
        for row in self._scan_rows:
            label = row.port
            if row.panel:
                label += f" — {row.panel}"
            self._port_combo.addItem(label, row.port)
        for board in self._pcb_manager.boards:
            if board.serial_port and self._port_combo.findData(board.serial_port) < 0:
                self._port_combo.addItem(
                    f"{board.serial_port} ({board.module_name})",
                    board.serial_port,
                )
        if current:
            idx = self._port_combo.findData(current)
            if idx >= 0:
                self._port_combo.setCurrentIndex(idx)

    def _refresh_panel_combo(self) -> None:
        self._panel_combo.clear()
        self._panel_combo.addItem(tr("panel_live.choose_panel"), "")
        seen: set[str] = set()
        for board in self._pcb_manager.boards:
            if board.module_name and board.module_name not in seen:
                seen.add(board.module_name)
                self._panel_combo.addItem(
                    f"{board.name} ({board.module_name})",
                    board.module_name,
                )
        for key in self._mappings:
            if key not in seen:
                seen.add(key)
                self._panel_combo.addItem(key, key)

    def _scan_ports(self) -> None:
        if self._bridge_running():
            self._log.append(tr("hw_diag.bridge_running"), "warn")
        if self._scan_worker and self._scan_worker.isRunning():
            return
        self._btn_scan.setEnabled(False)
        self._log.append(tr("panel_live.scanning"), "info")
        self._scan_worker = _ScanWorker(
            self._pcb_manager,
            bridge_running=self._bridge_running(),
            parent=self,
        )
        self._scan_worker.finished_scan.connect(self._on_scan_done)
        self._scan_worker.finished.connect(self._scan_worker.deleteLater)
        self._scan_worker.start()

    @Slot(list)
    def _on_scan_done(self, rows: list) -> None:
        self._scan_worker = None
        self._scan_rows = list(rows)
        self._btn_scan.setEnabled(True)
        self._refresh_port_combo()
        if rows:
            self._log.append(tr("panel_live.ports_found", count=len(rows)), "ok")
        else:
            self._log.append(tr("panel_live.no_ports"), "warn")

    def _open_serial_scan(self) -> None:
        dialog = SerialScanDialog(
            self._pcb_manager,
            mappings=self._mappings,
            bridge_running=self._bridge_running(),
            parent=self,
        )
        if dialog.exec() != SerialScanDialog.DialogCode.Accepted:
            return
        for ok, message in dialog.results:
            self._log.append(message, "ok" if ok else "warn")
        self._refresh_port_combo()
        self._refresh_panel_combo()
        self._scan_ports()

    def _selected_port(self) -> str:
        data = self._port_combo.currentData()
        return str(data or "").strip().upper()

    def _selected_panel(self) -> str:
        data = self._panel_combo.currentData()
        return str(data or "").strip()

    def _detect_button_input(self, port: str, line: str) -> None:
        text = (line or "").strip()
        if not text:
            return
        self._detect_mask_buttons(port, text)
        self._detect_json_buttons(port, text)

    def _detect_mask_buttons(self, port: str, line: str) -> None:
        mask = parse_input_mask(line)
        if mask is None:
            mask = parse_rmp_input_mask(line)
        if mask is None:
            mask = self._parse_generic_in_mask(line)
        if mask is None:
            return
        previous = self._last_input_mask_by_port.get(port)
        self._last_input_mask_by_port[port] = mask
        if previous is None:
            if mask:
                for bit in range(32):
                    if mask & (1 << bit):
                        self._log.append(
                            f"Taste erkannt {port}: Bit {bit} DOWN",
                            "ok",
                        )
            return
        changed = previous ^ mask
        if changed == 0:
            return
        for bit in range(32):
            if not (changed & (1 << bit)):
                continue
            pressed = bool(mask & (1 << bit))
            self._log.append(
                f"Taste erkannt {port}: Bit {bit} {'DOWN' if pressed else 'UP'}",
                "ok" if pressed else "info",
            )

    def _detect_json_buttons(self, port: str, line: str) -> None:
        if not line.startswith("{"):
            return
        payload: dict | None = None
        try:
            payload = json.loads(line)
        except Exception:
            payload = None
        if payload is not None:
            device = str(
                payload.get("device")
                or payload.get("name")
                or payload.get("button")
                or ""
            ).strip()
            state_raw = (
                payload.get("state")
                if "state" in payload
                else payload.get("pressed", payload.get("value"))
            )
        else:
            match = _JSON_DEVICE_STATE_RE.search(line)
            if not match:
                return
            device = str(match.group(1) or "").strip()
            state_raw = match.group(2)
        if not device or state_raw is None:
            return
        if device in _IGNORED_JSON_INPUT_DEVICES:
            return
        state_text = str(state_raw).strip().strip('"').lower()
        if state_text in {"true", "pressed", "down", "on"}:
            state = 1
        elif state_text in {"false", "released", "up", "off"}:
            state = 0
        else:
            try:
                state = int(float(state_text))
            except (TypeError, ValueError):
                return
        if state not in (0, 1):
            return
        key = (port, device)
        previous = self._last_json_button_state.get(key)
        self._last_json_button_state[key] = state
        if previous is None:
            if state:
                self._log.append(
                    f"Taste erkannt {port}: {device} DOWN",
                    "ok",
                )
            return
        # Manche Firmwares (z. B. Hyd Fuel) senden nur Press-Impulse {"state":1}
        # ohne separates Release-Event. Wiederholte "1" daher als neuer Druck zählen.
        if previous == state and state == 1:
            self._log.append(
                f"Taste erkannt {port}: {device} DOWN",
                "ok",
            )
            return
        if previous == state:
            return
        self._log.append(
            f"Taste erkannt {port}: {device} {'DOWN' if state else 'UP'}",
            "ok" if state else "info",
        )

    def _parse_generic_in_mask(self, line: str) -> int | None:
        mask = 0
        found = False
        for match in _IN_FIELD_RE.finditer(line):
            byte_index = int(match.group(1)) - 1
            if byte_index < 0 or byte_index > 3:
                continue
            value = int(match.group(2), 2)
            mask |= value << (byte_index * 8)
            found = True
        return mask if found else None

    def _connect_selected(self) -> None:
        if not self._stop_bridge_for_diag():
            return
        port = self._selected_port()
        if not port:
            self._log.append(tr("panel_live.pick_port"), "warn")
            return
        row = next((r for r in self._scan_rows if r.port == port), None)
        desc = row.description if row else ""
        panel = self._selected_panel() or (row.panel if row else "")
        ok, msg = self._service.connect_port(port, panel_hint=panel, description=desc)
        self._log.append(msg, "ok" if ok else "error")

    def _connect_all(self) -> None:
        if not self._stop_bridge_for_diag():
            return
        targets = self._scan_rows or [
            SerialScanRow(
                port=b.serial_port,
                description="",
                usb_serial=b.usb_serial,
                controller=b.controller,
                panel=b.module_name,
            )
            for b in self._pcb_manager.boards
            if b.serial_port
        ]
        if not targets:
            self._log.append(tr("panel_live.no_ports"), "warn")
            return
        ok_count = 0
        for row in targets:
            if not row.port:
                continue
            ok, msg = self._service.connect_port(
                row.port,
                panel_hint=row.panel,
                description=row.description,
            )
            self._log.append(msg, "ok" if ok else "warn")
            if ok:
                ok_count += 1
        self._log.append(tr("hw_diag.connect_all_done", count=ok_count), "ok")

    def _stop_bridge_for_diag(self) -> bool:
        if not self._bridge_running():
            return True
        self._log.append(tr("hw_diag.bridge_running"), "warn")
        stop_cb = self._bridge_stop_cb
        if not callable(stop_cb):
            return True
        self._log.append("Stoppe Fenix Connect für HW-Diag …", "info")
        try:
            stop_cb()
        except Exception as exc:
            self._log.append(f"Bridge-Stop fehlgeschlagen: {exc}", "error")
            return False
        if self._bridge_running():
            self._log.append("Bridge stoppt im Hintergrund — HW-Diag verbindet jetzt direkt.", "info")
        else:
            self._log.append("Fenix Connect gestoppt — HW-Diag aktiv.", "ok")
        return True

    def _disconnect_selected(self) -> None:
        port = self._selected_port()
        if port:
            self._service.disconnect_port(port)

    def _backlight_on(self) -> None:
        port = self._selected_port()
        bl = self._bl_slider.value()
        if port:
            self._service.backlight_on(port, bl=bl)
        else:
            self._service.all_backlight_on(bl=bl)

    def _backlight_off(self) -> None:
        port = self._selected_port()
        if port:
            self._service.backlight_off(port)
        else:
            self._service.all_backlight_off()

    def _all_on(self) -> None:
        self._service.all_backlight_on(bl=self._bl_slider.value())

    def _start_walk(self) -> None:
        self._service.start_walk(self._walk_ms.value(), bl=self._bl_slider.value())

    def _send_led_bits(self) -> None:
        port = self._selected_port()
        if not port:
            self._log.append(tr("panel_live.pick_port"), "warn")
            return
        mask = 0
        for bit, box in enumerate(self._led_bits):
            if box.isChecked():
                mask |= 1 << bit
        self._service.send_output(
            port,
            led1=mask & 0xFF,
            led2=(mask >> 8) & 0xFF,
            sr_mask=mask,
            bl=self._bl_slider.value(),
        )

    def shutdown(self) -> None:
        self._service.stop_walk()
        self._service.disconnect_all()
