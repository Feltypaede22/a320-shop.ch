"""LTV Throttle Live Test — PDF Kap. 12 S.30-39 Checklisten + Hardware-Test."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

try:
    import serial
    import serial.tools.list_ports
except ImportError:
    serial = None  # type: ignore[assignment]

_CHECKLIST: dict[str, list[tuple[str, str]]] = {
    "devices": [
        ("p30", "MobiFlight LOG in Einstellungen aktivieren"),
        ("p30", "WASM-Modul + FSUIPC installiert"),
        ("p30", "Arduino UNO R3 + EasyDriver Trim-Board als Geräte angelegt"),
        ("p30", "Output Config Trim-Motor — Test-Tab Stepper-Rotation"),
        ("p30", "EasyDriver Trimpot: genug Strom, nicht überhitzen"),
        ("p30", "12V / 3A Netzteil + gemeinsame Masse (GRD)"),
        ("p30", "ENABLE-Pin am EasyDriver gelötet/verbunden (Pin D4)"),
    ],
    "detents": [
        ("p31", "Input-Variable pro Hebel (Links + Rechts) angelegt"),
        ("p32", "Pot-Min/Max pro Detent im LOG notiert"),
        ("p32", "Deadzone pro Detent (min-max Bereich)"),
        ("p33", "HubHop Interpolation: physisch → interpoliert"),
        ("p33", "REVFULL→550, REVIDLE→650, IDLE→700, CLB→900, FLX→950, TOGA→1020 (Beispiel)"),
        ("p34", "Output Modifier Interpolation IDLE↔CLIMB"),
        ("p34", "HubHop Calc → (>L:A_FC_THROTTLE_LEFT_INPUT) bzw. RIGHT"),
        ("p35", "Alle Detents links + rechts (eigene Pot-Werte)"),
        ("p35", "Feinabstimmung Deadzone bei Wackeln"),
        ("p35", "Reise-Interpolation bei asymmetrischen Hebeln"),
    ],
    "trim": [
        ("p36", "Trim-Anzeige -4000 … +13500 gemappt"),
        ("p36", "Display-Seite: Stepper-Board, Manual Calibration getestet"),
        ("p36", "Verdrahtung + 12V 3A + Trimpot-Strom geprüft"),
        ("p37", "ENABLE als LED-Output auf D4 (Motor disable = Manual Trim)"),
        ("p37", "Sim Variable / Test-Button ENABLE getestet"),
    ],
    "inputs": [
        ("p38", "Inputs: Pot-Variablen, AT Disengage L/R, Trim-Encoder"),
        ("p38", "Encoder Fenix-Config gewählt"),
        ("p38", "Precondition: AUTOTRIM/ENABLE == 0 (Autotrim OFF)"),
        ("p38", "Disengage: PRESS + RELEASE links und rechts"),
        ("p39", "LTVTHRconfig.mcc nur als Referenz — eigene Kalibrierung"),
    ],
    "firmware": [
        ("fw", "LTV-THROTTLE.ino — nur manuell flashen (Arduino IDE), NIEMALS aus Panel Hub!"),
        ("fw", "Potis A0/A1, Encoder D7/D8, AT-Disc D5/D6"),
        ("fw", "config/hardware/throttle_ltv.json — Pinbelegung"),
        ("fw", "Firmware gebaut (PlatformIO env:uno)"),
        ("fw", "IDENT: LTV-THROTTLE,v1.1 bei REQ/VER"),
        ("fw", "Status: pot/input/detent/trim_display/stepper_enable_led/autotrim"),
        ("fw", "STEPPER_ENABLE LED: state 1 = Motor AUS (PDF S.37)"),
        ("fw", "Encoder nur wenn autotrim=0 und motor_en=0 (PDF S.38)"),
    ],
}

_PIN_SUMMARY = """
Pinbelegung (PDF Kap. 7 / Firmware LTV-THROTTLE.ino):
  D2 STEP · D3 DIR · D4 ENABLE (EasyDriver)
  D5 AT Disengage L · D6 AT Disengage R
  D7 Encoder CLK · D8 Encoder DT
  A0 Pot Links · A1 Pot Rechts
  12V 3A extern · GRD gemeinsam mit Arduino
