"""Tab: Integration Diag — LVar Mapping per Button-Scanner."""
from __future__ import annotations

import json
import random
import re
import time
from urllib import error as urlerror
from urllib import request as urlrequest
from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QPlainTextEdit,
    QDialogButtonBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.models.mapping import InputMapping, OutputMapping, ProjectConfig
from app.services.config_loader import slugify_module
from app.services.feltypaede_ecam_protocol import parse_input_mask
from app.services.hardware_diag import HardwareDiagService
from app.services.maq_rmp_protocol import parse_rmp_input_mask
from app.services.pcb_manager import PcbManager, SerialScanRow
from app.services.pro_micro_flasher import ProMicroFlasher
from app.ui.widgets.log_panel import LogPanel

_IN_FIELD_RE = re.compile(r"IN([1-4])\s*:\s*([01]{8})", re.IGNORECASE)
_JSON_DEVICE_STATE_RE = re.compile(
    r'"device"\s*:\s*"([^"]+)"[^{}]*?"state"\s*:\s*("?true"?|"?false"?|[-+]?\d+)',
    re.IGNORECASE,
)
_JSON_ISR_RE = re.compile(r'"isr"\s*:\s*([-+]?\d+)', re.IGNORECASE)
_LED_FIELD_RE = re.compile(r"(LED[1-5]|BL|AN)\s*:\s*([01]{8}|[-+]?\d+)", re.IGNORECASE)
_JSON_SR_RE = re.compile(r'"sr"\s*:\s*([-+]?\d+)', re.IGNORECASE)
_IGNORED_JSON_INPUT_DEVICES = {"Backlight Brt", "Annunciator Brt"}

_DEFAULT_GUIDED_STEPS = """APU MASTER SW|L:S_OVHD_APU_MASTER_SW_PB_IS_ON
APU START|L:S_OVHD_APU_START_PB_IS_AVAILABLE
BEACON|L:S_OH_EXT_LT_BEACON
SEAT BELTS|L:S_OH_SIGNS_SEAT_BELTS
NO SMOKING|L:S_OH_SIGNS_NO_SMOKING
"""

_RANDOM_LVARS = (
    "L:S_OVHD_APU_MASTER_SW_PB_IS_ON",
    "L:S_OVHD_APU_START_PB_IS_AVAILABLE",
    "L:S_OH_EXT_LT_BEACON",
    "L:S_OH_SIGNS_SEAT_BELTS",
    "L:S_OH_SIGNS_NO_SMOKING",
    "L:S_OH_ELEC_BAT_1_PB_IS_ON",
    "L:S_OH_ELEC_BAT_2_PB_IS_ON",
    "L:S_OH_FUEL_PUMP_1_IS_ON",
    "L:S_OH_FUEL_PUMP_2_IS_ON",
    "L:S_OH_HYD_ENG_1_PMP_PB_IS_ON",
    "L:S_OH_HYD_ENG_2_PMP_PB_IS_ON",
)

_HUBHOP_MSFS_PRESETS_URL = "https://hubhop-api-mgtm.azure-api.net/api/v1/msfs2020/presets"
_OUTPUT_BIT_RE = re.compile(r"(?:LED-)?BIT\s*:\s*(\d+)", re.IGNORECASE)
_MODULE_TO_FLASH_PROFILE = {
    "RMP": "rmp",
    "RMP-FO": "rmp_fo",
    "ACP": "acp",
    "ATC-TCAS": "tcas",
    "PED-WXR": "wxr",
    "PED-ECAM-SW": "ecam",
    "SPEED-BRAKE": "speed_brake",
    "MIP-HYD-PRS": "accu_press",
    "CHRONO": "chrono",
    "AUTOBRAKE": "autobrake",
}