"""


class ThrottleLiveTestTab(QWidget):
    def __init__(self, base_dir: str | Path | None = None, parent=None) -> None:
        super().__init__(parent)
        self._base = Path(base_dir or Path.cwd())
        self._port: object | None = None
        self._poll = QTimer(self)
        self._poll.setInterval(500)
        self._poll.timeout.connect(self._poll_status)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self._tabs = QTabWidget()
        root.addWidget(self._tabs)

        self._tabs.addTab(self._build_checklist_tab("devices", "Geräte (S.30-31)"), "Geräte")
        self._tabs.addTab(self._build_checklist_tab("detents", "Detents (S.31-35)"), "Detents")
        self._tabs.addTab(self._build_checklist_tab("trim", "Trim (S.36-37)"), "Trim")
        self._tabs.addTab(self._build_checklist_tab("inputs", "Inputs (S.38-39)"), "Inputs")
        self._tabs.addTab(self._build_checklist_tab("firmware", "Firmware"), "Firmware")
        self._tabs.addTab(self._build_live_tab(), "Live-Test")

    def _build_checklist_tab(self, key: str, title: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        head = QLabel(title)
        head.setStyleSheet("font-size: 15px; font-weight: 700; color: #e8e8e8;")
        layout.addWidget(head)
        if key == "firmware":
            pin_lab = QLabel(_PIN_SUMMARY.strip())
            pin_lab.setWordWrap(True)
            pin_lab.setStyleSheet("color: #9aa0a6; font-family: Consolas, monospace; font-size: 12px;")
            layout.addWidget(pin_lab)
        text = QTextEdit()
        text.setReadOnly(True)
        lines = []
        for page_id, item in _CHECKLIST[key]:
            lines.append(f"[{page_id}] {item}")
        text.setPlainText("\n".join(lines))
        text.setStyleSheet(
            "background: #0d0d0d; color: #c8d0d8; border: 1px solid #333; font-size: 12px;"
        )
        layout.addWidget(text, 1)
        cfg_path = self._base / "config" / "hardware" / "throttle_ltv.json"
        if cfg_path.is_file() and key == "firmware":
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
                devs = data.get("devices") or []
                extra = ["", "JSON-Geräte:"]
                for d in devs:
                    extra.append(f"  • {d.get('name')} ({d.get('type')}) — {d.get('pin', d.get('pins', ''))}")
                text.append("\n".join(extra))
            except Exception:
                pass
        return page

    def _build_live_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)

        conn = QHBoxLayout()
        self._port_combo = QComboBox()
        self._btn_refresh = QPushButton("COM aktualisieren")
        self._btn_connect = QPushButton("Verbinden")
        self._btn_disconnect = QPushButton("Trennen")
        self._btn_disconnect.setEnabled(False)
        conn.addWidget(QLabel("COM:"))
        conn.addWidget(self._port_combo, 1)
        conn.addWidget(self._btn_refresh)
        conn.addWidget(self._btn_connect)
        conn.addWidget(self._btn_disconnect)
        layout.addLayout(conn)

        self._status = QLabel("Nicht verbunden")
        self._status.setStyleSheet("color: #9aa0a6;")
        layout.addWidget(self._status)

        vals_box = QGroupBox("Live-Werte (Firmware v1.1)")
        vals_form = QFormLayout(vals_box)
        self._lbl_pot_l = QLabel("—")
        self._lbl_pot_r = QLabel("—")
        self._lbl_input_l = QLabel("—")
        self._lbl_input_r = QLabel("—")
        self._lbl_detent_l = QLabel("—")
        self._lbl_detent_r = QLabel("—")
        self._lbl_trim = QLabel("—")
        self._lbl_motor = QLabel("—")
        self._lbl_autotrim = QLabel("—")
        self._lbl_encoder = QLabel("—")
        for lab in (
            self._lbl_pot_l,
            self._lbl_pot_r,
            self._lbl_input_l,
            self._lbl_input_r,
            self._lbl_detent_l,
            self._lbl_detent_r,
            self._lbl_trim,
            self._lbl_motor,
            self._lbl_autotrim,
            self._lbl_encoder,
        ):
            lab.setStyleSheet("font-family: Consolas, monospace; color: #c8d0d8;")
        vals_form.addRow("Pot L (raw):", self._lbl_pot_l)
        vals_form.addRow("Pot R (raw):", self._lbl_pot_r)
        vals_form.addRow("Input L (interp):", self._lbl_input_l)
        vals_form.addRow("Input R (interp):", self._lbl_input_r)
        vals_form.addRow("Detent L (0–5):", self._lbl_detent_l)
        vals_form.addRow("Detent R (0–5):", self._lbl_detent_r)
        vals_form.addRow("Trim Display (−4000…+13500):", self._lbl_trim)
        vals_form.addRow("Motor EN / ENABLE-LED:", self._lbl_motor)
        vals_form.addRow("Autotrim:", self._lbl_autotrim)
        vals_form.addRow("Encoder erlaubt:", self._lbl_encoder)
        layout.addWidget(vals_box)

        step_box = QGroupBox("Stepper (EasyDriver)")
        step_form = QFormLayout(step_box)
        self._step_spin = QSpinBox()
        self._step_spin.setRange(1, 500)
        self._step_spin.setValue(20)
        btn_cw = QPushButton("Drehen +")
        btn_ccw = QPushButton("Drehen −")
        btn_en_on = QPushButton("Motor AN (cmd enable)")
        btn_en_off = QPushButton("Motor AUS (cmd enable)")
        btn_led_on = QPushButton("STEPPER_ENABLE LED=1 (Motor AUS)")
        btn_led_off = QPushButton("STEPPER_ENABLE LED=0")
        btn_at_on = QPushButton("Autotrim AN")
        btn_at_off = QPushButton("Autotrim AUS")
        self._trim_target = QSpinBox()
        self._trim_target.setRange(-4000, 13500)
        self._trim_target.setValue(0)
        btn_trim_sync = QPushButton("trim_sync → Stepper")
        row = QHBoxLayout()
        row.addWidget(btn_cw)
        row.addWidget(btn_ccw)
        step_form.addRow("Schritte:", self._step_spin)
        step_form.addRow(row)
        en_row = QHBoxLayout()
        en_row.addWidget(btn_en_on)
        en_row.addWidget(btn_en_off)
        step_form.addRow("Direkt:", en_row)
        led_row = QHBoxLayout()
        led_row.addWidget(btn_led_on)
        led_row.addWidget(btn_led_off)
        step_form.addRow("MobiFlight LED (S.37):", led_row)
        at_row = QHBoxLayout()
        at_row.addWidget(btn_at_on)
        at_row.addWidget(btn_at_off)
        step_form.addRow("Autotrim (S.38):", at_row)
        trim_row = QHBoxLayout()
        trim_row.addWidget(self._trim_target)
        trim_row.addWidget(btn_trim_sync)
        step_form.addRow("Display-Skala:", trim_row)
        layout.addWidget(step_box)

        self._live_log = QTextEdit()
        self._live_log.setReadOnly(True)
        self._live_log.setStyleSheet(
            "background: #0d0d0d; color: #c8d0d8; font-family: Consolas, monospace; font-size: 11px;"
        )
        layout.addWidget(self._live_log, 1)

        self._btn_refresh.clicked.connect(self._refresh_ports)
        self._btn_connect.clicked.connect(self._connect)
        self._btn_disconnect.clicked.connect(self._disconnect)
        btn_cw.clicked.connect(lambda: self._send_step(1))
        btn_ccw.clicked.connect(lambda: self._send_step(-1))
        btn_en_on.clicked.connect(lambda: self._send_enable(True))
        btn_en_off.clicked.connect(lambda: self._send_enable(False))
        btn_led_on.clicked.connect(lambda: self._send_device("STEPPER_ENABLE", 1))
        btn_led_off.clicked.connect(lambda: self._send_device("STEPPER_ENABLE", 0))
        btn_at_on.clicked.connect(lambda: self._send_device("AUTOTRIM", 1))
        btn_at_off.clicked.connect(lambda: self._send_device("AUTOTRIM", 0))
        btn_trim_sync.clicked.connect(self._send_trim_sync)

        self._refresh_ports()
        return page

    def _refresh_ports(self) -> None:
        self._port_combo.clear()
        if serial is None:
            self._port_combo.addItem("(pyserial fehlt)")
            return
        for p in serial.tools.list_ports.comports():
            label = f"{p.device} — {p.description}"
            self._port_combo.addItem(label, p.device)

    def _log(self, msg: str) -> None:
        self._live_log.append(msg)

    def _connect(self) -> None:
        if serial is None:
            self._log("pyserial nicht installiert.")
            return
        port = self._port_combo.currentData()
        if not port:
            return
        self._disconnect()
        try:
            self._port = serial.Serial(str(port), 115200, timeout=0.05)
            self._status.setText(f"Verbunden: {port}")
            self._status.setStyleSheet("color: #5bd075; font-weight: 600;")
            self._btn_connect.setEnabled(False)
            self._btn_disconnect.setEnabled(True)
            self._poll.start()
            self._send_line('{"cmd":"read"}\n')
            self._log(f"[OK] {port} @ 115200")
        except Exception as exc:
            self._log(f"[ERR] Verbindung fehlgeschlagen: {exc}")

    def _disconnect(self) -> None:
        self._poll.stop()
        if self._port is not None:
            try:
                self._port.close()
            except Exception:
                pass
        self._port = None
        self._btn_connect.setEnabled(True)
        self._btn_disconnect.setEnabled(False)
        self._status.setText("Nicht verbunden")
        self._status.setStyleSheet("color: #9aa0a6;")

    def _send_line(self, payload: str) -> None:
        if self._port is None:
            return
        try:
            self._port.write(payload.encode("utf-8"))
        except Exception as exc:
            self._log(f"[ERR] Senden: {exc}")

    def _send_step(self, direction: int) -> None:
        steps = self._step_spin.value()
        self._send_line(f'{{"cmd":"step","dir":{direction},"steps":{steps}}}\n')

    def _send_enable(self, on: bool) -> None:
        self._send_line(f'{{"cmd":"enable","on":{1 if on else 0}}}\n')

    def _send_device(self, name: str, state: int) -> None:
        self._send_line(f'{{"device":"{name}","state":{state}}}\n')

    def _send_trim_sync(self) -> None:
        target = self._trim_target.value()
        self._send_line(f'{{"cmd":"trim_sync","target":{target}}}\n')

    def _update_live_labels(self, data: dict) -> None:
        if data.get("status") != "ok":
            return
        self._lbl_pot_l.setText(str(data.get("pot_l", "—")))
        self._lbl_pot_r.setText(str(data.get("pot_r", "—")))
        self._lbl_input_l.setText(str(data.get("input_l", "—")))
        self._lbl_input_r.setText(str(data.get("input_r", "—")))
        self._lbl_detent_l.setText(str(data.get("detent_l", "—")))
        self._lbl_detent_r.setText(str(data.get("detent_r", "—")))
        trim = data.get("trim_display", data.get("trim", "—"))
        self._lbl_trim.setText(str(trim))
        motor = data.get("motor_en", "?")
        led = data.get("stepper_enable_led", "?")
        self._lbl_motor.setText(f"motor_en={motor} · ENABLE-LED={led}")
        self._lbl_autotrim.setText("AN" if data.get("autotrim") else "AUS")
        self._lbl_encoder.setText("JA" if data.get("encoder_allowed") else "NEIN")

    def _poll_status(self) -> None:
        if self._port is None:
            return
        try:
            while self._port.in_waiting:
                line = self._port.readline().decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                self._log(line)
                if line.startswith("{") and line.endswith("}"):
                    try:
                        self._update_live_labels(json.loads(line))
                    except json.JSONDecodeError:
                        pass
        except Exception as exc:
            self._log(f"[ERR] Lesen: {exc}")
        self._send_line('{"cmd":"read"}\n')

    def on_tab_hidden(self) -> None:
        self._disconnect()

    def shutdown(self) -> None:
        self._disconnect()