class _ScanWorker(QThread):
    finished_scan = Signal(list)

    def __init__(self, manager: PcbManager, *, bridge_running: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._manager = manager
        self._bridge_running = bridge_running

    def run(self) -> None:
        rows = self._manager.discover_serial_ports(
            probe=True,
            bridge_running=self._bridge_running,
        )
        self.finished_scan.emit(rows)


class _PanelFlashWorker(QThread):
    finished_flash = Signal(bool, str)

    def __init__(self, profile_key: str, serial_port: str, parent=None) -> None:
        super().__init__(parent)
        self._profile_key = profile_key
        self._serial_port = serial_port

    def run(self) -> None:
        try:
            flasher = ProMicroFlasher(Path.cwd())
            ok, msg = flasher.flash_profile(self._profile_key, self._serial_port)
            self.finished_flash.emit(bool(ok), str(msg))
        except Exception as exc:
            self.finished_flash.emit(False, f"Flash-Fehler: {exc}")


class OhpDiagTab(QWidget):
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
        self._last_input_mask_by_port: dict[str, int] = {}
        self._last_json_button_state: dict[tuple[str, str], int] = {}
        self._last_isr_by_port: dict[str, int] = {}
        self._discovered_inputs: dict[str, set[str]] = {}
        self._discovered_leds: dict[str, set[str]] = {}
        self._last_sr_led_by_port: dict[str, int] = {}
        self._lvar_hint_cache: dict[tuple[str, str], str] = {}
        self._panelwide_scan_enabled = True
        self._armed_capture = False
        self._guided_active = False
        self._guided_steps: list[tuple[str, str]] = []
        self._guided_index = 0
        self._hubhop_presets: list[dict] = []
        self._hubhop_last_sync_ts: float = 0.0
        self._hubhop_index: list[dict] = []
        self._hubhop_lvars: list[str] = []
        self._hubhop_lvar_set: set[str] = set()
        self._auto_suggest_seen: set[tuple[str, str]] = set()
        self._feedback_sr_mask_by_port: dict[str, int] = {}
        self._feedback_display_on_by_port: dict[str, bool] = {}
        self._last_feedback_toggle_ts: dict[tuple[str, str], float] = {}
        self._flash_worker: _PanelFlashWorker | None = None

        self._title = QLabel()
        self._title.setObjectName("cardTitle")
        self._hint = QLabel()
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet("color: #8aa0b5;")

        self._lbl_port = QLabel()
        self._lbl_panel = QLabel()
        self._port_combo = QComboBox()
        self._panel_combo = QComboBox()
        self._btn_scan_ports = QPushButton()
        self._btn_scan_ports.clicked.connect(self._scan_ports)
        self._btn_connect = QPushButton()
        self._btn_connect.clicked.connect(self._connect_selected)
        self._btn_disconnect = QPushButton()
        self._btn_disconnect.clicked.connect(self._disconnect_selected)
        self._btn_toggle_panelwide = QPushButton()
        self._btn_toggle_panelwide.clicked.connect(self._toggle_panelwide_scanner)
        self._btn_fill_random = QPushButton()
        self._btn_fill_random.clicked.connect(self._fill_panel_random)
        self._btn_auto_lvar = QPushButton()
        self._btn_auto_lvar.clicked.connect(self._auto_fill_lvar_for_selected)
        self._btn_hubhop_sync = QPushButton()
        self._btn_hubhop_sync.clicked.connect(self._sync_hubhop_catalog)
        self._btn_hubhop_enable_panel = QPushButton()
        self._btn_hubhop_enable_panel.clicked.connect(self._enable_panel_from_hubhop)
        self._btn_hubhop_lvar_browser = QPushButton()
        self._btn_hubhop_lvar_browser.clicked.connect(self._open_hubhop_lvar_browser)
        self._btn_flash_arduino = QPushButton()
        self._btn_flash_arduino.clicked.connect(self._flash_current_panel_to_arduino)

        self._mode_combo = QComboBox()
        self._mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self._label_name = QLabel()
        self._label_lvar = QLabel()
        self._name_edit = QLineEdit()
        self._lvar_edit = QLineEdit()
        self._btn_arm = QPushButton()
        self._btn_arm.clicked.connect(self._arm_capture)

        self._guided_label = QLabel()
        self._guided_current = QLabel()
        self._guided_text = QPlainTextEdit()
        self._guided_text.setPlainText(_DEFAULT_GUIDED_STEPS)
        self._btn_guided_start = QPushButton()
        self._btn_guided_start.clicked.connect(self._start_guided)
        self._btn_guided_stop = QPushButton()
        self._btn_guided_stop.clicked.connect(self._stop_guided)

        self._detected_title = QLabel()
        self._detected_list = QListWidget()
        self._detected_led_title = QLabel()
        self._detected_led_list = QListWidget()

        self._log = LogPanel()

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 16)
        card_layout.setSpacing(8)
        card_layout.addWidget(self._title)
        card_layout.addWidget(self._hint)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        top_row.addWidget(self._lbl_port)
        top_row.addWidget(self._port_combo, stretch=1)
        top_row.addWidget(self._lbl_panel)
        top_row.addWidget(self._panel_combo, stretch=1)
        top_row.addWidget(self._btn_scan_ports)
        top_row.addWidget(self._btn_connect)
        top_row.addWidget(self._btn_disconnect)
        card_layout.addLayout(top_row)

        scan_row = QHBoxLayout()
        scan_row.setSpacing(8)
        scan_row.addWidget(self._btn_toggle_panelwide)
        scan_row.addWidget(self._btn_fill_random)
        scan_row.addWidget(self._btn_auto_lvar)
        scan_row.addWidget(self._btn_hubhop_sync)
        scan_row.addWidget(self._btn_hubhop_enable_panel)
        scan_row.addWidget(self._btn_hubhop_lvar_browser)
        scan_row.addWidget(self._btn_flash_arduino)
        scan_row.addStretch()
        card_layout.addLayout(scan_row)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        mode_row.addWidget(QLabel("Mode:"))
        mode_row.addWidget(self._mode_combo)
        mode_row.addWidget(self._label_name)
        mode_row.addWidget(self._name_edit, stretch=1)
        mode_row.addWidget(self._label_lvar)
        mode_row.addWidget(self._lvar_edit, stretch=1)
        mode_row.addWidget(self._btn_arm)
        card_layout.addLayout(mode_row)

        guided_row = QHBoxLayout()
        guided_row.setSpacing(8)
        guided_row.addWidget(self._guided_label)
        guided_row.addWidget(self._btn_guided_start)
        guided_row.addWidget(self._btn_guided_stop)
        guided_row.addStretch()
        guided_row.addWidget(self._guided_current, stretch=1)
        card_layout.addLayout(guided_row)
        card_layout.addWidget(self._guided_text)

        card_layout.addWidget(self._detected_title)
        card_layout.addWidget(self._detected_list)
        card_layout.addWidget(self._detected_led_title)
        card_layout.addWidget(self._detected_led_list)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addWidget(card)
        layout.addWidget(self._log, stretch=1)

        self._service.log.connect(self._on_log, Qt.ConnectionType.QueuedConnection)
        self._service.session_changed.connect(self._refresh_detected_list, Qt.ConnectionType.QueuedConnection)
        self._service.rx_line.connect(self._on_rx, Qt.ConnectionType.QueuedConnection)

        self.retranslate_ui()
        self._refresh_panel_combo()
        self._refresh_port_combo()
        self._refresh_guided_state()

    def retranslate_ui(self) -> None:
        self._title.setText(tr("ohp_diag.title"))
        self._hint.setText(tr("ohp_diag.hint"))
        self._lbl_port.setText(tr("panel_live.port"))
        self._lbl_panel.setText(tr("panel_live.panel"))
        self._btn_scan_ports.setText(tr("ohp_diag.scan_ports"))
        self._btn_connect.setText(tr("panel_live.connect"))
        self._btn_disconnect.setText(tr("panel_live.disconnect"))
        self._btn_toggle_panelwide.setText(
            tr("ohp_diag.panelwide_on") if self._panelwide_scan_enabled else tr("ohp_diag.panelwide_off")
        )
        self._btn_fill_random.setText(tr("ohp_diag.fill_random"))
        self._btn_auto_lvar.setText(tr("ohp_diag.auto_lvar"))
        self._btn_hubhop_sync.setText(tr("ohp_diag.hubhop_sync"))
        self._btn_hubhop_enable_panel.setText(tr("ohp_diag.hubhop_enable_panel"))
        self._btn_hubhop_lvar_browser.setText(tr("ohp_diag.hubhop_browser"))
        self._btn_flash_arduino.setText(tr("ohp_diag.flash_arduino"))
        self._mode_combo.clear()
        self._mode_combo.addItem(tr("ohp_diag.mode.press"), "press")
        self._mode_combo.addItem(tr("ohp_diag.mode.guided"), "guided")
        self._label_name.setText(tr("ohp_diag.mapping_name"))
        self._label_lvar.setText(tr("ohp_diag.mapping_lvar"))
        self._btn_arm.setText(tr("ohp_diag.arm_capture"))
        self._guided_label.setText(tr("ohp_diag.guided_script"))
        self._btn_guided_start.setText(tr("ohp_diag.guided_start"))
        self._btn_guided_stop.setText(tr("ohp_diag.guided_stop"))
        self._detected_title.setText(tr("ohp_diag.detected_inputs"))
        self._detected_led_title.setText(tr("ohp_diag.detected_leds"))
        self._log.set_title(tr("ohp_diag.log_title"))
        self._refresh_guided_state()

    def on_tab_shown(self) -> None:
        if not self._scan_rows:
            self._scan_ports()

    def on_tab_hidden(self) -> None:
        # Integration Diag arbeitet exklusiv auf dem COM-Port.
        self._service.stop_walk()
        self._service.disconnect_all()

    @Slot(str, str)
    def _on_log(self, message: str, level: str) -> None:
        self._log.append(message, level)

    @Slot(str, str)
    def _on_rx(self, port: str, line: str) -> None:
        text = (line or "").strip()
        is_ready_status = (
            text.startswith("{")
            and '"status"' in text
            and '"ready"' in text
            and '"panel"' in text
        )
        if text and (
            text.startswith("{")
            or "IN1:" in text
            or "IN2:" in text
            or "IN3:" in text
            or "IN4:" in text
            or "POT1:" in text
            or "POT2:" in text
        ) and not is_ready_status:
            self._log.append(f"RX {port}: {text}", "info")
        self._handle_input_line(port, line)

    def _bridge_running(self) -> bool:
        try:
            return bool(self._bridge_running_cb())
        except Exception:
            return False

    def _scan_ports(self) -> None:
        if self._scan_worker and self._scan_worker.isRunning():
            return
        self._btn_scan_ports.setEnabled(False)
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
        self._btn_scan_ports.setEnabled(True)
        self._refresh_port_combo()
        if rows:
            self._log.append(tr("panel_live.ports_found", count=len(rows)), "ok")
        else:
            self._log.append(tr("panel_live.no_ports"), "warn")

    def _refresh_port_combo(self) -> None:
        current = self._selected_port()
        self._port_combo.clear()
        self._port_combo.addItem(tr("panel_live.choose_port"), "")
        for row in self._scan_rows:
            label = row.port
            if row.panel:
                label += f" - {row.panel}"
            self._port_combo.addItem(label, row.port)
        for board in self._pcb_manager.boards:
            if board.serial_port and self._port_combo.findData(board.serial_port) < 0:
                self._port_combo.addItem(f"{board.serial_port} ({board.module_name})", board.serial_port)
        if current:
            idx = self._port_combo.findData(current)
            if idx >= 0:
                self._port_combo.setCurrentIndex(idx)

    def _refresh_panel_combo(self) -> None:
        current = self._selected_panel()
        self._panel_combo.clear()
        self._panel_combo.addItem(tr("panel_live.choose_panel"), "")
        seen: set[str] = set()
        for board in self._pcb_manager.boards:
            module = (board.module_name or "").strip()
            if module and module not in seen:
                seen.add(module)
                self._panel_combo.addItem(f"{board.name} ({module})", module)
        for module in sorted(self._mappings.keys()):
            if module and module not in seen:
                seen.add(module)
                self._panel_combo.addItem(module, module)
        if current:
            idx = self._panel_combo.findData(current)
            if idx >= 0:
                self._panel_combo.setCurrentIndex(idx)

    def _selected_port(self) -> str:
        return str(self._port_combo.currentData() or "").strip().upper()

    def _selected_panel(self) -> str:
        return str(self._panel_combo.currentData() or "").strip()

    def _connect_selected(self) -> None:
        port = self._selected_port()
        if not port:
            self._log.append(tr("panel_live.pick_port"), "warn")
            return
        panel = self._selected_panel()
        row = next((r for r in self._scan_rows if r.port == port), None)
        desc = row.description if row else ""
        ok, msg = self._service.connect_port(port, panel_hint=panel, description=desc)
        self._log.append(msg, "ok" if ok else "error")

    def _disconnect_selected(self) -> None:
        port = self._selected_port()
        if not port:
            return
        self._service.disconnect_port(port)

    def _toggle_panelwide_scanner(self) -> None:
        self._panelwide_scan_enabled = not self._panelwide_scan_enabled
        self._btn_toggle_panelwide.setText(
            tr("ohp_diag.panelwide_on") if self._panelwide_scan_enabled else tr("ohp_diag.panelwide_off")
        )
        self._log.append(
            tr("ohp_diag.panelwide_enabled") if self._panelwide_scan_enabled else tr("ohp_diag.panelwide_disabled"),
            "info",
        )

    def _on_mode_changed(self, _index: int) -> None:
        self._refresh_guided_state()

    def _refresh_guided_state(self) -> None:
        guided = self._mode_combo.currentData() == "guided"
        self._guided_text.setVisible(guided)
        self._guided_label.setVisible(guided)
        self._btn_guided_start.setVisible(guided)
        self._btn_guided_stop.setVisible(guided)
        self._guided_current.setVisible(guided)
        self._btn_arm.setVisible(not guided)
        self._label_name.setVisible(not guided)
        self._name_edit.setVisible(not guided)
        self._label_lvar.setVisible(not guided)
        self._lvar_edit.setVisible(not guided)
        if not guided:
            self._guided_active = False
        self._update_guided_prompt()

    def _arm_capture(self) -> None:
        lvar = self._normalize_lvar(self._lvar_edit.text())
        if not lvar:
            self._log.append(tr("ohp_diag.enter_lvar"), "warn")
            return
        self._armed_capture = True
        self._lvar_edit.setText(lvar)
        self._log.append(tr("ohp_diag.capture_armed", lvar=lvar), "ok")

    def _start_guided(self) -> None:
        steps = self._parse_guided_steps(self._guided_text.toPlainText())
        if not steps:
            self._log.append(tr("ohp_diag.guided_empty"), "warn")
            return
        self._guided_steps = steps
        self._guided_index = 0
        self._guided_active = True
        self._update_guided_prompt()
        self._log.append(tr("ohp_diag.guided_started", count=len(steps)), "ok")

    def _stop_guided(self) -> None:
        self._guided_active = False
        self._guided_steps = []
        self._guided_index = 0
        self._update_guided_prompt()
        self._log.append(tr("ohp_diag.guided_stopped"), "info")

    def _update_guided_prompt(self) -> None:
        if not self._guided_active or self._guided_index >= len(self._guided_steps):
            self._guided_current.setText(tr("ohp_diag.guided_idle"))
            return
        label, lvar = self._guided_steps[self._guided_index]
        self._guided_current.setText(tr("ohp_diag.guided_prompt", label=label, lvar=lvar))

    def _parse_guided_steps(self, text: str) -> list[tuple[str, str]]:
        steps: list[tuple[str, str]] = []
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            if "|" in line:
                label, lvar = line.split("|", 1)
            else:
                label, lvar = line, line
            lvar_norm = self._normalize_lvar(lvar)
            if not lvar_norm:
                continue
            steps.append((label.strip() or lvar_norm, lvar_norm))
        return steps

    def _handle_input_line(self, port: str, line: str) -> None:
        text = (line or "").strip()
        if not text:
            return
        module = self._resolve_module_for_port(port)
        if not module:
            module = self._selected_panel()
        module = self._canonical_module_name(module)
        self._handle_led_line(module, port, text)
        controls: list[tuple[str, bool]] = []
        controls.extend(self._extract_mask_controls(port, text))
        controls.extend(self._extract_json_controls(port, text))
        if not controls:
            return
        for control_id, pressed in controls:
            control_id = self._normalize_control_id(control_id)
            if pressed:
                self._remember_discovered_input(module, control_id)
            if pressed:
                self._on_control_pressed(module, port, control_id)

    def _extract_mask_controls(self, port: str, line: str) -> list[tuple[str, bool]]:
        mask = parse_input_mask(line)
        if mask is None:
            mask = parse_rmp_input_mask(line)
        if mask is None:
            mask = self._parse_generic_in_mask(line)
        if mask is None:
            return []
        previous = self._last_input_mask_by_port.get(port)
        self._last_input_mask_by_port[port] = mask
        if previous is None:
            previous = 0
        changed = previous ^ mask
        if changed == 0:
            return []
        out: list[tuple[str, bool]] = []
        for bit in range(32):
            if not (changed & (1 << bit)):
                continue
            pressed = bool(mask & (1 << bit))
            out.append((f"BIT:{bit}", pressed))
        return out

    def _extract_json_controls(self, port: str, line: str) -> list[tuple[str, bool]]:
        if not line.startswith("{"):
            return []
        isr_controls = self._extract_isr_controls(port, line)
        if isr_controls:
            return isr_controls
        payload: dict | None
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
            state_raw = payload.get("state") if "state" in payload else payload.get("pressed", payload.get("value"))
        else:
            match = _JSON_DEVICE_STATE_RE.search(line)
            if not match:
                return []
            device = str(match.group(1) or "").strip()
            state_raw = match.group(2)
        if not device or state_raw is None or device in _IGNORED_JSON_INPUT_DEVICES:
            return []
        state_text = str(state_raw).strip().strip('"').lower()
        if state_text in {"true", "pressed", "down", "on"}:
            state = 1
        elif state_text in {"false", "released", "up", "off"}:
            state = 0
        else:
            try:
                state = int(float(state_text))
            except (TypeError, ValueError):
                return []
            if state not in (0, 1):
                return []
        key = (port, device)
        previous = self._last_json_button_state.get(key)
        self._last_json_button_state[key] = state
        # Hyd Fuel sendet Press-Impulse oft nur als wiederholtes {"state":1}
        # ohne "state":0 dazwischen. Diese daher nicht wegfiltern.
        if previous is not None and previous == state and state != 1:
            return []
        return [(device, bool(state))]

    def _extract_isr_controls(self, port: str, line: str) -> list[tuple[str, bool]]:
        isr_value: int | None = None
        try:
            payload = json.loads(line)
            if isinstance(payload, dict) and "isr" in payload:
                isr_value = int(payload.get("isr"))
        except Exception:
            match = _JSON_ISR_RE.search(line)
            if match:
                try:
                    isr_value = int(match.group(1))
                except ValueError:
                    isr_value = None
        if isr_value is None:
            return []
        isr_mask = isr_value & 0xFFFFFFFF
        previous = self._last_isr_by_port.get(port, 0)
        self._last_isr_by_port[port] = isr_mask
        changed = previous ^ isr_mask
        if changed == 0:
            return []
        out: list[tuple[str, bool]] = []
        for bit in range(32):
            if not (changed & (1 << bit)):
                continue
            pressed = bool(isr_mask & (1 << bit))
            out.append((f"BIT:{bit}", pressed))
        return out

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

    def _resolve_module_for_port(self, port: str) -> str:
        port_u = (port or "").strip().upper()
        for session in self._service.sessions:
            if session.port == port_u:
                return (session.panel or "").strip()
        return ""

    def _remember_discovered_input(self, module: str, control_id: str) -> None:
        module = self._canonical_module_name(module) or "UNASSIGNED"
        control_id = self._normalize_control_id(control_id)
        bucket = self._discovered_inputs.setdefault(module, set())
        if control_id in bucket:
            return
        bucket.add(control_id)
        self._refresh_detected_list()
        mapped_name = self._resolve_mapping_name(module, control_id)
        if mapped_name:
            self._log.append(
                tr("ohp_diag.detected_named", control=control_id, module=module, name=mapped_name),
                "ok",
            )
        else:
            self._log.append(tr("ohp_diag.detected", control=control_id, module=module), "ok")

    @Slot()
    def _refresh_detected_list(self) -> None:
        module = self._canonical_module_name(self._selected_panel())
        if not module:
            if len(self._discovered_inputs) == 1:
                module = next(iter(self._discovered_inputs.keys()))
            else:
                module = "UNASSIGNED"
        values = sorted(self._discovered_inputs.get(module, set()))
        self._detected_list.clear()
        for item in values:
            mapped_name = self._resolve_mapping_name(module, item)
            text = f"{item} -> {mapped_name}" if mapped_name else item
            self._detected_list.addItem(QListWidgetItem(text))
        led_values = sorted(self._discovered_leds.get(module, set()))
        self._detected_led_list.clear()
        for item in led_values:
            self._detected_led_list.addItem(QListWidgetItem(item))

    def _on_control_pressed(self, module: str, port: str, control_id: str) -> None:
        module_name = self._canonical_module_name(module) or module or "UNASSIGNED"
        assignment = self._resolve_input_assignment(module_name, control_id)
        self._log.append(
            f"Taste erkannt: {control_id} ({module_name}){assignment}",
            "info",
        )
        if self._guided_active and self._guided_index < len(self._guided_steps):
            label, lvar = self._guided_steps[self._guided_index]
            if self._save_mapping(module or self._selected_panel(), control_id, label, lvar):
                self._guided_index += 1
                if self._guided_index >= len(self._guided_steps):
                    self._log.append(tr("ohp_diag.guided_done"), "ok")
                    self._guided_active = False
                self._update_guided_prompt()
            return

        if not self._armed_capture:
            if not self._normalize_lvar(self._lvar_edit.text()):
                key = (module or self._selected_panel(), control_id)
                if key in self._auto_suggest_seen:
                    self._toggle_feedback_preview(module, port, control_id)
                    return
                self._auto_suggest_seen.add(key)
                suggested = self._auto_find_lvar(module or self._selected_panel(), control_id)
                if suggested:
                    self._lvar_edit.setText(suggested)
                    self._log.append(
                        tr("ohp_diag.auto_lvar_found", control=control_id, lvar=suggested),
                        "ok",
                    )
            self._toggle_feedback_preview(module, port, control_id)
            return
        module_name = module or self._selected_panel()
        lvar = self._normalize_lvar(self._lvar_edit.text())
        if not module_name or not lvar:
            self._log.append(tr("ohp_diag.capture_missing"), "warn")
            return
        label = (self._name_edit.text() or control_id).strip()
        if self._save_mapping(module_name, control_id, label, lvar):
            self._armed_capture = False
            self._log.append(tr("ohp_diag.capture_saved"), "ok")
            self._toggle_feedback_preview(module_name, port, control_id)

    def _normalize_lvar(self, text: str) -> str:
        raw = (text or "").strip()
        if not raw:
            return ""
        if "(>L:" in raw.upper():
            match = re.search(r"\(>?(L:[^)]+)\)", raw, flags=re.IGNORECASE)
            if match:
                return f"L:{match.group(1).split(':', 1)[1].strip()}"
        if raw.upper().startswith("L:"):
            return f"L:{raw.split(':', 1)[1].strip()}"
        return f"L:{raw}"

    def _save_mapping(self, module: str, control_id: str, label: str, lvar: str) -> bool:
        module_name = self._canonical_module_name(module)
        control_id = self._normalize_control_id(control_id)
        if not module_name:
            self._log.append(tr("ohp_diag.no_panel"), "error")
            return False
        lvar_norm = self._normalize_lvar(lvar)
        if not lvar_norm:
            self._log.append(tr("ohp_diag.enter_lvar"), "warn")
            return False
        if not self._is_hubhop_lvar(lvar_norm):
            self._log.append("Nur HubHop-LVARs erlaubt. Bitte LVAR aus HubHop wählen.", "warn")
            return False

        config_dir = Path.cwd() / "config" / "mappings"
        config_dir.mkdir(parents=True, exist_ok=True)
        path = config_dir / f"{slugify_module(module_name)}.json"

        project = self._mappings.get(module_name)
        if project is None:
            if path.exists():
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    project = ProjectConfig.from_dict(payload)
                except (OSError, json.JSONDecodeError):
                    project = None
            if project is None:
                project = ProjectConfig(
                    project_name=f"{module_name} Integration Diag",
                    module_name=module_name,
                    source_file=str(path),
                )
        else:
            project.source_file = project.source_file or str(path)

        action_on = f"1 (>{lvar_norm})"
        action_off = f"0 (>{lvar_norm})"
        existing = next(
            (m for m in project.inputs if (m.hardware_name or m.device) == control_id),
            None,
        )
        if existing is None:
            project.inputs.append(
                InputMapping(
                    name=label or control_id,
                    device=control_id,
                    module=module_name,
                    hardware_name=control_id,
                    action_on=action_on,
                    action_off=action_off,
                    device_type="button",
                    active=True,
                )
            )
        else:
            existing.name = label or existing.name or control_id
            existing.device = existing.device or control_id
            existing.module = module_name
            existing.hardware_name = control_id
            existing.action_on = action_on
            existing.action_off = action_off
            existing.active = True

        project.module_name = module_name
        project.source_file = str(path)
        self._mappings[module_name] = project
        try:
            path.write_text(json.dumps(project.to_dict(), indent=2), encoding="utf-8")
        except OSError as exc:
            self._log.append(f"{tr('ohp_diag.save_failed')}: {exc}", "error")
            return False
        self._log.append(
            tr("ohp_diag.saved", module=module_name, control=control_id, lvar=lvar_norm),
            "ok",
        )
        return True

    def _auto_fill_lvar_for_selected(self) -> None:
        module = self._selected_panel() or "UNASSIGNED"
        item = self._detected_list.currentItem()
        if item is None:
            self._log.append(tr("ohp_diag.no_detected"), "warn")
            return
        control = item.text().split("->", 1)[0].strip()
        suggestion = self._auto_find_lvar(module, control)
        if not suggestion:
            self._log.append(tr("ohp_diag.auto_lvar_none", control=control), "warn")
            return
        self._lvar_edit.setText(suggestion)
        self._log.append(tr("ohp_diag.auto_lvar_found", control=control, lvar=suggestion), "ok")

    def _sync_hubhop_catalog(self, *, force: bool = True) -> None:
        if not force and self._hubhop_presets and (time.time() - self._hubhop_last_sync_ts) < 120.0:
            return
        self._log.append("HubHop: lade Presets...", "info")
        try:
            req = urlrequest.Request(
                _HUBHOP_MSFS_PRESETS_URL,
                headers={"User-Agent": "fenix-hardware-ohpdiag/1.0"},
            )
            with urlrequest.urlopen(req, timeout=10.0) as resp:
                data = resp.read()
            payload = json.loads(data.decode("utf-8", errors="replace"))
            if not isinstance(payload, list):
                raise ValueError("HubHop payload is not a list")
            self._hubhop_presets = [item for item in payload if isinstance(item, dict)]
            self._rebuild_hubhop_index()
            self._hubhop_last_sync_ts = time.time()
            self._log.append(
                tr("ohp_diag.hubhop_sync_ok", count=len(self._hubhop_presets)),
                "ok",
            )
        except (urlerror.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
            self._log.append(tr("ohp_diag.hubhop_sync_failed", error=str(exc)), "warn")

    def _enable_panel_from_hubhop(self) -> None:
        module = self._selected_panel()
        if not module:
            self._log.append(tr("ohp_diag.no_panel"), "warn")
            return
        controls = sorted(self._discovered_inputs.get(module, set()))
        if not controls:
            self._log.append(tr("ohp_diag.no_detected"), "warn")
            return
        self._sync_hubhop_catalog(force=False)
        mapped = 0
        for control in controls:
            lvar = self._auto_find_lvar(module, control)
            if not lvar:
                continue
            label = control.replace("DEV:", "").replace("BIT:", "Bit ")
            if self._save_mapping(module, control, label, lvar):
                mapped += 1
        self._log.append(tr("ohp_diag.hubhop_enable_done", count=mapped, total=len(controls)), "ok")

    def _rebuild_hubhop_index(self) -> None:
        entries: list[dict] = []
        lvar_set: set[str] = set()
        for preset in self._hubhop_presets:
            vendor = str(preset.get("vendor") or "")
            aircraft = str(preset.get("aircraft") or "")
            system = str(preset.get("system") or "")
            label = str(preset.get("label") or "")
            desc = str(preset.get("description") or "")
            code = str(preset.get("code") or "")
            text_blob = f"{vendor} {aircraft} {system} {label} {desc} {code}"
            lvars = {self._extract_lvar_from_hubhop_code(code)}
            for token in re.findall(r"\bL:([A-Z0-9_]+)\b", code, flags=re.IGNORECASE):
                lvars.add(f"L:{token.strip()}")
            for lvar in (lv for lv in lvars if lv):
                lvar_norm = self._normalize_lvar(lvar)
                lvar_set.add(lvar_norm)
                entries.append(
                    {
                        "lvar": lvar_norm,
                        "vendor": vendor,
                        "aircraft": aircraft,
                        "system": system,
                        "label": label,
                        "text": text_blob.lower(),
                        "tokens": self._tokenize(text_blob),
                    }
                )
        # Keep unique LVAR list sorted for fast random pick/filtering.
        unique_lvars = sorted(lvar_set)
        self._hubhop_index = entries
        self._hubhop_lvar_set = lvar_set
        self._hubhop_lvars = unique_lvars

    def _is_hubhop_lvar(self, lvar: str) -> bool:
        lvar_norm = self._normalize_lvar(lvar)
        if not lvar_norm:
            return False
        self._sync_hubhop_catalog(force=False)
        return lvar_norm in self._hubhop_lvar_set

    def _flash_current_panel_to_arduino(self) -> None:
        if self._flash_worker is not None and self._flash_worker.isRunning():
            self._log.append("Flash läuft bereits…", "warn")
            return
        module = self._canonical_module_name(self._selected_panel())
        port = self._selected_port()
        if not module:
            self._log.append(tr("ohp_diag.no_panel"), "warn")
            return
        if not port:
            self._log.append(tr("panel_live.pick_port"), "warn")
            return
        project = self._mappings.get(module)
        if project is None or not project.inputs:
            self._log.append("Keine Input-Mappings zum Flashen vorhanden.", "warn")
            return
        for mapping in project.inputs:
            lvar = self._extract_lvar_from_mapping(mapping)
            if not lvar or not self._is_hubhop_lvar(lvar):
                self._log.append("Flash blockiert: nur HubHop-LVAR Mappings sind erlaubt.", "warn")
                return
        profile = _MODULE_TO_FLASH_PROFILE.get(module.upper(), "")
        if not profile:
            self._log.append(f"Kein Flash-Profil für Modul '{module}' hinterlegt.", "warn")
            return
        self._log.append(f"Direkt-Flash gestartet: {module} ({profile}) auf {port}", "info")
        self._btn_flash_arduino.setEnabled(False)
        worker = _PanelFlashWorker(profile, port, parent=self)
        worker.finished_flash.connect(self._on_direct_flash_finished, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(worker.deleteLater)
        self._flash_worker = worker
        worker.start()

    @Slot(bool, str)
    def _on_direct_flash_finished(self, success: bool, message: str) -> None:
        self._btn_flash_arduino.setEnabled(True)
        level = "ok" if success else "error"
        self._log.append(message, level)
        self._flash_worker = None

    def _open_hubhop_lvar_browser(self) -> None:
        module = self._selected_panel() or "UNASSIGNED"
        self._sync_hubhop_catalog(force=False)
        if not self._hubhop_presets:
            self._log.append("HubHop Presets fehlen. Erst synchronisieren.", "warn")
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("HubHop LVAR Browser")
        dialog.setMinimumSize(980, 620)

        layout = QVBoxLayout(dialog)
        top = QHBoxLayout()
        aircraft_combo = QComboBox(dialog)
        aircraft_combo.addItem("Fenix", "fenix")
        aircraft_combo.addItem("FlyByWire", "flybywire")
        aircraft_combo.addItem("JeeHell", "jeehell")
        aircraft_combo.addItem("Alle", "all")
        search_edit = QLineEdit(dialog)
        search_edit.setPlaceholderText("Suche LVAR / Label / Vendor / System")
        top.addWidget(QLabel("Flieger:", dialog))
        top.addWidget(aircraft_combo, 1)
        top.addWidget(QLabel("Suche:", dialog))
        top.addWidget(search_edit, 3)
        layout.addLayout(top)

        mid = QHBoxLayout()
        lvar_list = QListWidget(dialog)
        target_tabs = QTabWidget(dialog)
        target_tabs.setMinimumWidth(340)
        target_output_list = QListWidget(dialog)
        target_button_list = QListWidget(dialog)
        target_led_list = QListWidget(dialog)
        target_tabs.addTab(target_output_list, "Ausgabe")
        target_tabs.addTab(target_button_list, "Button")
        target_tabs.addTab(target_led_list, "LED")
        mid.addWidget(lvar_list, 3)
        mid.addWidget(target_tabs, 1)
        layout.addLayout(mid)

        manual_row = QHBoxLayout()
        manual_target = QLineEdit(dialog)
        manual_target.setPlaceholderText("Optional manuelles Ziel (z.B. DISPLAY:MAIN)")
        manual_row.addWidget(QLabel("Manuelles Ziel:", dialog))
        manual_row.addWidget(manual_target, 1)
        layout.addLayout(manual_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=dialog,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Auf Board zuweisen")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        layout.addWidget(buttons)

        catalog_cache: list[tuple[str, str, dict]] = []

        def _refresh_target_lists() -> None:
            target_output_list.clear()
            target_button_list.clear()
            target_led_list.clear()
            module_name = self._canonical_module_name(module)
            project = self._mappings.get(module_name)
            output_seen: set[str] = set()

            # Ausgabe-Reiter: bekannte Output-Devices + display/artifact-geeignete Ziele.
            if project is not None:
                for out in project.outputs:
                    dev = self._normalize_control_id(out.device)
                    if not dev or dev in output_seen:
                        continue
                    output_seen.add(dev)
                    target_output_list.addItem(dev)
            for control in sorted(self._discovered_leds.get(module_name, set())):
                if control not in output_seen:
                    output_seen.add(control)
                    target_output_list.addItem(control)
            for control in sorted(self._discovered_inputs.get(module_name, set())):
                if control.startswith("DEV:"):
                    normalized = self._normalize_control_id(control)
                    if normalized and normalized not in output_seen:
                        output_seen.add(normalized)
                        target_output_list.addItem(normalized)

            # Button-Reiter: nur Inputs/Buttons.
            for control in sorted(self._discovered_inputs.get(module_name, set())):
                target_button_list.addItem(control)

            # LED-Reiter: nur LED-Ziele.
            for control in sorted(self._discovered_leds.get(module_name, set())):
                target_led_list.addItem(control)

        def _build_catalog() -> list[tuple[str, str, dict]]:
            wanted = str(aircraft_combo.currentData() or "all").lower()
            search = (search_edit.text() or "").strip().lower()
            out: list[tuple[str, str, dict]] = []
            seen: set[str] = set()
            for entry in self._hubhop_index:
                hay = str(entry.get("text") or "")
                if wanted != "all" and wanted not in hay:
                    continue
                lvar = str(entry.get("lvar") or "")
                if not lvar or lvar in seen:
                    continue
                vendor = str(entry.get("vendor") or "")
                aircraft = str(entry.get("aircraft") or "")
                system = str(entry.get("system") or "")
                label = str(entry.get("label") or "")
                display = f"{lvar}  |  {label or '-'}  |  {vendor or '-'} / {aircraft or '-'} / {system or '-'}"
                if search and search not in display.lower():
                    continue
                seen.add(lvar)
                out.append((display, lvar, entry))
            out.sort(key=lambda item: item[1])
            return out

        def _refresh_lvar_list() -> None:
            lvar_list.clear()
            catalog_cache.clear()
            catalog_cache.extend(_build_catalog())
            for display, _lvar, _preset in catalog_cache:
                lvar_list.addItem(display)

        def _assign_selected() -> None:
            current = lvar_list.currentRow()
            if current < 0 or current >= len(catalog_cache):
                self._log.append("Bitte erst ein LVAR aus dem Popout auswählen.", "warn")
                return
            selected_module = self._canonical_module_name(self._selected_panel())
            if not selected_module:
                self._log.append("Bitte zuerst ein Panel auswählen. Browser ohne Verbindung bleibt erlaubt.", "warn")
                return
            _display, lvar, preset = catalog_cache[current]
            tab_index = target_tabs.currentIndex()
            if tab_index == 0:
                assign_type = "display"
                active_target_list = target_output_list
            elif tab_index == 1:
                assign_type = "input"
                active_target_list = target_button_list
            else:
                assign_type = "led"
                active_target_list = target_led_list
            target = (manual_target.text() or "").strip()
            if not target:
                item = active_target_list.currentItem()
                if item is not None:
                    target = item.text().strip()
            if not target:
                self._log.append("Bitte Ziel-Control auswählen oder manuell eintragen.", "warn")
                return

            label = str(preset.get("label") or target).strip() or target
            if assign_type == "input":
                ok = self._save_mapping(selected_module, target, label, lvar)
            else:
                ok = self._save_output_mapping(selected_module, target, label, lvar, assign_type)
            if ok:
                dialog.accept()

        aircraft_combo.currentIndexChanged.connect(_refresh_lvar_list)
        search_edit.textChanged.connect(lambda _text: _refresh_lvar_list())
        buttons.accepted.connect(_assign_selected)
        buttons.rejected.connect(dialog.reject)

        _refresh_target_lists()
        _refresh_lvar_list()
        dialog.exec()

    def _save_output_mapping(
        self,
        module: str,
        device_id: str,
        label: str,
        lvar: str,
        target_kind: str,
    ) -> bool:
        module_name = self._canonical_module_name(module)
        device = self._normalize_control_id(device_id)
        if not module_name:
            self._log.append(tr("ohp_diag.no_panel"), "error")
            return False
        lvar_norm = self._normalize_lvar(lvar)
        if not lvar_norm:
            self._log.append(tr("ohp_diag.enter_lvar"), "warn")
            return False
        if not self._is_hubhop_lvar(lvar_norm):
            self._log.append("Nur HubHop-LVARs erlaubt. Bitte LVAR aus HubHop wählen.", "warn")
            return False
        config_dir = Path.cwd() / "config" / "mappings"
        config_dir.mkdir(parents=True, exist_ok=True)
        path = config_dir / f"{slugify_module(module_name)}.json"

        project = self._mappings.get(module_name)
        if project is None:
            if path.exists():
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    project = ProjectConfig.from_dict(payload)
                except (OSError, json.JSONDecodeError):
                    project = None
            if project is None:
                project = ProjectConfig(
                    project_name=f"{module_name} Integration Diag",
                    module_name=module_name,
                    source_file=str(path),
                )
        else:
            project.source_file = project.source_file or str(path)

        existing = next(
            (m for m in project.outputs if (m.device or "").strip() == device and (m.device_type or "").strip() == target_kind),
            None,
        )
        if existing is None:
            project.outputs.append(
                OutputMapping(
                    name=label or device,
                    device=device,
                    module=module_name,
                    source=lvar_norm,
                    device_type=target_kind,
                    active=True,
                )
            )
        else:
            existing.name = label or existing.name or device
            existing.module = module_name
            existing.device = device
            existing.source = lvar_norm
            existing.device_type = target_kind
            existing.active = True

        project.module_name = module_name
        project.source_file = str(path)
        self._mappings[module_name] = project
        try:
            path.write_text(json.dumps(project.to_dict(), indent=2), encoding="utf-8")
        except OSError as exc:
            self._log.append(f"{tr('ohp_diag.save_failed')}: {exc}", "error")
            return False
        self._log.append(
            f"Gespeichert ({target_kind}): {module_name} | {device} -> {lvar_norm}",
            "ok",
        )
        return True

    def _fill_panel_random(self) -> None:
        module = self._selected_panel()
        if not module:
            self._log.append(tr("ohp_diag.no_panel"), "warn")
            return
        controls = sorted(self._discovered_inputs.get(module, set()))
        if not controls:
            self._log.append(tr("ohp_diag.no_detected"), "warn")
            return
        self._sync_hubhop_catalog(force=False)
        if not self._hubhop_lvars:
            self._log.append("Keine HubHop-LVARs geladen.", "warn")
            return
        created = 0
        for control in controls:
            lvar = random.choice(self._hubhop_lvars)
            label = control.replace("DEV:", "").replace("BIT:", "Bit ")
            if self._save_mapping(module, control, label, lvar):
                created += 1
        self._log.append(tr("ohp_diag.random_done", count=created), "ok")

    def _handle_led_line(self, module: str, port: str, line: str) -> None:
        module_name = self._canonical_module_name(module) or "UNASSIGNED"
        for led in self._extract_led_controls(port, line):
            bucket = self._discovered_leds.setdefault(module_name, set())
            if led in bucket:
                continue
            bucket.add(led)
            self._refresh_detected_list()
            self._log.append(tr("ohp_diag.led_detected", led=led, module=module_name), "ok")

    def _extract_led_controls(self, port: str, line: str) -> list[str]:
        led_hits: list[str] = []
        if line.startswith("{"):
            try:
                payload = json.loads(line)
            except Exception:
                payload = None
            if isinstance(payload, dict):
                device = str(payload.get("device") or "").strip()
                if device and any(k in device.lower() for k in ("output", "led", "backlight", "annunciator")):
                    led_hits.append(f"DEV:{device}")
                if "sr" in payload:
                    try:
                        sr_mask = int(payload.get("sr")) & 0xFFFFFFFF
                    except (TypeError, ValueError):
                        sr_mask = 0
                    led_hits.extend(self._sr_led_changes(port, sr_mask))
            else:
                match = _JSON_SR_RE.search(line)
                if match:
                    try:
                        sr_mask = int(match.group(1)) & 0xFFFFFFFF
                    except ValueError:
                        sr_mask = 0
                    led_hits.extend(self._sr_led_changes(port, sr_mask))

        for match in _LED_FIELD_RE.finditer(line):
            name = match.group(1).upper()
            value = match.group(2).strip()
            led_hits.append(f"{name}:{value}")

        return led_hits

    def _sr_led_changes(self, port: str, sr_mask: int) -> list[str]:
        previous = self._last_sr_led_by_port.get(port, 0)
        self._last_sr_led_by_port[port] = sr_mask
        changed = previous ^ sr_mask
        if changed == 0:
            return []
        out: list[str] = []
        for bit in range(32):
            if not (changed & (1 << bit)):
                continue
            state = "ON" if (sr_mask & (1 << bit)) else "OFF"
            out.append(f"LED-BIT:{bit}:{state}")
        return out

    def _resolve_mapping_name(self, module: str, control_id: str) -> str:
        project = self._mappings.get(module)
        if project is None:
            return ""
        aliases = self._control_aliases(control_id)
        for mapping in project.inputs:
            keys = {
                (mapping.hardware_name or "").strip(),
                (mapping.device or "").strip(),
                (mapping.name or "").strip(),
            }
            if any(alias in keys for alias in aliases if alias):
                return (mapping.name or mapping.hardware_name or mapping.device or "").strip()
        return ""

    def _auto_find_lvar(self, module: str, control_id: str) -> str:
        cache_key = (module, control_id)
        cached = self._lvar_hint_cache.get(cache_key)
        if cached:
            return cached

        hubhop = self._find_hubhop_lvar(module, control_id)
        if hubhop:
            self._lvar_hint_cache[cache_key] = hubhop
            return hubhop

        return ""

    def _find_hubhop_lvar(self, module: str, control_id: str) -> str:
        # Keine Netzwerkanfrage bei Tastendruck: verhindert UI-Hänger.
        if not self._hubhop_index:
            return ""

        aliases = self._control_aliases(control_id)
        alias_tokens = self._tokenize(" ".join(aliases))
        module_tokens = self._tokenize(module)
        if not alias_tokens:
            return ""

        best_score = -1
        best_lvar = ""
        for preset in self._hubhop_index:
            lvar = str(preset.get("lvar") or "").strip()
            if not lvar:
                continue
            hay_tokens = set(preset.get("tokens") or set())
            alias_overlap = len(alias_tokens.intersection(hay_tokens))
            if alias_overlap <= 0:
                continue
            score = alias_overlap * 100
            if module_tokens:
                score += len(module_tokens.intersection(hay_tokens)) * 10
            if score > best_score:
                best_score = score
                best_lvar = lvar
        return best_lvar

    def _toggle_feedback_preview(self, module: str, port: str, control_id: str) -> None:
        module_name = self._canonical_module_name(module)
        if not module_name or not port:
            return
        key = (port.strip().upper(), self._normalize_control_id(control_id))
        now = time.monotonic()
        last = self._last_feedback_toggle_ts.get(key, 0.0)
        if (now - last) < 0.08:
            return
        self._last_feedback_toggle_ts[key] = now
        project = self._mappings.get(module_name)
        if project is None or not project.outputs:
            return
        control_aliases = self._control_aliases(control_id)
        matched = [
            out
            for out in project.outputs
            if self._normalize_control_id(out.device) in control_aliases
        ]
        if not matched:
            return

        any_sent = False
        for out in matched:
            target_kind = (out.device_type or "").strip().lower()
            if target_kind == "display":
                current = self._feedback_display_on_by_port.get(port, False)
                next_state = not current
                self._feedback_display_on_by_port[port] = next_state
                any_sent = self._service.send_output(port, bl=180 if next_state else 0) or any_sent
                self._log.append(
                    f"Display-Preview {('ON' if next_state else 'OFF')}: {out.device}",
                    "info",
                )
                continue
            bit = self._extract_output_bit(out.device)
            if bit is None:
                continue
            port_key = port.strip().upper()
            current_mask = int(self._feedback_sr_mask_by_port.get(port_key, 0))
            bit_mask = 1 << bit
            if current_mask & bit_mask:
                new_mask = current_mask & ~bit_mask
                state_txt = "OFF"
            else:
                new_mask = current_mask | bit_mask
                state_txt = "ON"
            self._feedback_sr_mask_by_port[port_key] = new_mask
            any_sent = self._service.send_output(port, sr_mask=new_mask, bl=180 if new_mask else 0) or any_sent
            self._log.append(f"{target_kind.upper() or 'LED'}-Preview {state_txt}: {out.device}", "info")
        if not any_sent:
            self._log.append("Preview konnte nicht auf Board gesendet werden.", "warn")

    @staticmethod
    def _extract_output_bit(device: str) -> int | None:
        text = (device or "").strip()
        if not text:
            return None
        match = _OUTPUT_BIT_RE.search(text)
        if match:
            try:
                return max(0, min(31, int(match.group(1))))
            except ValueError:
                return None
        if text.isdigit():
            return max(0, min(31, int(text)))
        return None

    def _extract_lvar_from_hubhop_code(self, code: str) -> str:
        if not code:
            return ""
        match = re.search(r"\(>\s*(L:[^)]+)\)", code, flags=re.IGNORECASE)
        if match:
            name = match.group(1).strip()
            return f"L:{name.split(':', 1)[1].strip()}"
        match = re.search(r"\bL:([A-Z0-9_]+)\b", code, flags=re.IGNORECASE)
        if match:
            return f"L:{match.group(1).strip()}"
        return ""

    def _resolve_input_assignment(self, module: str, control_id: str) -> str:
        module_name = self._canonical_module_name(module)
        if not module_name:
            return ""
        project = self._mappings.get(module_name)
        if project is None:
            return ""
        aliases = self._control_aliases(control_id)
        for mapping in project.inputs:
            keys = {
                (mapping.hardware_name or "").strip(),
                (mapping.device or "").strip(),
                (mapping.name or "").strip(),
            }
            if not any(alias in keys for alias in aliases if alias):
                continue
            label = (mapping.name or mapping.hardware_name or mapping.device or "").strip()
            lvar = self._extract_lvar_from_mapping(mapping)
            if label and lvar:
                return f" -> {label} => {lvar}"
            if label:
                return f" -> {label}"
            if lvar:
                return f" -> {lvar}"
            return ""
        return ""

    def _extract_lvar_from_mapping(self, mapping: InputMapping) -> str:
        for action in (mapping.action_on, mapping.action_off, mapping.action_left, mapping.action_right):
            if not action:
                continue
            match = re.search(r"\(>\s*(L:[^)]+)\)", action, flags=re.IGNORECASE)
            if match:
                name = match.group(1).strip()
                return f"L:{name.split(':', 1)[1].strip()}"
        return ""

    def _control_aliases(self, control_id: str) -> set[str]:
        canonical = self._normalize_control_id(control_id)
        aliases = {control_id.strip(), canonical}
        if control_id.startswith("DEV:"):
            aliases.add(control_id.split(":", 1)[1].strip())
        if control_id.startswith("BIT:"):
            try:
                bit = int(control_id.split(":", 1)[1])
            except ValueError:
                bit = -1
            if bit >= 0:
                aliases.add(f"InputShifter:{bit}")
        return {a for a in aliases if a}

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        return {tok for tok in re.split(r"[^a-z0-9]+", (text or "").lower()) if tok}

    def _canonical_module_name(self, module: str) -> str:
        raw = (module or "").strip()
        if not raw:
            return ""
        for key in self._mappings.keys():
            if key.lower() == raw.lower():
                return key
        for idx in range(self._panel_combo.count()):
            value = str(self._panel_combo.itemData(idx) or "").strip()
            if value and value.lower() == raw.lower():
                return value
        return raw

    @staticmethod
    def _normalize_control_id(control_id: str) -> str:
        value = (control_id or "").strip()
        if value.startswith("DEV:"):
            return value.split(":", 1)[1].strip()
        return value

    def shutdown(self) -> None:
        self._service.stop_walk()
        self._service.disconnect_all()
